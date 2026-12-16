"""Toutes les sommes du journal sont en centimes entiers."""
import hashlib
import json
from datetime import UTC, date, datetime
from decimal import Decimal, ROUND_CEILING
from pathlib import Path
from uuid import UUID

from .reconcile_ledger import ASYNC_CALL, RESERVE, TTL, reconcile

ROOT = Path(__file__).parent
PRICING = "c00c83263b01b4ae24926e745b109b92d4dabe6187febb04a5aea016cd117d3e"
PROBES = {
    "P0-LOW": "82e5be4ea3fc5a9a33c61d97d40dcbf99a4e94ea3fe5f27c202c6ecd14631c55",
    "P0-HIGH": "9c584a02072c2d02c3879cfd3f217248f16a2ba69d641ceee4caf25dcf49626f",
}
MODELS = {"chatgpt": "gpt-6.2-sol", "claude": "claude-sonnet-5-5", "gemini": "gemini-4-neon"}
# Aucun appel réel avant un plafond propre, décidé à part. Les plafonds communs ne changent pas.
DRY_ONLY = {"gemini"}
MAX_INPUT = 2000
GROUP_LIMIT = 1140
REAL_STOP = 1700
PLAN = [("P0-LOW", "low"), ("P0-HIGH", "low"), ("P0-HIGH", "high"),
        ("P0-LOW", "low"), ("P0-HIGH", "high"), ("P0-LOW", "low"),
        ("P0-LOW", "low")]


