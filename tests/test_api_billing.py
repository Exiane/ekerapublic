import json
import unittest
from unittest.mock import patch

from phase0.api_billing import PAGE, instant, read_snapshot, usd


class Billing(unittest.TestCase):
    def setUp(self):
        self.row = dict(source="ultra_monthly", issued="$200.00", remaining="168,25 $ USD",
                        start="2026-12-15T12:00:00Z", expires="2027-01-15T12:00:00Z")
        self.data = dict(page=PAGE, organization="example", section="Crédits promotionnels",
                         grants=[self.row], observed="2027-01-01T00:00:00Z",
                         purchased="$0.00", auto_reload=False, invoiced=False, exclusive=True)

    def read(self, **changes):
        return read_snapshot(json.dumps(dict(self.data, **changes)).encode(),
                             "example", instant("2027-01-01T00:01:00Z"), 31750000)

    def test_midcycle(self):
        with patch("socket.socket", side_effect=AssertionError):
            self.assertEqual(self.read(), dict(included=168250000, conservative=148250000,
                                               projection_only=168250000, enabled=False))

    def test_currency(self):
        self.assertEqual(usd("0,000001 $"), 1)
        for value in (True, "$2e2", "200", "$1,000", "10,00 €", "$-1.00", "1.00"):
            with self.assertRaises(ValueError):
                usd(value)

    def test_uncertain(self):
        for change in (dict(grants=[]), dict(grants=[self.row]*2), dict(organization="other"),
                       dict(page=PAGE+"/other"), dict(auto_reload=None), dict(exclusive=False),
                       dict(invoiced=True), dict(purchased="$0.01"), dict(section="Total"),
                       dict(observed="2026-12-31T23:50:00Z")):
            with self.assertRaises(ValueError):
                self.read(**change)

    def test_grant(self):
        for change in (dict(source="generic"), dict(issued="$100.00"), dict(remaining="$200.01"),
                       dict(expires="2027-01-15"), dict(expires="2027-01-01T00:02:00Z")):
            with self.assertRaises(ValueError):
                self.read(grants=[dict(self.row, **change)])

    def test_empty(self):
        self.row.update(remaining="$0.00")
        self.assertEqual(self.read()["projection_only"], 0)
