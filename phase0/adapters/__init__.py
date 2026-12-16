"""Transport direct, sans redirection, proxy ni relance."""
import http.client
import json
import os
import re
from urllib.parse import urlsplit

from ..budget_guard import Blocked, require, unique


class Refused(Blocked):
    pass


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def request(api, method, path, payload=None, *, transport=None, address=None):
    url = urlsplit(address or api.ORIGIN)
    local = url.scheme == "http" and url.hostname in ("127.0.0.1", "::1")
    require(local or address in (None, api.ORIGIN), 23)
    require(local or transport is not None, 20)
    body = None if payload is None else encode(payload)
    headers = {"Content-Type": "application/json"}
    value = os.environ.get(api.KEY)
    if not value or ((local or transport is not None) and not value.startswith("FAUSSE-CLE")):
        raise Refused(1)
    headers.update(api.auth(value))
    if transport is not None:
        status, raw, limited = transport.request(method, path, headers, body)
    else:
        connection = http.client.HTTPConnection if local else http.client.HTTPSConnection
        conn = connection(url.hostname, url.port, timeout=100)
        try:
            conn.request(method, path, body=body, headers=headers)
            response = conn.getresponse()
            status = response.status
            limited = any("ratelimit" in k.lower() for k in response.headers)
            raw = response.read(1_000_001)
        finally:
            conn.close()
    if status in (401, 403):
        raise Refused(1)
    if status in (400, 422) and b"schema" in raw.lower():
        raise Blocked(3)
    require(200 <= status < 300 and len(raw) <= 1_000_000, 1)
    return json.loads(raw, object_pairs_hook=unique), limited


def identifier(value, api):
    prefix = {"chatgpt": "resp_", "claude": "msgbatch_", "gemini": "batches/"}[api.NAME]
    require(type(value) is str and re.fullmatch(prefix + r"[a-zA-Z0-9_-]{1,120}", value), 24)
    return value
