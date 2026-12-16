"""Transport en mémoire. Seuls les événements et les PID traversent les processus."""
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

from .adapters import encode


class FakeProvider:
    def __init__(self, directory, mode="normal", high=False):
        self.events = Path(directory) / "events"
        self.mode = mode
        self.high = high

    def count(self, name="submit"):
        return self.events.read_text().splitlines().count(name) if self.events.exists() else 0

    def record(self, name):
        with self.events.open("a") as out:
            print(name, file=out)

    def request(self, method, path, headers, body):
        claude = path.startswith("/v1/messages")
        gemini = path.startswith("/v1beta/")
        batch = "/batches" in path or ":batch" in path
        rid = "batches/test" if gemini else "msgbatch_test" if claude else "resp_test"
        auth = headers["x-goog-api-key" if gemini else "x-api-key" if claude else "Authorization"]
        if "FAUSSE-CLE" not in auth:
            raise ValueError
        if path.endswith(("/cancel", ":cancel")):
            self.record("cancel")
            if gemini:
                return 200, b"{}", False
            ok = self.mode != "unconfirmed"
            return 200, encode(dict(id=rid, status="cancelled" if ok else "in_progress",
                                    processing_status="ended" if ok else "canceling",
                                    request_counts={"canceled": int(ok)})), False
        if method == "POST":
            self.record("submit")
            args = json.loads(body)
            if self.mode == "kill":
                self.record("killed")
                os.kill(os.getpid(), signal.SIGKILL)
            if self.mode == "lost":
                raise ConnectionResetError(auth)
            if self.mode == "schema":
                return 400, b"schema", False
            if self.mode == "light" and b"maxLength" in body:
                return 400, b"schema", False
            if self.mode == "redirect":
                return 302, b"", False
            if self.mode in ("denied", "forbidden"):
                return (401 if self.mode == "denied" else 403), auth.encode(), False
            if gemini and batch:
                receipt = dict(name=rid, metadata={"state": "BATCH_STATE_PENDING"})
                if self.mode == "no_id":
                    del receipt["name"]
                if self.mode == "bad_id":
                    receipt["name"] = "../invalid"
                return 200, encode(receipt), False
            if batch or args.get("background"):
                receipt = dict(id=rid, status="queued", service_tier="default",
                               processing_status="in_progress")
                if self.mode == "immediate":
                    receipt.update(status="completed", processing_status="ended")
                if self.mode == "no_id":
                    del receipt["id"]
                if self.mode == "bad_id":
                    receipt["id"] = "../invalid"
                return 200, encode(receipt), False
        else:
            self.record("read")
            if self.mode in ("slow", "unconfirmed"):
                child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], env={})
                self.record(f"pids {os.getpid()} {child.pid}")
                time.sleep(60)
            if gemini and self.mode == "pending":
                return 200, encode(dict(name=rid, metadata={"state": "BATCH_STATE_RUNNING"})), False
            if self.mode == "pending":
                return 200, encode(dict(id=rid, status="queued", processing_status="in_progress")), False
            if batch and not gemini and not path.endswith("/results"):
                return 200, encode(dict(id=rid, processing_status="ended")), False
            if self.mode == "kill_result" and batch:
                self.record("killed")
                os.kill(os.getpid(), signal.SIGKILL)
            if self.mode == "unreadable":
                if batch:
                    raise ConnectionResetError
                return 200, encode(dict(id=rid, status="completed")), False
        value = dict(probe_id="P0-HIGH" if self.high else "P0-LOW", status="ok",
                     answer=False if self.high else 50,
                     note="Trois relais respectent la limite." if self.high else "somme")
        if self.mode == "light":
            value["note"] = "x" * 151
        if self.mode == "wrong":
            value["answer"] = 0
        text = "{" if self.mode == "invalid" else json.dumps(value)
        if self.mode == "fenced":
            text = "```json\n" + text + "\n```"
        cut = self.mode == "cut"
        if gemini:
            return 200, encode(self.gemini(text, cut, batch)), True
        usage = dict(input_tokens=200, output_tokens=40, cache_creation_input_tokens=int(self.mode == "cache"))
        if claude:
            usage.update(service_tier="batch" if batch else "standard", cache_read_input_tokens=0)
            response = dict(model="claude-sonnet-5-5", usage=usage, content=[dict(type="text", text=text)],
                            stop_reason="max_tokens" if cut else "end_turn")
        else:
            usage.update(input_tokens_details={"cached_tokens": 0}, output_tokens_details={"reasoning_tokens": 3})
            response = dict(model="gpt-6.2-sol", usage=usage, service_tier="default", id=rid,
                            status="incomplete" if cut else "completed",
                            output=[dict(type="message", content=[dict(type="output_text", text=text)])])
        if self.mode == "model":
            response["model"] = "other"
        tier = usage if claude else response
        if self.mode == "tier":
            tier["service_tier"] = "other"
        if self.mode == "missing":
            del tier["service_tier"]
        if batch:
            response = dict(custom_id="probe", result=dict(type="succeeded", message=response))
        return 200, encode(response), True

    def gemini(self, text, cut, batch):
        usage = dict(promptTokenCount=200, candidatesTokenCount=37, thoughtsTokenCount=3,
                     totalTokenCount=240, serviceTier="batch" if batch else "standard")
        if self.mode == "tier":
            usage["serviceTier"] = "flex"
        if self.mode == "missing":
            del usage["serviceTier"]
        if self.mode == "hidden":
            usage["totalTokenCount"] = 900
        if self.mode == "tool":
            usage["toolUsePromptTokenCount"] = 5
        response = dict(modelVersion="gemini-4-carbon" if self.mode == "model" else "gemini-4-neon",
                        usageMetadata=usage, candidates=[dict(
                            finishReason="MAX_TOKENS" if cut else "STOP",
                            content={"role": "model", "parts": [dict(text="résumé", thought=True),
                                                                dict(text=text)]})])
        if not batch:
            return response
        items = {"inlinedResponses": [dict(metadata={"key": "probe"}, response=response)]}
        if self.mode == "guide":
            return dict(name="batches/test", done=True, response=items)
        return dict(name="batches/test", done=True, response={"output": {"inlinedResponses": items}})
