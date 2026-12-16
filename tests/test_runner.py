import json
import os
import tempfile
import time
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from phase0.budget_guard import Blocked, control, empty, reserve, settle
from phase0.claim import Claim
from phase0.ci import execute
from phase0.fake_provider import FakeProvider
from phase0.probe_runner import run, writes_cache

TODAY = date(2026, 12, 16)


class Memory:
    def __init__(self):
        self.book = empty()
        self.switch = b"RUN"
        self.stop_when = lambda: False

    def check(self):
        control(b"STOP" if self.stop_when() else self.switch)

    def read(self):
        return self.book

    def update(self, change):
        return change(self.book)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.cache = self.root / "cache"
        self.cache.mkdir()
        self.enterContext(patch.dict(os.environ, {"OPENAI_API_KEY": "FAUSSE-CLE-TEST",
                                                  "ANTHROPIC_API_KEY": "FAUSSE-CLE-TEST"}))
        os.environ.pop("CIRCLE_NODE_TOTAL", None)
        self.init()

    def init(self, mode="normal", number=1, agent="chatgpt"):
        self.dir = self.root / str(uuid4())
        self.dir.mkdir()
        self.fake = FakeProvider(self.dir, mode, number in (2, 3, 5))
        self.store = Memory()
        self.agent = agent
        for n in range(1, number+1):
            self.wid = str(uuid4())
            reserve(self.store.book, self.wid, agent, 100, n == 7, today=TODAY)
            if n < number:
                settle(self.store.book, self.wid, 1)
        self.claim = self.container()

    def container(self, prepare=True):
        folder = self.dir / str(uuid4())
        folder.mkdir()
        claim = Claim(folder, self.cache)
        if prepare:
            claim.prepare(self.wid)
        return claim

    def invoke(self, *, wid=None, claim=None, now=101, today=TODAY, **kwargs):
        return run(self.store, self.wid if wid is None else wid, self.agent, claim or self.claim,
                   transport=self.fake, today=today, clock=lambda: now, **kwargs)

    def counts(self, submissions, reads=0, cancels=0):
        self.assertEqual(tuple(self.fake.count(k) for k in ("submit", "read", "cancel")),
                         (submissions, reads, cancels))

    def test_n1(self):
        for value in (b"", b"STOP", b"RUN ", b"run", b"RUN\nRUN"):
            self.store.switch = value
            self.assertEqual(self.invoke().code, 20)
            self.counts(0)

    def test_n2(self):
        self.store.book["actual_credits"] = 1700
        self.assertEqual(self.invoke().code, 21)
        self.counts(0)
        for billed in (1, 15):
            book = empty()
            for agent in ("chatgpt", "claude"):
                for n in range(10):
                    wid = str(uuid4())
                    reserve(book, wid, agent, 10, n == 6, today=TODAY, extra=1)
                    settle(book, wid, billed)
                with self.assertRaises(Blocked) as exc:
                    reserve(book, str(uuid4()), agent, 10, today=TODAY, extra=1)
                self.assertEqual(exc.exception.code, 21)
                self.counts(0)
            for _ in range(12):
                reserve(book, str(uuid4()), "test", 11)
            with self.assertRaises(Blocked) as exc:
                reserve(book, str(uuid4()), "test", 12)
            self.assertEqual(exc.exception.code, 21)
            self.counts(0)

    def interrupt(self, code, mode, confirmed, agent="chatgpt"):
        self.init(mode, 7, agent)
        sent = self.invoke()
        self.assertEqual(sent.code, 0)
        self.counts(1)
        if code == 20:
            self.store.stop_when = lambda: "pids" in self.fake.events.read_text()
        result = self.invoke(ticket=sent.ticket, timeout=1 if code == 20 else 0.25, interval=0.02)
        self.assertEqual(result.code, code)
        self.counts(1, 1, 1)
        self.assertEqual(result.obs["state"], "ANNULATION_CONFIRMEE" if confirmed else "ANNULATION_DEMANDEE")
        self.assertEqual(result.halt, not confirmed)
        settle(self.store.book, self.wid, halt=result.halt)
        self.assertEqual(self.store.book["entries"][-1]["cents"], 15)
        line, = [s for s in self.fake.events.read_text().splitlines() if s.startswith("pids")]
        for pid in line.split()[1:]:
            status = Path("/proc", pid, "stat")
            for _ in range(50):
                try:
                    if status.read_text().split()[2] == "Z":
                        break
                except FileNotFoundError:
                    break
                time.sleep(0.01)
            else:
                self.fail("Processus encore actif")

    def test_n3(self):
        self.interrupt(22, "slow", True)

    def test_n7(self):
        for agent in ("chatgpt", "claude"):
            self.interrupt(20, "slow", True, agent)

    def test_stop_between_jobs(self):
        self.init("normal", 7)
        sent = self.invoke()
        self.store.switch = b"STOP"
        result = self.invoke(ticket=sent.ticket)
        self.assertEqual(result.code, 20)
        self.assertEqual(result.obs["state"], "ANNULATION_CONFIRMEE")
        self.counts(1, 0, 1)

    def test_cancel_before_poll(self):
        for agent in ("chatgpt", "claude"):
            for code in (23, 24):
                with self.subTest(agent=agent, code=code):
                    self.init("normal", 7, agent)
                    sent = self.invoke()
                    self.assertEqual(sent.code, 0)
                    self.counts(1)
                    if code == 23:
                        with patch.object(self.store, "read", side_effect=Blocked(23)):
                            result = self.invoke(ticket=sent.ticket)
                    else:
                        result = self.invoke(ticket=sent.ticket, now=700)
                    self.assertEqual(result.code, code)
                    self.assertFalse(result.halt)
                    self.counts(1, 0, 1)
                    self.assertEqual(self.store.book["entries"][-1]["cents"], 15)

    def test_failed_cancel_keeps_original_error(self):
        def disconnected(method, path, headers, body):
            self.fake.record("cancel" if path.endswith("/cancel") else "submit")
            raise ConnectionResetError

        self.init("normal", 7)
        sent = self.invoke()
        self.counts(1)
        with patch.object(self.fake, "request", disconnected):
            result = self.invoke(ticket=sent.ticket, now=700)
        self.assertEqual(result.code, 24)
        self.assertTrue(result.halt)
        self.counts(1, 0, 1)
        self.assertEqual(self.store.book["entries"][-1]["cents"], 15)

    def job(self, step):
        return execute(step, self.agent, True, self.store, self.wid, self.claim,
                       self.dir / "workspace", transport=self.fake, today=TODAY, clock=lambda: 101)

    def check_settlement(self, halt):
        self.assertEqual(self.job("solder"), 0)
        entry = self.store.book["entries"][-1]
        self.assertEqual((entry["state"], entry["cents"], entry["halt"]), ("SOLDEE", 15, halt))
        if halt:
            with self.assertRaises(Blocked) as exc:
                reserve(self.store.book, str(uuid4()), self.agent, 102, today=TODAY, extra=1)
            self.assertEqual(exc.exception.code, 21)
            other = "claude" if self.agent == "chatgpt" else "chatgpt"
            reserve(self.store.book, str(uuid4()), other, 102, today=TODAY)
        else:
            reserve(self.store.book, str(uuid4()), self.agent, 102, today=TODAY, extra=1)
        return entry["observation"]

    def test_terminal_result_never_cancels(self):
        for agent in ("chatgpt", "claude"):
            for mode in ("invalid", "cut", "tier", "cache", "model", "unreadable"):
                with self.subTest(agent=agent, mode=mode):
                    self.init(mode, 7, agent)
                    self.assertEqual(self.job("appeler"), 0)
                    refused = mode in ("tier", "cache", "model") or (
                        mode == "unreadable" and agent == "chatgpt")
                    self.assertEqual(self.job("lire"), 25 if refused else 1)
                    obs = self.check_settlement(refused)
                    self.counts(1, 2 if agent == "claude" else 1, 0)
                    self.assertEqual(obs["state"], "INCOMPLET" if mode == "cut" else "ECHEC")
                    if mode == "invalid":
                        self.assertEqual(obs["format"], "FAIL")

    def test_terminal_batch_survives_worker_loss(self):
        self.init("kill_result", 7, "claude")
        self.assertEqual(self.job("appeler"), 0)
        self.assertEqual(self.job("lire"), 1)
        self.assertEqual(self.fake.count("killed"), 1)
        self.assertEqual(self.check_settlement(False)["state"], "ECHEC")
        self.counts(1, 2, 0)

    def test_terminal_receipt_before_stop(self):
        for agent in ("chatgpt", "claude"):
            self.init("immediate", 7, agent)
            self.assertEqual(self.job("appeler"), 0)
            self.store.switch = b"STOP"
            self.assertEqual(self.job("lire"), 20)
            self.assertEqual(self.check_settlement(False)["state"], "ECHEC")
            self.counts(1, 0, 0)

    def test_uncertain_submission(self):
        for agent in ("chatgpt", "claude"):
            for mode in ("lost", "kill", "no_id", "bad_id"):
                with self.subTest(agent=agent, mode=mode):
                    self.init(mode, 7, agent)
                    self.assertNotEqual(self.job("appeler"), 0)
                    obs = self.check_settlement(True)
                    self.assertEqual(obs["state"], "ECHEC")
                    self.counts(1)

    def test_cancel_without_confirmation_halts(self):
        for agent in ("chatgpt", "claude"):
            for confirmed in (True, False):
                with self.subTest(agent=agent, confirmed=confirmed):
                    self.init("normal" if confirmed else "unconfirmed", 7, agent)
                    self.assertEqual(self.job("appeler"), 0)
                    self.store.switch = b"STOP"
                    self.assertEqual(self.job("lire"), 20)
                    obs = self.check_settlement(not confirmed)
                    self.assertEqual(obs["state"], "ANNULATION_CONFIRMEE" if confirmed
                                     else "ANNULATION_DEMANDEE")
                    self.counts(1, 0, 1)

    def test_settle_without_result(self):
        for submitted in (False, True):
            with self.subTest(submitted=submitted):
                self.init("normal", 7)
                if submitted:
                    self.assertEqual(self.job("appeler"), 0)
                self.assertIsNone(self.check_settlement(True))
                self.counts(int(submitted))

    def test_certain_refusals(self):
        for mode, code, halt in (("schema", 3, False), ("denied", 2, True),
                                 ("forbidden", 2, True), ("stop", 20, False)):
            with self.subTest(mode=mode):
                self.init(mode, 7)
                if mode == "stop":
                    self.store.switch = b"STOP"
                self.assertEqual(self.job("appeler"), code)
                self.check_settlement(halt)
                self.counts(int(mode != "stop"))

    def test_send_window(self):
        for number, margin in ((1, 120), (7, 300)):
            for delta in (0, 1):
                with self.subTest(number=number, delta=delta):
                    self.init("normal", number)
                    now = 700 - margin + delta
                    result = self.invoke(now=now)
                    self.assertEqual(result.code, 24 if delta else 0)
                    self.assertFalse(result.halt)
                    self.counts(0 if delta else 1)
                    if number == 7 and not delta:
                        self.assertEqual(self.invoke(ticket=result.ticket, now=699).code, 0)
                        self.counts(1, 1)

    def test_send_window_after_claim(self):
        times = iter((101, 699))
        result = run(self.store, self.wid, self.agent, self.claim, transport=self.fake,
                     today=TODAY, clock=lambda: next(times))
        self.assertEqual(result.code, 24)
        self.assertTrue((self.claim.root / "p0-lock").exists())
        self.counts(0)

    def test_invalid_ticket_never_cancels(self):
        for agent in ("chatgpt", "claude"):
            self.init("normal", 7, agent)
            with patch.object(self.store, "read", side_effect=Blocked(23)) as read:
                self.assertEqual(self.invoke(ticket="../invalid").code, 24)
                read.assert_not_called()
            self.counts(0)

    def test_cache_writes(self):
        for value, expected in ((None, False), (0, False), (1, True)):
            for usage in ({"cache_creation_input_tokens": value},
                          {"cache_creation": {"ephemeral_5m_input_tokens": value}},
                          {"details": [{"cache_write_tokens": value}]}):
                with self.subTest(usage=usage):
                    self.assertIs(writes_cache(usage), expected)

    def test_compteurs_openai_incoherents_refuses(self):
        """Le cache est compris dans l'entrée, le raisonnement dans la sortie."""
        for cached, reasoning, attendu in ((0, 3, (0, False)), (200, 40, (0, False)),
                                           (201, 3, (25, True)), (0, 41, (25, True))):
            with self.subTest(cached=cached, reasoning=reasoning):
                self.init("normal", 1, "chatgpt")
                base = self.fake.request

                def handler(method, path, headers, body, base=base, cached=cached, reasoning=reasoning):
                    code, raw, ready = base(method, path, headers, body)
                    data = json.loads(raw)
                    if "usage" in data:
                        data["usage"]["input_tokens_details"] = {"cached_tokens": cached}
                        data["usage"]["output_tokens_details"] = {"reasoning_tokens": reasoning}
                    return code, json.dumps(data).encode(), ready

                self.fake.request = handler
                out = self.invoke()
                self.assertEqual((out.code, out.halt), attendu)

    def test_n10(self):
        self.interrupt(22, "unconfirmed", False)

    def test_n8(self):
        self.store.switch = None
        self.assertEqual(self.invoke().code, 23)
        self.store.switch = b"RUN"
        for book in (None, {}, {"entries": []}, dict(empty(), entries=[{}])):
            self.store.book = book
            self.assertEqual(self.invoke().code, 23)
            self.counts(0)

    def test_n9(self):
        self.assertEqual(self.invoke(today=date(2026, 12, 24)).code, 25)
        for content in (None, b"{}"):
            path = self.dir / "pricing"
            if content:
                path.write_bytes(content)
            from phase0.budget_guard import prices
            with patch("phase0.probe_runner.prices", lambda a, d: prices(a, d, path)):
                self.assertEqual(self.invoke().code, 25)
            self.counts(0)
        with self.assertRaises(Blocked) as exc:
            prices("absent", TODAY)
        self.assertEqual(exc.exception.code, 25)
        self.counts(0)

    def test_n5a(self):
        self.assertEqual(self.invoke().code, 0)
        self.assertEqual(self.invoke(wid=str(uuid4()), claim=self.container()).code, 24)
        self.counts(1)

    def test_n5b(self):
        self.cache = self.dir / "fresh"
        self.cache.mkdir()
        claims = [self.container(False), self.container(False)]
        self.concurrent(claims, prepare=True)

    def concurrent(self, claims, prepare):
        reader, writer = os.pipe()
        children = []
        for claim in claims:
            pid = os.fork()
            if pid == 0:
                os.close(writer)
                os.read(reader, 1)
                if prepare:
                    claim.prepare(self.wid)
                os._exit(self.invoke(claim=claim).code)
            children.append(pid)
        os.close(reader)
        os.write(writer, b"xx")
        os.close(writer)
        codes = sorted(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]) for pid in children)
        self.assertEqual(codes, [0, 24])
        self.counts(1)

    def test_n5c(self):
        self.concurrent([self.claim, self.claim], prepare=False)

    def test_n5d(self):
        self.init("lost")
        self.assertNotEqual(self.invoke().code, 0)
        self.assertEqual(self.invoke(claim=self.container()).code, 24)
        self.counts(1)

    def test_n5e(self):
        self.assertEqual(self.invoke().code, 0)
        self.assertEqual(self.invoke(claim=self.container()).code, 24)
        reserve(self.store.book, str(uuid4()), self.agent, 700, today=TODAY)
        first = self.store.book["entries"][0]
        self.assertEqual((first["state"], first["cents"]), ("CONFIRMEE", 15))
        self.counts(1)

    def test_claim_fail_closed(self):
        for wid in ("", "bad", str(uuid4())):
            self.assertEqual(self.invoke(wid=wid).code, 24)
        for now in (99, 700):
            self.assertEqual(self.invoke(now=now).code, 24)
        with patch.dict(os.environ, CIRCLE_NODE_TOTAL="2"):
            self.assertEqual(self.invoke().code, 24)
        self.claim.copy.unlink()
        self.assertEqual(self.invoke().code, 24)
        self.assertEqual(self.invoke(claim=self.container()).code, 24)
        self.assertTrue(all(p.name.startswith("p0-dryrun-claim-") for p in self.cache.iterdir()))
        self.counts(0)

    def test_response(self):
        for agent in ("claude", "chatgpt"):
            for number in range(1, 8):
                self.init("normal", number, agent)
                result = self.invoke()
                if number == 7:
                    self.counts(1)
                    result = self.invoke(ticket=result.ticket)
                self.assertEqual(result.code, 0)
                self.assertEqual(result.obs["correct"], "JUSTE")
                self.assertEqual(result.obs["format"], "PASS_STRICT")
                self.counts(1, (2 if agent == "claude" else 1) if number == 7 else 0)

    def test_no_retry(self):
        for mode, code in (("invalid", 1), ("cut", 1), ("tier", 25), ("missing", 25),
                           ("cache", 25), ("denied", 2), ("redirect", 1), ("lost", 1),
                           ("wrong", 0), ("fenced", 0)):
            for agent in ("claude", "chatgpt"):
                self.init(mode, 2, agent)
                result = self.invoke()
                self.assertEqual(result.code, code, mode)
                self.assertEqual(result.halt, code in (25, 2))
                if mode == "wrong":
                    self.assertEqual(result.obs["correct"], "FAUX")
                if mode == "cut":
                    self.assertEqual(result.obs["format"], "INCOMPLET")
                if mode == "fenced":
                    self.assertEqual(result.obs["format"], "PASS_APRES_NETTOYAGE")
                self.counts(1)
                self.assertNotIn("FAUSSE-CLE", repr(result))
        for path in self.root.rglob("*"):
            if path.is_file():
                self.assertNotIn(b"FAUSSE-CLE", path.read_bytes())

    def test_schema_refusal(self):
        self.init("schema", 7)
        outcome = self.invoke()
        self.assertEqual(outcome.reason, "SCHEMA_REFUSE")
        self.counts(1)
        settle(self.store.book, self.wid, halt=outcome.halt)
        self.wid = str(uuid4())
        reserve(self.store.book, self.wid, self.agent, 100, today=TODAY, extra=1, light=True)
        self.fake.mode = "light"
        outcome = self.invoke(claim=self.container())
        self.assertEqual(outcome.code, 1)
        self.assertEqual(outcome.obs["format"], "FAIL")
        self.counts(2)

    def test_three_reads(self):
        self.init("pending", 7)
        result = self.invoke(ticket=self.invoke().ticket)
        self.assertEqual(result.code, 22)
        self.counts(1, 3, 1)
