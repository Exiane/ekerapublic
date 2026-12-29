"""Phase 0, mode Messages synchrone. Exclusivement en mémoire, sans réseau."""
import json
from math import ceil
import os
import re
import sqlite3
import stat
import sys
from contextlib import closing
from datetime import date, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from zoneinfo import ZoneInfo

from . import api_budget as budget
from .adapters import claude, encode
from .budget_guard import MODELS, ROOT, checked, prices, unique
from .fake_provider import FakeProvider

DIGEST = "383a0e6a07fa21d32a7e416136258b67394b9642b0a4a5e7cf15198c20eb8827"
MODEL = MODELS["claude"]
SCHEMA = {"type": "object", "additionalProperties": False,
          "required": ["analyse"], "properties": {"analyse": {"type": "string"}}}


def simulate(body):
    # Le témoin historique est une sonde arithmétique. Aucun accès aux variables
    # d'environnement ni au transport HTTP. La réponse reste celle du témoin.
    with TemporaryDirectory() as tmp:
        status, raw, has_rate_headers = FakeProvider(tmp).request(
            "POST", "/v1/messages", {"x-api-key": "FAUSSE-CLE"}, encode(body))
    if status != 200 or not has_rate_headers:
        raise ValueError
    return json.loads(raw, object_pairs_hook=unique)


def read_small(path):
    with open(path, "rb", opener=lambda p, f: os.open(
            p, f | os.O_NOFOLLOW | os.O_NONBLOCK)) as src:
        if not stat.S_ISREG(os.fstat(src.fileno()).st_mode):
            raise ValueError
        return src.read(65)


def process(root, state, job):
    if not re.fullmatch(r"[a-z0-9-]{1,48}", job):
        raise ValueError
    for folder in (root, root / "phase0-api", state):
        if not stat.S_ISDIR(folder.lstat().st_mode):
            raise ValueError
    if state.stat().st_mode & 0o077 or state.stat().st_uid != os.getuid():
        raise ValueError
    box = root / "phase0-api"
    if box.stat().st_mode & 0o022 or box.stat().st_uid != os.getuid():
        raise ValueError
    raw = read_small(box / (job + ".req"))
    if not re.fullmatch(rb"(0[1-9]|1[0-9]|20)\n", raw):
        raise ValueError
    tasks = checked(ROOT / "api_tasks.txt", DIGEST, 25).decode().splitlines()
    prompt = ("Sur une ETI fictive uniquement, invente un cas chiffré, sa solution "
              "et un critère vérifiable. " + tasks[int(raw)-1])
    body = claude.payload(MODEL, prompt, SCHEMA, "low", 2000, False)
    rate = prices("claude", today=date(2026, 12, 16))["standard"]  # fixture datée
    day = datetime.now(ZoneInfo("Europe/Paris")).date().isoformat()
    dest = box / (job + ".simulation.json")
    if os.path.lexists(dest) or read_small(state / "CONTROL") != b"SIMULATE\n":
        raise ValueError
    with closing(sqlite3.connect(state / "simulation.db", timeout=3)) as db:
        budget.init(db)
        budget.reserve(db, job, day, budget.CALL)
        if read_small(state / "CONTROL") != b"SIMULATE\n":
            raise ValueError
        data = simulate(body)
        tier, (n, cached, m, _), cut, answer = claude.decode(data, False)
        usage = data["usage"]
        if (not tier or cut or data["model"] != MODEL or len(data["content"]) != 1
                or set(usage) != {"input_tokens", "output_tokens", "service_tier",
                                  "cache_read_input_tokens", "cache_creation_input_tokens"}
                or any(type(x) is not int or x < 0 for x in
                       (n, m, cached, usage["cache_creation_input_tokens"]))
                or cached or usage["cache_creation_input_tokens"] or not 0 < n <= 2000
                or not 0 < m <= 2000 or not answer):
            raise ValueError
        cost = ceil(n * rate["input"] + m * rate["output"])
        fixture = json.loads(answer, object_pairs_hook=unique)
        if fixture != {"probe_id": "P0-LOW", "status": "ok", "answer": 50, "note": "somme"}:
            raise ValueError
        result = dict(simulation=True, task=int(raw), job=job, day=day, model=MODEL,
                      input_tokens=n, output_tokens=m, simulated_micro_usd=cost,
                      billed_micro_usd=0, probe_only=fixture)
        # Publication sans écrasement. Une panne conserve la réservation.
        with dest.open("xb") as out:
            out.write(encode(result) + b"\n")
            out.flush()
            os.fsync(out.fileno())
        budget.finish(db, job, cost)
    return dest


if __name__ == "__main__":
    try:
        _, repo, private, name = sys.argv
        process(Path(repo), Path(private), name)
    except Exception:
        sys.exit("Arrêt. Vérifier la commande, la demande, CONTROL et le journal avant reprise.")
