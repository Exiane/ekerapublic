"""Supervision Linux. Le job de lecture ne dispose pas de chemin de soumission."""
import copy
import json
import os
import select
import signal
import time
from dataclasses import dataclass
from multiprocessing.sharedctypes import RawValue

from . import adapters
from .adapters import chatgpt, claude, gemini
from .budget_guard import (Blocked, MODELS, PLAN, active, cents, integer, prices,
                           probe, require, token_limit)
from .reconcile_ledger import ASYNC_CALL, TTL
from .report import PROBE, grade, observation

APIS = {"chatgpt": chatgpt, "claude": claude, "gemini": gemini}
CALL_WINDOW = 120
ASYNC_WINDOW = 180 + 120  # Durées maximales des jobs de soumission et de lecture.


@dataclass
class Outcome:
    code: int
    obs: dict | None = None
    ticket: str | None = None
    halt: bool = False
    quota: str = "INCONNU"
    ticket_terminal: bool = False

    @property
    def reason(self):
        return {2: "AUTH_REFUSEE", 3: "SCHEMA_REFUSE", 20: "ARRET_DEMANDE",
                21: "PLAFOND", 22: "DELAI", 23: "CONTROLE_ILLISIBLE",
                24: "RESERVATION_INVALIDE", 25: "TARIF_INVALIDE"}.get(self.code,
                "REPONSE_COUPEE" if self.obs and self.obs["state"] == "INCOMPLET" else "AUCUN")


def supervised(action, check, deadline, interval):
    """Le fils est chef de session avant toute E/S avec le fournisseur."""
    require(time.monotonic() < deadline and interval > 0, 22)
    reader, writer = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(reader)
        try:
            os.setsid()
            try:
                result = action()
                msg = [0, result]
            except adapters.Refused:
                msg = [2, None]
            except Blocked as exc:
                msg = [exc.code, None]
            except BaseException:
                msg = [1, None]
            os.write(writer, adapters.encode(msg))
        finally:
            os._exit(0)
    os.close(writer)
    try:
        next_check = time.monotonic() + interval
        while True:
            now = time.monotonic()
            require(now < deadline, 22)
            if now >= next_check:
                # Ne pas laisser un fetch lent repousser la limite de l'appel.
                supervised(check, lambda: None, deadline, max(1, deadline - now))
                next_check += interval
                continue
            if select.select([reader], [], [], min(next_check, deadline) - now)[0]:
                data = os.read(reader, 4096)
                require(data, 1)
                require(time.monotonic() < deadline, 22)
                code, result = json.loads(data)
                require(code == 0, code)
                return result
    finally:
        os.close(reader)
        try:
            os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        os.waitpid(pid, 0)


def writes_cache(data, writing=False):
    if isinstance(data, dict):
        return any(writes_cache(v, writing or "cache_creation" in k or "cache_write" in k)
                   for k, v in data.items())
    if isinstance(data, list):
        return any(writes_cache(v, writing) for v in data)
    return writing and data is not None and data != 0


def measure(api, data, obs, rate, limit, asynchronous):
    if api is gemini:
        data = api.adapt(data)
    require(data.get("model") == MODELS[api.NAME], 25)
    require(isinstance(data.get("usage"), dict), 25)
    tier, tokens, cut, text = api.decode(data, asynchronous)
    require(tier and not writes_cache(data["usage"]), 25)
    n_in, cached, n_out, reasoning = tokens
    require(all(v is None or integer(v) for v in tokens), 25)
    require((n_in or 0) <= 2000 and (n_out or 0) <= limit, 25)
    # Cache compris dans l'entrée (sauf chez Claude, qui le compte à part), raisonnement compris dans la sortie.
    require(api is claude or (cached or 0) <= (n_in or 0), 25)
    require((reasoning or 0) <= (n_out or 0), 25)
    fmt, correct = grade(text, obs["probe_id"], cut)
    estimate = None
    if n_in is not None and n_out is not None:
        estimate = cents(rate, n_in, n_out) / 100
    obs.update(model_served=data["model"], tokens_in=n_in, tokens_cached=cached,
               tokens_out=n_out, tokens_reasoning=reasoning, format=fmt, correct=correct,
               state="INCOMPLET" if cut else "ECHEC" if fmt == "FAIL" else "TERMINE",
               estimated_eur=estimate)
    return obs


