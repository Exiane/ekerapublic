NAME = "chatgpt"
KEY = "OPENAI_API_KEY"
ORIGIN = "https://api.openai.com"
PATH = "/v1/responses"


def auth(key):
    return {"Authorization": "Bearer " + key}


def payload(model, prompt, schema, effort, limit, asynchronous):
    return dict(model=model, input=prompt, service_tier="default",
                prompt_cache_options={"mode": "explicit"},
                reasoning={"effort": effort}, max_output_tokens=limit,
                background=asynchronous,
                text={"format": dict(type="json_schema", name="probe", strict=True, schema=schema)})


def terminal(data, rid):
    return data.get("id") == rid and data.get("status") in (
        "completed", "incomplete", "failed", "cancelled")


def read(get, rid, attempt):
    data = get(PATH + "/" + rid)
    if data["id"] != rid:
        raise ValueError
    if data["status"] in ("queued", "in_progress"):
        return None
    if not terminal(data, rid):
        raise ValueError
    return data


def cancelled(data, rid):
    return data.get("id") == rid and data.get("status") == "cancelled"


def decode(data, asynchronous):
    usage = data["usage"]
    tier_ok = data.get("service_tier") == "default"
    tokens = (usage.get("input_tokens"), (usage.get("input_tokens_details") or {}).get("cached_tokens"),
              usage.get("output_tokens"), (usage.get("output_tokens_details") or {}).get("reasoning_tokens"))
    cut = data["status"] == "incomplete"
    texts = [c["text"] for item in data.get("output", []) if item["type"] == "message"
             for c in item["content"] if c["type"] == "output_text"]
    text = texts[0] if len(texts) == 1 and data["status"] == "completed" else ""
    return tier_ok, tokens, cut, text