class Blocked(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


def require(ok, code):
    if not ok:
        raise Blocked(code)


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


def control(data):
    require(isinstance(data, bytes), 23)
    require(data in (b"RUN", b"RUN\n"), 20)


def workflow(value):
    try:
        require(isinstance(value, str) and str(UUID(value)) == value and UUID(value).int, 24)
    except ValueError:
        raise Blocked(24) from None
    return value


def checked(path, digest, code):
    try:
        data = path.read_bytes()
    except OSError:
        raise Blocked(code) from None
    require(hashlib.sha256(data).hexdigest() == digest, code)
    return data


def probe(name):
    require(name in PROBES, 23)
    return checked(ROOT / "probes" / (name + ".txt"), PROBES[name], 23).decode()


def prices(agent, today=None, path=ROOT / "pricing.json"):
    data = json.loads(checked(path, PRICING, 25), parse_float=Decimal)
    age = (today or datetime.now(UTC).date()) - date.fromisoformat(data["checked_on"])
    require(0 <= age.days <= 7 and MODELS.get(agent) in data["models"], 25)
    return data["models"][MODELS[agent]]


def cents(rate, inputs, outputs, worst=False):
    price = max(rate["input"], Decimal("2.50")) if worst else rate["input"]
    amount = (inputs * price + outputs * rate["output"]) * Decimal("1.32") / 10000
    return int(amount.to_integral_value(rounding=ROUND_CEILING))


def token_limit(rate, size):
    require(0 < size <= MAX_INPUT, 21)
    available = RESERVE * 10000 / Decimal("1.32") - MAX_INPUT * max(
        Decimal("2.50"), rate["input"])
    limit = min(4000, int(available / rate["output"]))
    require(limit >= 1000 and cents(rate, MAX_INPUT, limit, True) <= RESERVE, 21)
    return limit


def empty():
    return dict(entries=[], tests=[], actual_credits=0)


def integer(n):
    return type(n) is int and n >= 0


def validate(book):
    """Refuse les compteurs dérivés incohérents et les champs inconnus."""
    try:
        require(type(book) is dict and book.keys() == empty().keys(), 23)
        entries, tests = book["entries"], book["tests"]
        require(type(entries) is list and type(tests) is list and
                integer(book["actual_credits"]), 23)
        ids = set()
        for test in tests:
            require(workflow(test) not in ids, 23)
            ids.add(test)
        numbers = dict.fromkeys(MODELS, 0)
        for e in entries:
            require(e.keys() == {"workflow", "agent", "number", "created", "state",
                                 "credits", "cents", "halt", "observation", "plan", "light"}, 23)
            require(workflow(e["workflow"]) not in ids, 23)
            ids.add(e["workflow"])
            agent = e["agent"]
            numbers[agent] += 1
            require(integer(e["number"]) and e["number"] == numbers[agent], 23)
            require(integer(e["plan"]) and type(e["light"]) is bool, 23)
            if e["number"] <= 7:
                require(e["plan"] == e["number"] and not e["light"], 23)
            else:
                require(1 <= e["plan"] <= 6, 23)
            require(integer(e["created"]) and type(e["halt"]) is bool, 23)
            expected = 45 if e["number"] == ASYNC_CALL else 35
            require(integer(e["credits"]) and e["credits"] == expected, 23)
            require(e["state"] in ("UTILISEE", "SOLDEE", "CONFIRMEE"), 23)
            require(integer(e["cents"]) and e["cents"] <= RESERVE, 23)
            require(e["state"] == "SOLDEE" or e["cents"] == RESERVE, 23)
            if e["observation"] is not None:
                from .report import validate_observation
                require(e["state"] == "SOLDEE", 23)
                validate_observation(e["observation"], e)
        require(sum(e["state"] == "UTILISEE" for e in entries) <= 1, 23)
    except (AttributeError, KeyError, TypeError, Blocked):
        raise Blocked(23) from None
    return entries


def credits(book):
    return sum(e["credits"] for e in book["entries"]) + 35 * len(book["tests"])


def limits(book):
    entries = validate(book)
    require(book["actual_credits"] < REAL_STOP and credits(book) <= GROUP_LIMIT, 21)
    require(len(entries) * RESERVE <= 300 and len(book["tests"]) <= 12, 21)
    for agent in MODELS:
        count = sum(e["agent"] == agent for e in entries)
        require(count <= 10 and count * RESERVE <= 150, 21)
        require(sum(e["cents"] for e in entries if e["agent"] == agent) <= 150, 21)
    require(sum(e["cents"] for e in entries) <= 300, 21)


def reserve(book, wid, agent, now, asynchronous=False, *, today=None, extra=None, light=False):
    """À appliquer à un instantané jetable, puis publier atomiquement."""
    entries = validate(book)
    workflow(wid)
    reconcile(entries, now)
    own = [e for e in entries if e["agent"] == agent]
    require(not any(e["halt"] for e in own), 21)
    require(wid not in book["tests"] and all(e["workflow"] != wid for e in entries), 24)
    require(all(e["state"] != "UTILISEE" for e in entries), 24)
    if agent == "test":
        limits(dict(book, tests=[*book["tests"], wid]))
        book["tests"].append(wid)
        return
    rate = prices(agent, today)
    number = len(own) + 1
    require(number <= 10, 21)
    require(asynchronous == (number == ASYNC_CALL), 24)
    token_limit(rate["batch" if asynchronous and agent != "chatgpt" else "standard"], MAX_INPUT)
    # Les appels de réserve exigent un choix explicite de la sonde à reprendre.
    require(number <= 7 or (type(extra) is int and 1 <= extra <= 6), 24)
    require(not light or number > 7, 24)
    entry = dict(workflow=wid, agent=agent, number=number, created=now,
                 plan=number if number <= 7 else extra, light=light,
                 state="UTILISEE", cents=RESERVE, credits=45 if asynchronous else 35,
                 halt=False, observation=None)
    limits(dict(book, entries=[*entries, entry]))
    entries.append(entry)
    return entry


def active(book, wid, agent, now, nodes=None):
    limits(book)
    workflow(wid)
    require(nodes in (None, "1"), 24)
    own = [e for e in book["entries"] if e["agent"] == agent]
    require(own and not any(e["halt"] for e in own), 24)
    e = own[-1]
    require(e["workflow"] == wid and e["state"] == "UTILISEE"
            and 0 <= now - e["created"] < TTL, 24)
    return e


def settle(book, wid, cost=None, halt=None):
    """Sans résultat ni coût connu, une soumission asynchrone reste incertaine."""
    for e in validate(book):
        if e["workflow"] == workflow(wid) and e["state"] == "UTILISEE":
            require(cost is None or integer(cost) and cost <= RESERVE, 21)
            if halt is None:
                halt = e["number"] == ASYNC_CALL and cost is None
            require(type(halt) is bool, 23)
            e.update(state="SOLDEE", cents=RESERVE if cost is None else cost, halt=halt)
            return
    raise Blocked(24)
