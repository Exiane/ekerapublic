"""Journal local des simulations API. Montants entiers en microdollars US."""
from contextlib import contextmanager
from datetime import date, timedelta

CALL, DAILY, MONTHLY = 100_000, 6_000_000, 180_000_000


@contextmanager
def _write(db):
    if db.in_transaction:
        raise ValueError("transaction déjà ouverte")
    db.execute("BEGIN IMMEDIATE")
    try:
        yield
        db.execute("COMMIT")
    except BaseException:
        if db.in_transaction:
            db.execute("ROLLBACK")
        raise


def init(db):
    with _write(db):
        db.execute("""
            CREATE TABLE IF NOT EXISTS ledger (
                job TEXT PRIMARY KEY NOT NULL,
                day TEXT NOT NULL,
                amount INTEGER NOT NULL CHECK(amount BETWEEN 1 AND 100000),
                cost INTEGER CHECK(cost BETWEEN 0 AND amount)
            )
        """)


def reserve(db, job, day, amount):
    """Réserver avant simulation. Une issue incertaine bloque toute la file."""
    if type(job) is not str or not job.strip() or type(day) is not str:
        raise ValueError("identifiant ou jour invalide")
    today = date.fromisoformat(day)
    if today.isoformat() != day or today.toordinal() <= 30:
        raise ValueError("jour invalide")
    if type(amount) is not int or not 0 < amount <= CALL:
        raise ValueError("plafond par appel ou montant invalide")
    first = (today - timedelta(days=30)).isoformat()
    with _write(db):
        if db.execute("""
            SELECT 1 FROM ledger WHERE cost IS NULL OR job=? OR day>? LIMIT 1
        """, (job, day)).fetchone():
            raise ValueError("réservation en attente, doublon ou date antérieure")
        # La fenêtre de 31 jours englobe toujours le mois civil en cours.
        daily, rolling = db.execute("""
            SELECT COALESCE(SUM(CASE WHEN day=? THEN cost ELSE 0 END), 0),
                   COALESCE(SUM(cost), 0)
              FROM ledger WHERE day>=?
        """, (day, first)).fetchone()
        if daily + amount > DAILY or rolling + amount > MONTHLY:
            raise ValueError("plafond journalier ou mensuel")
        db.execute("INSERT INTO ledger(job, day, amount) VALUES (?, ?, ?)",
                   (job, day, amount))


def finish(db, job, cost):
    """Solder une fois. Toute anomalie conserve la réservation ouverte."""
    if type(job) is not str or type(cost) is not int or not 0 <= cost <= CALL:
        raise ValueError("identifiant ou coût invalide")
    with _write(db):
        changed = db.execute("""
            UPDATE ledger SET cost=? WHERE job=? AND cost IS NULL AND amount>=?
        """, (cost, job, cost))
        if changed.rowcount != 1:
            raise ValueError("réservation absente, soldée ou insuffisante")
