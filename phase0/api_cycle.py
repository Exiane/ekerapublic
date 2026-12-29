"""Contrôle du cycle Ultra, exclusivement pour répétitions sans réseau."""
from datetime import datetime
import json
import re
from zoneinfo import ZoneInfo
from .api_budget import CALL, _write
from .budget_guard import unique

LIMIT = 200_000_000
DAY = 8_000_000
CENT = 10_000


def balance(raw, statement, organization, now):
    from .api_transport import available
    # Réutilise les refus de configuration, y compris exclusivité et hors-forfait.
    available(statement, organization, now, 0)
    if type(raw) is not bytes or len(raw) > 512:
        raise ValueError
    row = json.loads(raw.decode(), object_pairs_hook=unique)
    if type(row) is not dict or set(row) != {
            "remaining_usd_cents", "observed", "expires_utc", "enabled"}:
        raise ValueError
    cents, seen = row["remaining_usd_cents"], row["observed"]
    expiry = datetime.fromtimestamp(statement.expires, ZoneInfo("UTC")).strftime(
        "%Y-%m-%dT%H:%M:%S.000Z")
    if (row["enabled"] is not False or row["expires_utc"] != expiry
            or type(cents) is not int or not 0 <= cents <= 20000
            or type(seen) is not int or not statement.start <= seen <= now
            or now - seen > 60 or abs(statement.remaining - cents * CENT) >= CENT):
        raise ValueError("lecture non concordante")
    # Une unité d'affichage en réserve, même en cas d'arrondi.
    return max(0, min(statement.remaining, cents * CENT - CENT))


def reserve(db, job, raw, statement, organization, now):
    if type(job) is not str or not re.fullmatch(r"[a-z0-9-]{1,48}", job):
        raise ValueError("identifiant incorrect")
    remaining = balance(raw, statement, organization, now)
    day = datetime.fromtimestamp(now, ZoneInfo("Europe/Paris")).date().isoformat()
    with _write(db):
        db.execute("""CREATE TABLE IF NOT EXISTS cycles (
            job TEXT PRIMARY KEY, org TEXT NOT NULL, start INTEGER NOT NULL,
            expiry INTEGER NOT NULL, stamp INTEGER NOT NULL, before_call INTEGER NOT NULL)""")
        if db.execute("""SELECT 1 FROM ledger l LEFT JOIN cycles c ON l.job=c.job
            WHERE l.cost IS NULL OR c.job IS NULL OR c.org<>? OR c.stamp>?
            OR (c.start<>? AND c.expiry>?) OR (c.start=? AND c.expiry<>?) LIMIT 1""",
            (organization, now, statement.start, statement.start,
             statement.start, statement.expires)).fetchone():
            raise ValueError("registre incohérent ou appel incertain")
        prior = db.execute("""SELECT c.before_call-l.cost FROM cycles c
            JOIN ledger l ON l.job=c.job WHERE c.start=? ORDER BY c.rowid DESC LIMIT 1""",
            (statement.start,)).fetchone()
        daily = db.execute("SELECT COALESCE(SUM(cost),0) FROM ledger WHERE day=?",
                           (day,)).fetchone()[0]
        credit = min(LIMIT if prior is None else prior[0], remaining)
        if daily + CALL > DAY or credit < CALL or db.execute(
                "SELECT 1 FROM ledger WHERE job=?", (job,)).fetchone():
            raise ValueError("plafond, doublon ou solde insuffisant")
        db.execute("INSERT INTO ledger(job,day,amount) VALUES(?,?,?)", (job, day, CALL))
        db.execute("INSERT INTO cycles VALUES(?,?,?,?,?,?)",
                   (job, organization, statement.start, statement.expires, now, credit))
        return credit


def preflight(raw, statement, organization, now):
    """Le lecteur seul ne constitue jamais une autorisation."""
    return dict(observed_limit=balance(raw, statement, organization, now),
                enabled=False, eligible_jobs=())


if __name__ == "__main__":
    # Contrôle de câblage uniquement avec la sortie de tests/read_ultra.mjs.
    import sys
    from .api_transport import Statement
    expiry = int(datetime.fromisoformat("2030-06-08T07:00:00+00:00").timestamp())
    fake = Statement("fixture", expiry-28*86400, expiry, expiry-3600,
                     12_340_000, 0, False, False, True)
    print(json.dumps(preflight(sys.stdin.buffer.read(513), fake, "fixture", fake.observed)))
