"""Non exécuté. Vérification des décisions Git et CircleCI recueillies séparément."""
import json
import sys
from pathlib import Path


def check(directory):
    def load(name):
        return json.loads((directory / name).read_bytes())

    events = load("pushes.json")
    required = {("deploy", "main"): "ruleset_denied",
                ("deploy", "phase0-control"): "ruleset_denied",
                ("deploy", "phase0-journal"): "accepted",
                ("owner", "phase0-control"): "accepted"}
    if len(events) != len(required):
        return False
    for event in events:
        if required.pop((event["actor"], event["branch"])) != event["decision"]:
            return False
        if event["decision"] == "ruleset_denied" and event["before"] != event["after"]:
            return False
        if event["decision"] == "accepted" and event["before"] == event["after"]:
            return False
    jobs = load("contexts.json")
    contexts = {"ekera-p0-" + role for role in ("journal", "chatgpt", "claude")}
    return (len(jobs) == 3 and {j["context"] for j in jobs} == contexts
            and all(j["branch"] and j["branch"] != "main" and j["status"] == "unauthorized"
                    and j["started"] is False for j in jobs))


if __name__ == "__main__":
    try:
        sys.exit(0 if check(Path(sys.argv[1])) else 1)
    except Exception:
        sys.exit(23)
