import json
import os
from datetime import date
from unittest.mock import patch
import subprocess
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from uuid import uuid4

from phase0.budget_guard import Blocked, credits, empty, reserve, settle
from phase0.journal import GitJournal
from phase0.claim import Claim
from phase0.ci import execute
from phase0.fake_provider import FakeProvider
from phase0.probe_runner import run

TODAY = date(2026, 12, 16)


def git(path, *args):
    return subprocess.run(["git", *args], cwd=path, check=True, capture_output=True).stdout


class JournalTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.remote = self.root / "remote"
        git(self.root, "init", "-q", "--bare", str(self.remote))
        git(self.root, "init", "-q", "-b", "phase0-control")
        git(self.root, "config", "user.name", "fixture")
        git(self.root, "config", "user.email", "fixture@example.invalid")
        self.seed("phase0-control", "CONTROL", "RUN\n")
        git(self.root, "switch", "--orphan", "phase0-journal")
        self.seed("phase0-journal", "ledger.json", json.dumps(empty()))
        self.store = GitJournal(self.remote)
        self.fake = FakeProvider(self.root)
        self.enterContext(patch.dict(os.environ, OPENAI_API_KEY="FAUSSE-CLE-GIT",
                                     ANTHROPIC_API_KEY="FAUSSE-CLE-GIT"))
        os.environ.pop("CIRCLE_NODE_TOTAL", None)

    def invoke(self, wid):
        folder = self.root / wid
        folder.mkdir()
        claim = Claim(folder, self.root)
        claim.prepare(wid)
        return run(self.store, wid, "chatgpt", claim, transport=self.fake,
                   today=TODAY, clock=lambda: 201)

    def test_jobs(self):
        for agent in ("chatgpt", "claude"):
            with self.subTest(agent=agent):
                self.run_plan(agent)
        self.assertEqual(self.fake.count(), 14)
        self.assertEqual(self.fake.count("read"), 3)
        self.assertEqual(self.fake.count("cancel"), 0)
        raw = git(self.remote, "show", "phase0-journal:ledger.json")
        for private in (b"resp_test", b"msgbatch_test", b"FAUSSE-CLE", b"Authorization",
                        b"OPENAI_API_KEY", b"ANTHROPIC_API_KEY"):
            self.assertNotIn(private, raw)

    def run_plan(self, agent):
        initial = self.fake.count()
        for number in range(1, 8):
            wid = str(uuid4())
            home = self.root / wid
            home.mkdir()
            claim = Claim(home, self.root)
            self.fake.high = number in (2, 3, 5)

            def job(name):
                return execute(name, agent, number == 7, self.store, wid, claim,
                               home / "workspace", transport=self.fake, today=TODAY)

            self.assertEqual(job("reserver"), 0)
            self.assertEqual(job("prepare"), 0)
            self.assertEqual(job("appeler"), 0)
            if number == 7:
                self.assertEqual(job("lire"), 0)
            self.assertEqual(job("status"), 0)
            self.assertEqual(job("solder"), 0)
            self.assertEqual(self.fake.count(), initial + number)
            entry = self.store.read()["entries"][-1]
            self.assertEqual((entry["agent"], entry["state"], entry["halt"]),
                             (agent, "SOLDEE", False))
            self.assertEqual(entry["observation"]["correct"], "JUSTE")
            self.assertEqual(entry["cents"], 15)
            self.assertEqual(entry["credits"], 45 if number == 7 else 35)

    def test_async_reconciliation_persists_on_refusal(self):
        def seed(book):
            for _ in range(6):
                wid = str(uuid4())
                reserve(book, wid, "chatgpt", 100, today=TODAY)
                settle(book, wid)
            reserve(book, abandoned, "chatgpt", 100, True, today=TODAY)

        abandoned = str(uuid4())
        self.store.update(seed)
        self.fake.mode = "lost"
        self.assertNotEqual(self.invoke(abandoned).code, 0)
        self.assertEqual(self.fake.count(), 1)

        def debit(agent):
            return execute("reserver", agent, False, self.store, str(uuid4()), None,
                           self.root, today=TODAY)

        with patch("phase0.ci.time.time", return_value=700):
            with self.assertRaises(Blocked) as exc:
                debit("chatgpt")
            self.assertEqual(exc.exception.code, 21)
            entries = self.store.read()["entries"]
            self.assertEqual(len(entries), 7)
            last = entries[-1]
            self.assertEqual((last["state"], last["cents"], last["halt"], last["credits"]),
                             ("CONFIRMEE", 15, True, 45))
            self.assertEqual(debit("claude"), 0)
            with self.assertRaises(Blocked) as exc:
                debit("chatgpt")
            self.assertEqual(exc.exception.code, 21)
        self.assertEqual(self.fake.count(), 1)

    def test_tier_halt(self):
        wid = str(uuid4())
        claim = Claim(self.root, self.root)
        self.fake.mode = "tier"

        def job(name, workflow):
            return execute(name, "chatgpt", False, self.store, workflow, claim,
                           self.root / "job", transport=self.fake, today=TODAY)

        for name in ("reserver", "prepare"):
            self.assertEqual(job(name, wid), 0)
        self.assertEqual(job("appeler", wid), 25)
        self.assertEqual(job("status", wid), 25)
        self.assertEqual(job("solder", wid), 0)
        with self.assertRaises(Blocked) as exc:
            job("reserver", str(uuid4()))
        self.assertEqual(exc.exception.code, 21)
        self.assertEqual(self.fake.count(), 1)

    def test_n4_kill(self):
        wid = str(uuid4())
        self.store.update(lambda b: reserve(b, wid, "chatgpt", 200, today=TODAY))
        self.fake.mode = "kill"
        self.assertNotEqual(self.invoke(wid).code, 0)
        self.assertEqual(self.fake.count(), 1)
        self.assertEqual(self.fake.count("killed"), 1)
        self.assertEqual(self.store.read()["entries"][0]["state"], "UTILISEE")
        other = str(uuid4())
        with self.assertRaises(Blocked) as exc:
            self.store.update(lambda b: reserve(b, other, "chatgpt", 799, today=TODAY))
        self.assertEqual(exc.exception.code, 24)
        self.store.update(lambda b: reserve(b, other, "chatgpt", 800, today=TODAY))
        entries = self.store.read()["entries"]
        self.assertEqual([(e["state"], e["cents"]) for e in entries],
                         [("CONFIRMEE", 15), ("UTILISEE", 15)])
        self.assertEqual(self.fake.count(), 1)

    def seed(self, branch, name, content):
        (self.root / name).write_text(content)
        git(self.root, "add", name)
        git(self.root, "commit", "-qm", "fixture")
        git(self.root, "push", str(self.remote), "HEAD:refs/heads/" + branch)

    def test_n8_fetch(self):
        self.store.check()
        self.seed("phase0-journal", "ledger.json", '{"entries":[],"entries":[]}')
        with self.assertRaises(Blocked) as caught:
            self.store.read()
        self.assertEqual(caught.exception.code, 23)
        git(self.root, "switch", "phase0-control")
        self.seed("phase0-control", "CONTROL", "STOP")
        with self.assertRaises(Blocked) as caught:
            self.store.check()
        self.assertEqual(caught.exception.code, 20)

        self.assertEqual(self.fake.count(), 0)

    def test_n6_concurrent(self):
        def fill(book):
            for agent in ("claude", "chatgpt"):
                for n in range(10 if agent == "claude" else 9):
                    key = str(uuid4())
                    reserve(book, key, agent, 100, n == 6, extra=1, today=TODAY)
                    settle(book, key, halt=False)
            for _ in range(12):
                reserve(book, str(uuid4()), "test", 100)
        self.store.update(fill)
        rendezvous = threading.Barrier(2)
        attempts = []

        def pipeline(wid):
            def change(book):
                attempts.append(wid)
                if attempts.count(wid) == 1:
                    rendezvous.wait(timeout=5)
                reserve(book, wid, "chatgpt", 200, extra=1, today=TODAY)
            try:
                GitJournal(self.remote).update(change)
                return 0
            except Blocked as exc:
                return exc.code

        ids = [str(uuid4()), str(uuid4())]
        with ThreadPoolExecutor(2) as pool:
            codes = list(pool.map(pipeline, ids))
        self.assertEqual(sorted(codes), [0, 24])
        self.assertEqual(len(attempts), 3)
        book = self.store.read()
        self.assertEqual(sorted(self.invoke(wid).code for wid in ids), [0, 24])
        self.assertEqual(self.fake.count(), 1)
        self.assertEqual(credits(book), 1140)
        self.assertEqual(sum(e["cents"] for e in book["entries"]), 300)
        self.assertEqual(git(self.remote, "ls-tree", "--name-only", "phase0-journal"),
                         b"ledger.json\n")
        self.assertIn(b"[skip ci]", git(self.remote, "log", "-1", "phase0-journal"))
