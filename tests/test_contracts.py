import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from decimal import Decimal
from pathlib import Path
from uuid import uuid4

import yaml

from phase0.adapters import chatgpt, claude
from phase0.budget_guard import (Blocked, MODELS, ROOT, cents, empty, prices,
                                 probe, reserve, token_limit)
from phase0.report import PROBE, REPORT, grade, observation, publish

TODAY = date(2026, 12, 16)


def fixture(agent):
    return dict(agent=agent, scope="API_PAYANTE" if agent in MODELS else "ETUDE_A_BLANC",
                calls_used=0, c01_auth="ARRETE", c02_mode_c="NON_SUPPORTE",
                c02_mode_b="NON_SUPPORTE", c02_source_url="https://example.invalid/test",
                c02_checked_on="2026-12-16", c04_effort="ARRETE", c05_quota="INCONNU",
                c06_trigger="ARRETE", c06_human_actions=0, c07_async="ARRETE",
                c11_safety="NON_APPLICABLE", mode_c_usable="NON_CONCLUANT",
                comparison_with_a="NON_CONCLUANT", reason_codes=["AUCUN"])


class Contracts(unittest.TestCase):
    def test_schemas(self):
        for validator in [REPORT, PROBE]:
            validator.check_schema(validator.schema)
        answer = dict(probe_id="P0-LOW", answer=50, status="ok", note="somme")
        self.assertTrue(PROBE.is_valid(answer))
        self.assertFalse(PROBE.is_valid(dict(answer, free=True)))
        self.assertEqual(grade(json.dumps(answer), "P0-HIGH", False)[1], "FAUX")
        results = [fixture(a) for a in [*MODELS, "codex", "antigravity"]]
        book = empty()
        entry = reserve(book, str(uuid4()), "claude", 100, today=TODAY)
        obs = observation(entry, "P0-LOW", "low")
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        path = folder / "phase0_report.json"
        publish(path, book, results, [obs], 0)
        data = json.loads(path.read_bytes())
        self.assertTrue(REPORT.is_valid(data))
        self.assertEqual(data["unsettled_eur"], 0.15)
        for obj in [data, data["results"][0], data["observations"][0]]:
            obj["free"] = "value"
            self.assertFalse(REPORT.is_valid(data))
            del obj["free"]
        for leak in ("FAUSSE-CLE", "sk-factice", "github_pat_factice"):
            results[0]["c02_source_url"] = "https://example.invalid/" + leak
            with self.assertRaises(Blocked):
                publish(folder / "bad", book, results, [obs], 0)
            self.assertFalse((folder / "bad").exists())

    def test_secret_google_aiza(self):
        results = [fixture(a) for a in [*MODELS, "codex", "antigravity"]]
        results[0]["c02_source_url"] = "https://example.invalid/AIzaSy0123456789abcdefABCDEF_-012345678"
        book = empty()
        entry = reserve(book, str(uuid4()), "gemini", 100, today=TODAY)
        obs = observation(entry, "P0-LOW", "low")
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        target = folder / "report.json"
        with self.assertRaises(Blocked) as exc:
            publish(target, book, results, [obs], 0)
        self.assertEqual(exc.exception.code, 23)
        self.assertFalse(target.exists())

    def test_pricing(self):
        for agent in MODELS:
            rate = prices(agent, TODAY)["standard"]
            limit = token_limit(rate, 2000)
            self.assertEqual(limit, 4000)
            gemini = agent == "gemini"
            self.assertEqual(cents(rate, 2000, limit, True), 9 if gemini else 6)
            raw = (max(Decimal("2.50"), rate["input"]) * 2000 + rate["output"] * limit) * Decimal("1.32") / 10**6
            self.assertEqual(raw, Decimal("0.08712" if gemini else "0.0594"))
            for length, output in [(2001, 10), (2000, 200)]:
                with self.assertRaises(Blocked) as exc:
                    token_limit(dict(rate, output=Decimal(output)), length)
                self.assertEqual(exc.exception.code, 21)

    def test_requests(self):
        for api in (chatgpt, claude):
            for background in (True, False):
                prompt = probe("P0-HIGH")
                data = api.payload(MODELS[api.NAME], prompt, PROBE.schema, "high", 4000, background)
                raw = json.dumps(data, ensure_ascii=False)
                for key in ["tools", "cache_control", "budget_tokens"]:
                    self.assertNotIn(key, raw)
                self.assertIn(prompt, raw)
                if api == chatgpt:
                    self.assertEqual(data["service_tier"], "default")
                    self.assertIs(data["background"], background)
                    self.assertEqual(data["prompt_cache_options"], {"mode": "explicit"})
                else:
                    if background:
                        self.assertEqual(len(data["requests"]), 1)
                        data = data["requests"][0]["params"]
                    self.assertEqual(data["service_tier"], "standard_only")

    def test_configuration(self):
        text = (ROOT.parent / ".circleci/config.yml").read_text()
        for forbidden in ("parallelism", "max_auto_reruns", "matrix", "webhook", "add_ssh_keys"):
            self.assertNotIn(forbidden, text)
        config = yaml.safe_load(text)
        self.assertEqual(config["executors"]["small"]["resource_class"], "small")
        expected = {"essais": 240, "reserver": 120, "appeler": 180, "solder": 120, "lire": 120}
        self.assertEqual(config["jobs"].keys(), expected.keys())
        for name, job in config["jobs"].items():
            self.assertEqual(job["executor"], "small")
            seconds = 0
            for step in job["steps"]:
                if isinstance(step, dict) and "run" in step:
                    run = step["run"]
                    duration, unit = re.match(r"timeout -k 10 (\d+)([ms]) ", run["command"]).groups()
                    seconds += int(duration) * (60 if unit == "m" else 1)
                    self.assertRegex(run["no_output_timeout"], "^[123]m$")
            self.assertEqual(seconds, expected[name])
        steps = config["jobs"]["appeler"]["steps"]
        key = steps[2]["save_cache"]["key"]
        self.assertEqual(key, "p0-claim-{{ .Environment.CIRCLE_WORKFLOW_ID }}-fin")
        self.assertEqual(steps[4]["restore_cache"]["keys"], [key])
        self.assertNotIn("save_cache", str(config["jobs"]["essais"]))
        groups = config["job-groups"]
        self.assertEqual(len(groups), 4)
        self.assertEqual(set(config["workflows"]), {"a-blanc", *groups})
        for name, flow in config["workflows"].items():
            self.assertEqual(flow["when"], "pipeline.number <= 62")
            if name == "a-blanc":
                self.assertNotIn("context", str(flow))
                continue
            group, = flow["jobs"]
            self.assertEqual(group[name]["serial-group"], "ekera-phase0-paid")
            self.assertIn("and false", group[name]["filters"])
            jobs = groups[name]["jobs"]
            sequence = ["reserver", "appeler"] + (["lire"] if "c07" in name else []) + ["solder"]
            self.assertEqual([list(j) for j in jobs], [[n] for n in sequence])
            for job, role in zip(jobs, sequence):
                actor = "journal" if role in ("reserver", "solder") else job[role]["agent"]
                self.assertEqual(job[role]["context"], ["ekera-p0-" + actor])
                self.assertNotIn("serial-group", job[role])

    def test_group_dependencies(self):
        config = yaml.safe_load((ROOT.parent / ".circleci/config.yml").read_text())
        names = set()
        for group, spec in config["job-groups"].items():
            previous = None
            for job in spec["jobs"]:
                (role, params), = job.items()
                with self.subTest(group=group, role=role):
                    name = params["name"]
                    self.assertTrue(name)
                    self.assertNotIn(name, names)
                    names.add(name)
                    if previous is None:
                        self.assertNotIn("requires", params)
                    else:
                        dependency = {previous: "terminal"} if role == "solder" else previous
                        self.assertEqual(params["requires"], [dependency])
                    previous = name

    def test_dry_run_dependencies(self):
        config = yaml.safe_load((ROOT.parent / ".circleci/config.yml").read_text())
        image = ("cimg/python:3.12.14@sha256:"
                 "e669f9453478898543a474608548453b89ba524956f1a7bb2a3beaa368d7ac35")
        self.assertEqual(config["executors"]["small"]["docker"], [{"image": image}])
        for name, job in config["jobs"].items():
            commands = [s["run"]["command"] for s in job["steps"] if "run" in s]
            if name == "essais":
                install, tests = commands
                self.assertEqual(install.split()[4:], [
                    "python3", "-m", "pip", "install", "--require-hashes", "--no-deps",
                    "--only-binary", ":all:", "-r", "requirements-phase0.txt"])
                self.assertIn("-m unittest", tests)
            else:
                self.assertNotIn("pip", str(job))
        pins = (ROOT.parent / "requirements-phase0.txt").read_text().splitlines()
        packages = []
        for line in pins:
            if not line or line.startswith("#") or line == "--require-hashes":
                continue
            self.assertRegex(line, r"^[\w-]+==[0-9.]+ --hash=sha256:[0-9a-f]{64}$")
            packages.append(line.split("==")[0])
        self.assertCountEqual(packages, ["jsonschema", "attrs", "jsonschema-specifications",
                                         "referencing", "rpds-py", "typing_extensions", "PyYAML"])

    def test_no_leak_on_error(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        key = "FAUSSE-CLE-UNIQUE"
        code = """
import os
from pathlib import Path
from uuid import uuid4
from datetime import date
from phase0.budget_guard import reserve
from phase0.claim import Claim
from phase0.fake_provider import FakeProvider
from phase0.probe_runner import run
from tests.test_runner import Memory
root = Path(os.environ["OUTPUT"])
store = Memory()
wid = str(uuid4())
today = date(2026, 12, 16)
reserve(store.book, wid, "chatgpt", 100, today=today)
claim = Claim(root, root)
claim.prepare(wid)
fake = FakeProvider(root, "lost")
outcome = run(store, wid, "chatgpt", claim, transport=fake, clock=lambda: 101, today=today)
assert outcome.code == 1 and fake.count() == 1
(root / "outcome").write_text(repr(outcome))
"""
        result = subprocess.run([sys.executable, "-B", "-c", code], capture_output=True,
                                env=dict(PATH=os.defpath, OPENAI_API_KEY=key, OUTPUT=str(folder)))
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stdout + result.stderr, b"")
        for path in folder.rglob("*"):
            if path.is_file():
                for word in (key, "Authorization", "OPENAI_API_KEY", "ConnectionResetError"):
                    self.assertNotIn(word.encode(), path.read_bytes())

    def test_disabled(self):
        result = subprocess.run([sys.executable, "-B", "-m", "phase0.ci", "appeler",
                                 "chatgpt", "ordinaire"], capture_output=True)
        self.assertEqual(result.returncode, 20)
        self.assertEqual(result.stdout + result.stderr, b"")
