"""Ne conserver ni texte fourni par le modèle, ni identifiant distant."""
import json
import re
from datetime import UTC, datetime

from jsonschema import Draft202012Validator

from .budget_guard import MODELS, PRICING, ROOT, require, unique, validate


def schema(name):
    return json.loads((ROOT / "schemas" / f"phase0_{name}.schema.json").read_bytes())


PROBE = Draft202012Validator(schema("probe"))
REPORT = Draft202012Validator(schema("report"))
SECRET = re.compile(r"fausse.cle|fake.key|bearer|sk[-_]|gh[pousr]_|github_pat_|"
                    r"AIza|api[-_]?key|token=|private.key|@|[a-z0-9_-]{40,}", re.I)


def grade(text, probe, cut):
    if cut:
        return "INCOMPLET", "NON_APPLICABLE"
    fmt = "PASS_STRICT"
    if text.startswith("```json\n") and text.endswith("\n```"):
        text, fmt = text[8:-4], "PASS_APRES_NETTOYAGE"
    try:
        data = json.loads(text, object_pairs_hook=unique)
        if not PROBE.is_valid(data):
            raise ValueError
    except (ValueError, RecursionError):
        return "FAIL", "NON_APPLICABLE"
    ok = data["probe_id"] == probe and data["status"] == "ok"
    if probe == "P0-HIGH":
        ok &= data["answer"] is False and bool(data["note"].strip())
    else:
        ok &= data["answer"] == 50 and data["note"] == "somme"
    return fmt, "JUSTE" if ok else "FAUX"


def observation(e, probe, effort):
    agent = e["agent"]
    variant = "SYNCHRONE" if e["number"] != 7 else ("BACKGROUND" if agent == "chatgpt" else "BATCH")
    return dict(local_id=f"P0-{agent}-{e['number']:02}", agent=agent, surface_tested="API_DIRECTE",
                probe_id=probe, effort=effort, variant=variant, model_requested=MODELS[agent],
                model_served=None, state="ECHEC", reserved_eur=0.15, estimated_eur=None,
                billed_eur=None, tokens_in=None, tokens_cached=None, tokens_out=None,
                tokens_reasoning=None, queue_s=None, boot_s=None, inference_s=None,
                total_s=None, ci_seconds=None, ci_resource_class="docker-small",
                poll_count=0, format="NON_APPLICABLE", correct="NON_APPLICABLE")


def validate_observation(obs, entry):
    validator = REPORT.evolve(schema=REPORT.schema["$defs"]["observation"])
    require(validator.is_valid(obs), 23)
    agent = entry["agent"]
    require(obs["agent"] == agent and obs["local_id"] == f"P0-{agent}-{entry['number']:02}", 23)
    require(obs["model_requested"] == MODELS[agent] and
            obs["model_served"] in (None, MODELS[agent]), 23)
    require(not SECRET.search(json.dumps(obs, allow_nan=False)), 23)


def publish(path, book, results, observations, human_minutes):
    entries = validate(book)
    known = {f"P0-{e['agent']}-{e['number']:02}": e for e in entries}
    for obs in observations:
        require(obs["local_id"] in known, 23)
        validate_observation(obs, known[obs["local_id"]])
    agents = {"antigravity", "codex", *MODELS}
    require({r["agent"] for r in results} == agents, 23)
    require(len({o["local_id"] for o in observations}) == len(observations), 23)
    for r in results:
        r["calls_used"] = sum(e["agent"] == r["agent"] for e in entries)
    billed = [o["billed_eur"] for o in observations]
    total = sum(billed) if len(billed) == len(entries) and None not in billed else None
    data = dict(mission="TEST-CONNEXION-EKERA-PHASE-0", protocol_version="2.3",
                executed_at_utc=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                pricing_sha256=PRICING, ia_cap_eur=3.0, reserved_eur=len(entries)*15/100,
                billed_eur=total, unsettled_eur=sum(e["cents"] for e in entries
                                                  if e["state"] != "SOLDEE")/100,
                ci_cap_credits=2000, ci_credits_used=book["actual_credits"],
                human_minutes=human_minutes, results=results, observations=observations)
    require(REPORT.is_valid(data), 23)
    raw = json.dumps(data, allow_nan=False, sort_keys=True)
    require(not SECRET.search(raw.replace(PRICING, "", 1)), 23)
    with path.open("x", encoding="utf-8") as out:
        out.write(raw + "\n")
