"""API Gemini, étape à blanc seulement : aucun groupe CircleCI ne l'appelle."""
from ..budget_guard import MODELS, integer, require

NAME = "gemini"
KEY = "GEMINI_API_KEY"
ORIGIN = "https://generativelanguage.googleapis.com"
PATH = "/v1beta"


def auth(key):
    return {"x-goog-api-key": key}


def submit(asynchronous):
    return f"/v1beta/models/{MODELS[NAME]}:" + ("batchGenerateContent" if asynchronous else "generateContent")


def payload(model, prompt, schema, effort, limit, asynchronous):
    request = dict(contents=[dict(role="user", parts=[dict(text=prompt)])],
                   serviceTier="standard", store=False,
                   generationConfig=dict(maxOutputTokens=limit,
                                         thinkingConfig={"thinkingLevel": effort.upper()},
                                         responseFormat={"text": {"mimeType": "APPLICATION_JSON",
                                                                  "schema": schema}}))
    if not asynchronous:
        return request
    # Le niveau de service du lot est fixé par l'API Batch elle-même.
    del request["serviceTier"]
    request["model"] = "models/" + model
    return {"batch": {"displayName": "probe", "inputConfig": {
        "requests": {"requests": [{"request": request, "metadata": {"key": "probe"}}]}}}}


def terminal(data, rid):
    return data.get("name") == rid and data.get("done") is True


def read(get, rid, attempt):
    data = get(PATH + "/" + rid)
    if data["name"] != rid:
        raise ValueError
    if not terminal(data, rid):
        return None
    # Le guide et la référence officiels décrivent deux emplacements : rien d'autre n'est admis.
    answer = data["response"]
    items = answer.get("output", answer)["inlinedResponses"]
    if isinstance(items, dict):
        items = items["inlinedResponses"]
    item, = items
    if "error" in item:
        raise ValueError
    return item["response"]


def cancelled(data, rid):
    """L'API rend un objet vide : la demande est reçue, l'annulation n'est jamais confirmée ici."""
    return False


def adapt(data):
    return dict(data, model=data.get("modelVersion"), usage=data.get("usageMetadata"))


def decode(data, asynchronous):
    usage = data["usage"]
    tier_ok = str(usage.get("serviceTier")).lower() == ("batch" if asynchronous else "standard")
    entry, thoughts = usage.get("promptTokenCount"), usage.get("thoughtsTokenCount", 0)
    answer, total = usage.get("candidatesTokenCount", 0), usage.get("totalTokenCount")
    cached, tool = usage.get("cachedContentTokenCount"), usage.get("toolUsePromptTokenCount")
    # Le raisonnement est facturé en sortie. Un total inexpliqué cache un coût : arrêt.
    require(all(integer(n) for n in (entry, thoughts, answer, total)), 25)
    require(cached is None or integer(cached), 25)
    require(tool is None or (type(tool) is int and tool == 0), 25)
    require(total == entry + thoughts + answer and not usage.get("toolUsePromptTokensDetails"), 25)
    tokens = (entry, cached, thoughts + answer, thoughts)
    candidates = data.get("candidates")
    if candidates is None:
        candidates = []
    require(isinstance(candidates, list) and data.get("groundingMetadata") is None, 25)
    for candidate in candidates:
        require(isinstance(candidate, dict), 25)
        require(candidate.get("groundingMetadata") is None
                and candidate.get("urlContextMetadata") is None, 25)
        require(candidate.get("finishReason") not in ("MALFORMED_FUNCTION_CALL", "UNEXPECTED_TOOL_CALL"), 25)
        content = candidate.get("content")
        require(content is None or isinstance(content, dict), 25)
        parts = (content or {}).get("parts")
        require(parts is None or isinstance(parts, list), 25)
        for part in parts or ():
            require(isinstance(part, dict) and type(part.get("text")) is str
                    and set(part) <= {"text", "thought", "thoughtSignature"}
                    and ("thought" not in part or type(part["thought"]) is bool)
                    and ("thoughtSignature" not in part or type(part["thoughtSignature"]) is str), 25)
    if len(candidates) != 1:
        return tier_ok, tokens, False, ""
    candidate = candidates[0]
    reason = candidate.get("finishReason")
    texts = [p["text"] for p in ((candidate.get("content") or {}).get("parts") or [])
             if not p.get("thought")]
    text = texts[0] if len(texts) == 1 and reason == "STOP" else ""
    return tier_ok, tokens, reason == "MAX_TOKENS", text
