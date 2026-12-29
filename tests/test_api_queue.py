import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from phase0 import api_queue as q
from phase0.api_budget import reserve, finish, init


class TestQueue(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.box = self.root / "phase0-api"
        self.box.mkdir(mode=0o700)
        self.state = self.root / "state"
        self.state.mkdir(mode=0o700)
        self.control = self.state / "CONTROL"
        self.control.write_bytes(b"SIMULATE\n")
        self.req = self.box / "demo.req"
        self.req.write_bytes(b"01\n")
        self.db = sqlite3.connect(self.state / "simulation.db")
        self.addCleanup(self.db.close)
        init(self.db)

    def go(self):
        return q.process(self.root, self.state, "demo")

    def test_roundtrip(self):
        with patch("socket.socket", side_effect=AssertionError), patch.object(
                q, "simulate", wraps=q.simulate) as call:
            result = json.loads(self.go().read_text())
            self.assertNotIn("demo", str(call.call_args))
            self.assertEqual(result["simulated_micro_usd"], 800)
            self.assertEqual(result["billed_micro_usd"], 0)
            self.assertEqual(self.db.execute("SELECT cost FROM ledger").fetchone(), (800,))
            with self.assertRaises(ValueError):
                self.go()
            call.assert_called_once()

    def test_reject(self):
        for raw in (b"00\n", b"21\n", b"01\nextra", b"a"*200):
            self.req.write_bytes(raw)
            with self.assertRaises(ValueError):
                self.go()
        self.req.unlink()
        self.req.symlink_to(self.control)
        with self.assertRaises(OSError):
            self.go()
        with self.assertRaises(ValueError):
            q.process(self.root, self.state, "../demo")

    def test_stop(self):
        self.control.write_bytes(b"RUN\n")
        with self.assertRaises(ValueError):
            self.go()
        self.control.unlink()
        with self.assertRaises(OSError):
            self.go()

    def test_uncertain(self):
        with patch.object(q, "simulate", side_effect=TimeoutError):
            with self.assertRaises(TimeoutError):
                self.go()
        with self.assertRaises(ValueError):
            reserve(self.db, "next", "2099-01-01", 100)
        self.assertEqual(self.db.execute("SELECT cost FROM ledger").fetchone(), (None,))

    def test_invalid_usage(self):
        data = q.simulate({})
        data["usage"]["input_tokens"] = True
        with patch.object(q, "simulate", return_value=data):
            with self.assertRaises(ValueError):
                self.go()
        self.assertFalse(list(self.box.glob("*.json")))

    def test_limits(self):
        d = "2026-12-01"
        with self.assertRaises(ValueError):
            reserve(self.db, "x", d, 100001)
        with self.db:
            self.db.executemany("INSERT INTO ledger VALUES (?, ?, 100000, 100000)",
                                [(str(i), f"2026-12-{1+i//60:02}",)
                                 for i in range(1800)])
        for day in ("2026-12-30", "2026-12-31"):
            with self.assertRaises(ValueError):
                reserve(self.db, "x", day, 1)
        reserve(self.db, "x", "2027-01-01", 1)
        with self.assertRaises(ValueError):
            finish(self.db, "x", 2)
        finish(self.db, "x", 1)
        with self.assertRaises(ValueError):
            reserve(self.db, "x", "2027-01-01", 1)

    def test_daily(self):
        with self.db:
            self.db.executemany("INSERT INTO ledger VALUES (?, '2026-12-01', 100000, 100000)",
                                [(str(i),) for i in range(60)])
        with self.assertRaises(ValueError):
            reserve(self.db, "x", "2026-12-01", 1)
