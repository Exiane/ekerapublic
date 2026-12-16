"""Points d'entrée des jobs. La configuration livrée ne permet aucun envoi réel."""
import json
import os
import sys
import time
from pathlib import Path

from .budget_guard import DRY_ONLY, Blocked, active, require, reserve, settle, workflow
from .claim import Claim
from .journal import GitJournal
from .probe_runner import run
from .report import validate_observation

# L'activation nécessitera une révision du code et les preuves correspondantes.
C11_VERIFIED = False
COMPLIANCE = {}


def execute(step, agent, asynchronous, store, wid, claim, directory, **options):
    workflow(wid)
    pending = directory / "pending.json"
    result = directory / "result.json"
    if step == "status":
        record = json.loads((result if result.exists() else pending).read_bytes())
        require(record["workflow"] == wid and type(record["code"]) is int, 24)
        return record["code"]
    if step == "reserver":
        def debit(book):
            store.check()
            previous = next((e for e in book["entries"] if e["state"] == "UTILISEE"), None)
            try:
                reserve(book, wid, agent, int(time.time()), asynchronous, today=options.get("today"))
            except Blocked as exc:
                # Publier la reprise même si elle interdit la réservation demandée.
                if previous is not None and previous["state"] == "CONFIRMEE" and previous["halt"]:
                    return exc.code
                raise
        refusal = store.update(debit)
        if refusal is not None:
            raise Blocked(refusal)
        return 0
    if step == "prepare":
        store.check()
        active(store.read(), wid, agent, time.time(), os.environ.get("CIRCLE_NODE_TOTAL"))
        claim.prepare(wid)
        return 0
    if step == "clear":
        claim.copy.unlink()
        claim.copy.parent.rmdir()
        return 0
    if step == "solder":
        def finish(book):
            # Une interruption sans résultat ne donne droit à aucune réduction.
            data = json.loads(result.read_bytes()) if result.exists() else None
            if data is None:
                settle(book, wid)
                return
            require(data["workflow"] == wid and type(data["halt"]) is bool, 24)
            obs = data["observation"]
            entry = next(e for e in book["entries"] if e["workflow"] == wid)
            if obs is not None:
                validate_observation(obs, entry)
            settle(book, wid, halt=data["halt"])
            entry["observation"] = obs
        store.update(finish)
        return 0
    require(step in ("appeler", "lire"), 24)
    if step == "lire":
        document = json.loads(pending.read_bytes())
        require(document["workflow"] == wid and asynchronous and document["ticket"], 24)
        options["ticket"] = document["ticket"]
        options["terminal_seen"] = document.get("terminal") is True
    outcome = run(store, wid, agent, claim, **options)
    directory.mkdir(exist_ok=True, mode=0o700)
    if outcome.ticket:
        path = pending
        record = dict(workflow=wid, ticket=outcome.ticket, terminal=outcome.ticket_terminal)
    else:
        path = result
        record = dict(workflow=wid, halt=outcome.halt, observation=outcome.obs)
    record["code"] = outcome.code
    with path.open("x") as out:
        json.dump(record, out, allow_nan=False)
    return outcome.code


def main():
    try:
        step, agent, variant = sys.argv[1:]
        require(agent not in DRY_ONLY, 20)
        require(C11_VERIFIED and agent in COMPLIANCE, 20)
        source, checked = COMPLIANCE[agent]
        require(source.startswith("https://") and checked, 20)
        code = execute(step, agent, variant == "c07", GitJournal(),
                       os.environ.get("CIRCLE_WORKFLOW_ID"), Claim(), Path("/tmp/p0-job"))
        # Persister la mesure avant que l'étape status rende le code du job.
        return 0 if step in ("appeler", "lire") else code
    except Blocked as exc:
        return exc.code
    except Exception:
        return 23


if __name__ == "__main__":
    sys.exit(main())
