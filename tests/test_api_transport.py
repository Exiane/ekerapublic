import sqlite3
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch

from phase0 import api_transport as t
from phase0.api_budget import init
from phase0.budget_guard import prices
from datetime import date

NOW = 1800000000
S = t.Statement("demo", NOW-3600, NOW+86400, NOW, t.GRANT, 0, False, False, True)


class TestDormant(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        init(self.db)
        self.conn = Mock()
        self.reply = self.conn.getresponse.return_value
        self.reply.status = 200
        self.reply.getheader.side_effect = lambda name, *a: (
            "Application/JSON; charset=utf-8" if name == "Content-Type" else None)
        self.reply.read.return_value = t.encode(dict(
            model=t.MODEL, stop_reason="end_turn",
            content=[dict(type="text", text='{"analyse":"exemple"}')],
            usage=dict(input_tokens=200, output_tokens=40, service_tier="standard",
                       cache_read_input_tokens=0, cache_creation_input_tokens=0)))

    def test_locked(self):
        with patch("socket.socket", side_effect=AssertionError):
            for fn, args in [(t.send, ()), (t._channel, ()), (t._exchange, (1,))]:
                with self.assertRaises(PermissionError):
                    fn(*args)

    def test_balance(self):
        self.assertEqual(t.available(S, "demo", NOW, 0), 180000000)
        self.assertEqual(t.available(replace(S, remaining=20100000), "demo", NOW, 0), 100000)
        self.assertEqual(t.available(replace(S, remaining=19999999), "demo", NOW, 0), 0)
        self.assertEqual(t.available(S, "demo", NOW, 179999999), 1)

    def test_refusals(self):
        for change in (dict(organization="other"), dict(auto_reload=True), dict(invoiced=True),
                       dict(exclusive=False), dict(purchased=1), dict(remaining=True),
                       dict(observed=NOW-301), dict(observed=NOW+1), dict(expires=NOW+120),
                       dict(remaining=t.GRANT+1), dict(remaining=-1)):
            with self.assertRaises(ValueError):
                t.available(replace(S, **change), "demo", NOW, 0)
        with self.assertRaises(ValueError):
            t.available(None, "demo", NOW, 0)

    def run_fake(self, job="demo", statement=S):
        with patch.object(t, "_headers", return_value={}), patch.object(t, "_locked", return_value=None), patch.object(
                t, "_channel", return_value=self.conn), patch.object(t, "time", return_value=NOW), patch.object(
                t, "prices", return_value=prices("claude", date(2026, 12, 16))):
            return t._rehearse(self.db, job, 1, statement, "demo")

    def test_protocol(self):
        self.assertEqual(self.run_fake(), ({"analyse": "exemple"}, 800))
        args = self.conn.request.call_args.args
        self.assertEqual(args[:2], ("POST", "/v1/messages"))
        self.assertNotIn(b"demo", args[2])
        self.assertNotIn("x-api-key", args[3])
        self.assertEqual(args[3]["Accept-Encoding"], "identity")
        self.conn.close.assert_called_once()
        with self.assertRaises(ValueError):
            self.run_fake()

    def test_no_credit(self):
        with self.assertRaises(ValueError):
            self.run_fake(statement=replace(S, remaining=20099999))
        self.conn.request.assert_not_called()

    def test_timeout(self):
        self.reply.read.side_effect = TimeoutError
        with self.assertRaises(RuntimeError):
            self.run_fake()
        with self.assertRaises(ValueError):
            self.run_fake("second")
        self.conn.request.assert_called_once()
        self.assertEqual(self.db.execute("SELECT cost FROM ledger").fetchone(), (None,))

    def test_http(self):
        with patch.object(t, "_headers", return_value={}), patch.object(t, "_channel", return_value=self.conn):
            for status in (301, 401, 429, 500):
                self.reply.status = status
                with self.assertRaises(ValueError):
                    t._exchange(1)
            self.reply.status = 200
            for raw in (b"x"*65537, b'{"a":1,"a":2}'):
                self.reply.read.return_value = raw
                with self.assertRaises(ValueError):
                    t._exchange(1)

    def test_expired_after_reserve(self):
        with patch.object(t, "time", side_effect=[NOW, NOW+301]), patch.object(
                t, "prices", return_value=prices("claude", date(2026, 12, 16))), patch.object(
                t, "_exchange") as exchange:
            with self.assertRaises(ValueError):
                t._rehearse(self.db, "demo", 1, S, "demo")
            exchange.assert_not_called()
        self.assertEqual(self.db.execute("SELECT cost FROM ledger").fetchone(), (None,))
