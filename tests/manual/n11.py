"""Non exécuté. Contrôle hors ligne des traces de deux workflows CircleCI."""
import json
import sys
from pathlib import Path


def check(directory):
    def load(name):
        return json.loads((directory / name).read_bytes())

    event = load("cancellation.json")
    before = load("before.json")["entries"]
    after = load("after.json")["entries"]
    if not before or len(after) != len(before) + 1:
        return False
    old, new = before[-1], after[-1]
    expected = dict(old, state="CONFIRMEE", cents=15)
    if old["number"] == 7:
        expected["halt"] = True
        if new["agent"] == old["agent"]:
            return False
    return (event["workflow"] == old["workflow"] != new["workflow"]
            and event["status"] == "canceled" and event["solder_started"] is False
            and event["submissions"] == 1 and event["next_workflow"] == new["workflow"]
            and old["state"] == "UTILISEE" and old["cents"] == 15
            and after[:-1] == before[:-1] + [expected]
            and new["created"] >= old["created"] + 600
            and new["state"] == "UTILISEE" and new["cents"] == 15)


if __name__ == "__main__":
    try:
        sys.exit(0 if check(Path(sys.argv[1])) else 1)
    except Exception:
        sys.exit(23)