def run(store, wid, agent, claim, *, transport=None, address=None, ticket=None,
        timeout=100, interval=10, today=None, clock=time.time, terminal_seen=False):
    """Une soumission OU une lecture. Les preuves externes restent à établir."""
    start = time.monotonic()
    deadline = start + timeout
    obs = None
    rid = None
    outstanding = ticket is not None
    # Le fils signale la fin avant toute validation ou lecture du résultat.
    # Cet octet reste visible du parent même si le fils est ensuite tué.
    terminal = RawValue("b", outstanding and terminal_seen is True)
    api = APIS.get(agent)
    options = dict(transport=transport, address=address)

    def call(method, path, body=None):
        # Réduire l'environnement du fils avant d'entrer dans l'adaptateur.
        for key in list(os.environ):
            if key != api.KEY:
                del os.environ[key]
        return adapters.request(api, method, path, body, **options)

    def cancel():
        response, _ = call("POST", api.PATH + "/" + rid + (":cancel" if api is gemini else "/cancel"))
        if api.terminal(response, rid):
            terminal.value = True
        return api.cancelled(response, rid)

    def send():
        if api is gemini:
            path = api.submit(asynchronous)
        else:
            path = "/v1/messages" if api is claude and not asynchronous else api.PATH
        data, limited = call("POST", path, payload)
        if asynchronous:
            remote = adapters.identifier(data["name" if api is gemini else "id"], api)
            if api.terminal(data, remote):
                terminal.value = True
            return remote, limited, api is not chatgpt or data.get("service_tier") == "default"
        return measure(api, data, obs, rate, limit, False), limited, True

    def read():
        def get(path):
            if path.endswith("/results"):
                obs["poll_count"] += 1
            data = call("GET", path)[0]
            if path == api.PATH + "/" + rid and api.terminal(data, rid):
                terminal.value = True
            return data
        data = api.read(get, rid, obs["poll_count"])
        return None if data is None else measure(api, data, obs, rate, limit, True)

    try:
        # Verrou de l'étape à blanc. Aucun accès aux API publiques.
        require(transport is not None or address in ("http://127.0.0.1", "http://[::1]")
                or (address or "").startswith(("http://127.0.0.1:", "http://[::1]:")), 20)
        require(api is not None, 24)
        if ticket is None:
            store.check()
        else:
            # La requête est déjà partie, même si le journal devient indisponible.
            rid = adapters.identifier(ticket, api)
        book = store.read()
        entry = active(book, wid, agent, clock(), os.environ.get("CIRCLE_NODE_TOTAL"))
        asynchronous = entry["number"] == ASYNC_CALL
        require(rid is None or asynchronous, 24)
        name, effort = PLAN[entry["plan"] - 1]
        obs = observation(entry, name, effort)
        if rid is not None:
            store.check()
        rate = prices(agent, today)["batch" if asynchronous and api is not chatgpt else "standard"]
        prompt = probe(name)
        # Borne prudente en octets UTF-8 du corps complet, schéma compris.
        limit = token_limit(rate, len(prompt.encode()))
        schema = copy.deepcopy(PROBE.schema)
        if entry["light"]:
            del schema["$schema"]
            del schema["properties"]["note"]["maxLength"]
        payload = api.payload(MODELS[agent], prompt, schema, effort, limit, asynchronous)
        token_limit(rate, len(adapters.encode(payload)))
        if rid is None:
            claim.take(wid)
            store.check()
            now = clock()
            active(book, wid, agent, now, os.environ.get("CIRCLE_NODE_TOTAL"))
            window = ASYNC_WINDOW if asynchronous else CALL_WINDOW
            require(entry["created"] + TTL - now >= window, 24)
            require(time.monotonic() < deadline and interval > 0, 22)
            outstanding = asynchronous
            result, limited, standard = supervised(send, store.check, deadline, interval)
            quota = "RATE_LIMIT_SEUL" if limited else "INCONNU"
            if asynchronous:
                rid = result
                require(standard, 25)
                return Outcome(0, ticket=rid, quota=quota, ticket_terminal=bool(terminal.value))
            obs = result
        else:
            quota = "INCONNU"
            for attempt in range(1, 4):
                store.check()
                obs["poll_count"] = attempt
                result = supervised(read, store.check, deadline, interval)
                if result is not None:
                    obs = result
                    break
            else:
                raise Blocked(22)
            require(terminal.value, 1)
        obs["total_s"] = time.monotonic() - start
        return Outcome(int(obs["state"] != "TERMINE"), obs, quota=quota)
    except (Blocked, OSError, ValueError, KeyError, TypeError) as exc:
        code = exc.code if isinstance(exc, Blocked) else 23
        # Un refus de soumission ne laisse pas de traitement en arrière-plan.
        refused = ticket is None and code in (2, 3)
        confirmed = False
        if rid is not None and not terminal.value:
            try:
                confirmed = supervised(cancel, lambda: None, time.monotonic() + 5, 10)
            except (Blocked, OSError, ValueError):
                pass
            if obs is not None:
                obs["state"] = "ANNULATION_CONFIRMEE" if confirmed else "ANNULATION_DEMANDEE"
        elif obs is not None and code == 22 and not terminal.value:
            obs["state"] = "DELAI"
        if obs is not None:
            obs["total_s"] = time.monotonic() - start
        uncertain = outstanding and not (refused or terminal.value or confirmed)
        return Outcome(code, obs, halt=code in (2, 25) or uncertain)
