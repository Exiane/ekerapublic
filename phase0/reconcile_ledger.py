"""Reprise conservatrice des écritures interrompues."""

TTL = 600
RESERVE = 15  # centimes


def reconcile(entries, now):
    for entry in entries:
        # Un job vivant doit garder son exclusivité jusqu'à l'expiration.
        if entry["state"] == "UTILISEE" and now - entry["created"] >= TTL:
            entry.update(state="CONFIRMEE", cents=RESERVE)
