"""Messages, préparation hors ligne. Aucun point d'entrée actif."""
import json
import re
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime
from http.client import HTTPSConnection
from math import ceil
from time import time
from ssl import create_default_context
from zoneinfo import ZoneInfo

from . import api_budget as budget
from .adapters import claude, encode
from .api_queue import DIGEST, MODEL, PREFIX, ROOT, SCHEMA
from . import api_cycle
from .budget_guard import checked, prices, unique

GRANT = 200_000_000  # micro-USD
MAX_BYTES = 65536


@dataclass(frozen=True)
class Statement:
    # Entrée de confiance à fournir hors dépôt, jamais par la demande.
    organization: str
    start: int
    expires: int
    observed: int
    remaining: int
    purchased: int
    auto_reload: bool
    invoiced: bool
    exclusive: bool


def available(s, organization, now, spent):
    """Minimum conservateur entre solde inclus et plafond local."""
    if (type(s) is not Statement or type(organization) is not str
            or not organization.strip() or s.organization != organization
            or any(type(x) is not int for x in
                   (now, spent, s.start, s.expires, s.observed, s.remaining, s.purchased))
            or not 0 < s.start <= s.observed <= now < s.expires - 120
            or s.expires - s.start > 32 * 86400 or now - s.observed > 300
            or not 0 <= s.remaining <= GRANT or not 0 <= spent <= budget.MONTHLY
            or s.purchased != 0 or s.auto_reload is not False
            or s.invoiced is not False or s.exclusive is not True):
        raise ValueError("crédit non vérifié")
    return max(0, min(s.remaining - (GRANT - budget.MONTHLY),
                      budget.MONTHLY - spent))


def _locked():
    raise PermissionError("transport désactivé sans déverrouillage automatique")


def send(*args, **kwargs):
    # Aucun argument, fichier CONTROL ou changement de date ne peut activer ce code.
    _locked()


def _channel() -> HTTPSConnection:
    _locked()
    return HTTPSConnection("api.anthropic.com", 443, timeout=15,
                           context=create_default_context())


def _headers():
    # Aucune source de clé ni authentification de secours.
    _locked()


def _exchange(task):
    if type(task) is not int or not 1 <= task <= 20:
        raise ValueError
    tasks = checked(ROOT / "api_tasks.txt", DIGEST, 25).decode().splitlines()
    body = claude.payload(MODEL, PREFIX + tasks[task-1], SCHEMA, "low", 2000, False)
    headers = {"Accept-Encoding": "identity", "Content-Type": "application/json", "anthropic-version": "2023-06-01"}
    headers.update(_headers())
    with closing(_channel()) as conn:
        conn.request("POST", "/v1/messages", encode(body), headers)
        reply = conn.getresponse()
        if (reply.status != 200 or reply.getheader("Content-Encoding") is not None
                or reply.getheader("Content-Type", "").split(";")[0].strip().lower() != "application/json"):
            raise ValueError("réponse refusée")
        raw = reply.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError
        return json.loads(raw.decode("utf-8"), object_pairs_hook=unique)


def _decode(data, rate):
    tier, (n, cached, m, _), cut, answer = claude.decode(data, False)
    u = data["usage"]
    if (data["model"] != MODEL or not tier or cut or not answer or len(data["content"]) != 1
            or set(u) != {"input_tokens", "output_tokens", "service_tier",
                          "cache_read_input_tokens", "cache_creation_input_tokens"}
            or any(type(x) is not int for x in (n, m, cached, u["cache_creation_input_tokens"]))
            or cached or u["cache_creation_input_tokens"] or not 0 < n <= 2000
            or not 0 < m <= 2000):
        raise ValueError
    value = json.loads(answer, object_pairs_hook=unique)
    if (type(value) is not dict or set(value) != {"analyse"}
            or type(value["analyse"]) is not str or not value["analyse"].strip()
            or len(value["analyse"]) > 4000):
        raise ValueError
    return value, ceil(n * rate["input"] + m * rate["output"])


def _rehearse(db, job, task, statement, organization, *, reading=None):
    """Registre de test distinct. Réservation avant vérification atomique du cumul."""
    if not re.fullmatch(r"[a-z0-9-]{1,48}", job) or type(task) is not int or not 1 <= task <= 20:
        raise ValueError
    now = int(time())
    if reading is None and available(statement, organization, now, 0) < budget.CALL:
        raise ValueError
    rate = prices("claude")["standard"]
    if not 0 < ceil(2000 * (rate["input"] + rate["output"])) <= budget.CALL:
        raise ValueError
    if reading is not None:
        api_cycle.reserve(db, job, reading, statement, organization, now)
        api_cycle.balance(reading, statement, organization, int(time()))
    else:
        zone = ZoneInfo("Europe/Paris")
        day = datetime.fromtimestamp(now, zone).date().isoformat()
        first = datetime.fromtimestamp(statement.start, zone).date().isoformat()
        budget.reserve(db, job, day, budget.CALL)
        # Un refus au second contrôle garde la réservation ouverte et bloque la file.
        spent = db.execute("SELECT COALESCE(SUM(cost),0) FROM ledger WHERE day>=?",
                           (first,)).fetchone()[0]
        if available(statement, organization, int(time()), spent) < budget.CALL:
            raise ValueError
    _locked()
    try:
        result, cost = _decode(_exchange(task), rate)
    except Exception:
        raise RuntimeError("résultat incertain, file bloquée") from None
    budget.finish(db, job, cost)
    return result, cost


def rehearse_ultra(db, rank, statement, organization, reading):
    """Entrée Ultra. Un relevé absent ne bascule jamais sur le mode historique."""
    if type(reading) is not bytes:
        raise ValueError
    # Ces numéros servent uniquement à tester le raccordement hors ligne.
    return _rehearse(db, f"v1-{rank:03}", rank, statement, organization, reading=reading)
