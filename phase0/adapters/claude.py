NAME = "claude"
KEY = "ANTHROPIC_API_KEY"
ORIGIN = "https://api.anthropic.com"
PATH = "/v1/messages/batches"


def auth(key):
    return {"x-api-key": key, "anthropic-version": "2023-06-01"}


def payload(model, prompt, schema, effort, limit, asynchronous):
    params = dict(model=model, messages=[dict(role="user", content=prompt)],
                  service_tier="standard_only", max_tokens=limit,
                  output_config=dict(effort=effort, format={"type": "json_schema", "schema": schema}))
    if asynchronous:
        return {"requests": [dict(custom_id="probe", params=params)]}
    return params


def terminal(data, rid):
    return data.get("id") == rid and data.get("processing_status") == "ended"


def read(get, rid, attempt):
    data = get(PATH + "/" + rid)
    if data["id"] != rid:
        raise ValueError
    if not terminal(data, rid):
        return None
    if attempt == 3:
        raise ValueError
    # Une ligne JSONL pour l'unique requête. Ne jamais suivre results_url.
    line = get(PATH + "/" + rid + "/results")
    if line["custom_id"] != "probe" or line["result"]["type"] != "succeeded":
        raise ValueError
    return line["result"]["message"]


def cancelled(data, rid):
    count = data.get("request_counts", {}).get("canceled")
    return terminal(data, rid) and type(count) is int and count == 1


def decode(data, asynchronous):
    usage = data["usage"]
    tier_ok = usage.get("service_tier") == ("batch" if asynchronous else "standard")
    tokens = (usage.get("input_tokens"), usage.get("cache_read_input_tokens"),
              usage.get("output_tokens"), None)
    texts = [c["text"] for c in data.get("content", []) if c["type"] == "text"]
    text = texts[0] if len(texts) == 1 and data["stop_reason"] == "end_turn" else ""
    return tier_ok, tokens, data["stop_reason"] == "max_tokens", text
