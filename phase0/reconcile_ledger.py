"""Reprise conservatrice des écritures interrompues."""

ASYNC_CALL = 7
TTL = 600
RESERVE = 15  # centimes


def reconcile(entries, now):
    for entry in entries:
        # Un job vivant doit garder son exclusivité jusqu'à l'expiration.
        if entry["state"] == "UTILISEE" and now - entry["created"] >= TTL:
            entry.update(state="CONFIRMEE", cents=RESERVE)
            if entry["number"] == ASYNC_CALL:
                entry["halt"] = True
