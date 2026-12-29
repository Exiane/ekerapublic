import json
import sqlite3
import unittest
from dataclasses import replace
from datetime import datetime, timezone, date
from unittest.mock import patch

from phase0 import api_cycle as c, api_transport as t
from phase0.api_budget import init, finish, CALL
from phase0.budget_guard import prices

NOW = 1800000000
S = t.Statement("test", NOW-60, NOW+28*86400, NOW, c.LIMIT, 0, False, False, True)


def sample(s=S, **kw):
    expiry = datetime.fromtimestamp(s.expires, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    return json.dumps(dict(dict(remaining_usd_cents=s.remaining//10000,
                                observed=s.observed, enabled=False, expires_utc=expiry), **kw)).encode()


class Cycle(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        init(self.db)

    def book(self, job, s=S):
        return c.reserve(self.db, job, sample(s), s, "test", s.observed)

    def test_closed(self):
        for raw in (None, b"{}", sample(observed=NOW-61), sample(enabled=True),
                    sample(expires_utc="other"), sample(remaining_usd_cents=19900)):
            with self.assertRaises(ValueError):
                c.balance(raw, S, "test", NOW)

    def test_uncertain(self):
        self.book("one")
        with self.assertRaises(ValueError):
            self.book("two")
        finish(self.db, "one", CALL)
        with self.assertRaises(ValueError):
            self.book("one")
        self.assertEqual(self.book("two"), c.LIMIT-10000-CALL)

    def test_days_and_cycle(self):
        for i in range(1999):
            s = replace(S, observed=NOW+(i//80)*86400)
            self.book(str(i), s)
            finish(self.db, str(i), CALL)
            if i == 79:
                with self.assertRaises(ValueError):
                    self.book("day", s)
        with self.assertRaises(ValueError):
            self.book("too-much", s)
        with self.assertRaises(ValueError):
            self.book("overlap", replace(s, start=s.observed))
        new = replace(S, start=S.expires, observed=S.expires, expires=S.expires+28*86400)
        self.assertEqual(self.book("next", new), c.LIMIT-10000)

    def test_bridge(self):
        with patch.object(t, "prices", return_value=prices("claude",date(2026,12,16))), \
                patch.object(t,"time",return_value=NOW), patch.object(t,"_exchange") as send:
            with self.assertRaises(ValueError):
                t.rehearse_ultra(self.db, 20, S, "test", None)
            with self.assertRaises(PermissionError):
                t.rehearse_ultra(self.db, 20, S, "test", sample())
            send.assert_not_called()
            self.assertEqual(self.db.execute("SELECT job,cost FROM ledger").fetchone(),
                             ("v1-020", None))

    def test_bad_job(self):
        for job in ("../job", "", True, "a"*49):
            with self.assertRaises(ValueError):
                self.book(job)
