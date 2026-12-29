"""Lecture hors ligne de champs de facturation présélectionnés. Aucun accès au compte."""
import json
import re
from datetime import datetime

from .api_transport import GRANT, Statement, available
from .budget_guard import unique

PAGE = "https://platform.claude.com/spending/billing"


def usd(text):
    if type(text) is not str:
        raise ValueError
    text = text.replace("\u00a0", " ").replace("\u202f", " ")
    match = re.fullmatch(r"\$(0|[1-9][0-9]{0,2})\.([0-9]{2,6})", text)
    if not match:
        match = re.fullmatch(r"(0|[1-9][0-9]{0,2}),([0-9]{2,6}) \$(?: USD)?", text)
    if not match:
        raise ValueError("montant USD ambigu")
    return int(match[1]) * 1000000 + int(match[2].ljust(6, "0"))


def instant(text):
    if type(text) is not str or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", text):
        raise ValueError("horodatage UTC requis")
    return int(datetime.fromisoformat(text.replace("Z", "+00:00")).timestamp())


def read_snapshot(raw, organization, now, spent):
    """Format interne uniquement. L'origine des champs reste à authentifier en amont."""
    if type(raw) is not bytes or len(raw) > 4096:
        raise ValueError
    data = json.loads(raw.decode("utf-8"), object_pairs_hook=unique)
    if (type(data) is not dict or set(data) != {
            "page", "organization", "section", "grants", "observed", "purchased",
            "auto_reload", "invoiced", "exclusive"}
            or data["page"] != PAGE or data["section"] not in
            ("Crédits promotionnels", "Promotional credits")
            or type(data["grants"]) is not list or len(data["grants"]) != 1):
        raise ValueError("relevé incomplet ou ambigu")
    grant = data["grants"][0]
    if (type(grant) is not dict or set(grant) != {
            "source", "start", "expires", "issued", "remaining"}
            or grant["source"] != "ultra_monthly" or usd(grant["issued"]) != GRANT):
        raise ValueError("attribution mensuelle non confirmée")
    s = Statement(data["organization"], instant(grant["start"]), instant(grant["expires"]),
                  instant(data["observed"]), usd(grant["remaining"]), usd(data["purchased"]),
                  data["auto_reload"], data["invoiced"], data["exclusive"])
    # La projection sans marge n'ouvre aucun droit à dépenser.
    conservative = available(s, organization, now, spent)
    return dict(included=s.remaining, conservative=conservative,
                projection_only=min(s.remaining, GRANT - spent), enabled=False)
