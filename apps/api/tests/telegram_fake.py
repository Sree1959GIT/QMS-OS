"""A local fake of the few Telegram Bot API methods the ``test`` adapter uses (MVP-3 slice 6; R-104 B, R-121), for tests
only. It listens on 127.0.0.1 on a free port, serves synthetic updates and files, and records every request. It has
no token and checks none; nothing here talks to Telegram.

Behaviour copied from the Bot API's documented shape, not verified against Telegram: ``getUpdates`` returns the
updates whose id is at least ``offset``, and an ``offset`` forgets every update below it (it is "confirmed");
``getFile`` returns a ``file_path`` and the file is fetched from ``/file/<file_path>``; ``sendMessage`` returns the
message sent."""
from __future__ import annotations

import json
import threading
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PREFIX = "/test-bot"
SYNTHETIC_FIRST_NAME = "Synthetic"            # display names in the synthetic updates; never a real person
SYNTHETIC_LAST_NAME = "Sender-Zeta"


@dataclass
class Request:
    method: str
    path: str
    headers: dict[str, str]
    params: dict | None


@dataclass
class FakeBotApi:
    updates: list[dict] = field(default_factory=list)
    files: dict[str, tuple[str, bytes]] = field(default_factory=dict)       # file_id -> (file_path, bytes)
    requests: list[Request] = field(default_factory=list)
    delivered: list[dict] = field(default_factory=list)       # sendMessage calls answered ok, in order
    fail_sends: int = 0                       # the next N sendMessage calls answer ok: false
    file_path_override: str | None = None     # getFile answers this file_path instead (refusal tests)

    def __post_init__(self):
        self._lock = threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):    # quiet
                pass

            def _reply(self, status: int, body: bytes, ctype: str = "application/json"):
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_GET(self):
                fake._record("GET", self.path, dict(self.headers), None)
                prefix = f"{PREFIX}/file/"
                for path, data in fake.files.values():
                    if self.path == prefix + path:
                        return self._reply(200, data, "application/octet-stream")
                return self._reply(404, b"{}")

            def do_POST(self):
                n = int(self.headers.get("Content-Length") or 0)
                params = json.loads(self.rfile.read(n) or b"{}")
                fake._record("POST", self.path, dict(self.headers), params)
                if not self.path.startswith(PREFIX + "/"):
                    return self._reply(404, b"{}")
                result = fake._method(self.path[len(PREFIX) + 1:], params)
                return self._reply(200, json.dumps(result).encode("utf-8"))

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def port(self) -> int:
        return self.server.server_address[1]

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()

    def _record(self, method: str, path: str, headers: dict, params: dict | None) -> None:
        with self._lock:
            self.requests.append(Request(method, path, headers, params))

    def _method(self, name: str, params: dict) -> dict:
        with self._lock:
            if name == "getUpdates":
                offset = params.get("offset")
                if offset is not None:
                    self.updates = [u for u in self.updates if u["update_id"] >= offset]
                return {"ok": True, "result": self.updates[: params.get("limit", 100)]}
            if name == "getFile":
                fid = params.get("file_id")
                if fid not in self.files:
                    return {"ok": False, "error_code": 400, "description": "file not found"}
                path, data = self.files[fid]
                shown = path if self.file_path_override is None else self.file_path_override
                return {"ok": True, "result": {"file_id": fid, "file_unique_id": f"u-{fid}",
                                               "file_size": len(data), "file_path": shown}}
            if name == "sendMessage":
                if self.fail_sends > 0:
                    self.fail_sends -= 1
                    return {"ok": False, "error_code": 500, "description": "send failed (fake)"}
                self.delivered.append(dict(params))
                return {"ok": True, "result": {"message_id": len(self.delivered),
                                               "chat": {"id": params.get("chat_id"), "type": "private"},
                                               "text": params.get("text")}}
            return {"ok": False, "error_code": 404, "description": "method not in the fake"}

    # ---------- what the tests look at ----------

    def sent(self) -> list[dict]:
        """The sendMessage calls that succeeded, in order."""
        with self._lock:
            return list(self.delivered)

    def calls(self, name: str) -> list[Request]:
        return [r for r in self.requests if r.path == f"{PREFIX}/{name}"]

    def downloads(self) -> list[Request]:
        return [r for r in self.requests if r.method == "GET"]


def sender(user_id, **over) -> dict:
    b = {"id": user_id, "is_bot": False, "first_name": SYNTHETIC_FIRST_NAME, "last_name": SYNTHETIC_LAST_NAME,
         "username": "synthetic_sender_zeta", "language_code": "en"}
    b.update(over)
    return {k: v for k, v in b.items() if v is not None}


def message(update_id: int, user_id, *, chat: dict | None = None, frm: dict | None = None, date: int = 1796083200,
            **content) -> dict:
    """A direct message (a private chat with the sender) carrying ``content`` (``text=...`` or ``voice=...``)."""
    return {"update_id": update_id,
            "message": {"message_id": 1000 + update_id, "date": date,
                        "from": frm if frm is not None else sender(user_id),
                        "chat": chat if chat is not None else {"id": user_id, "type": "private",
                                                               "first_name": SYNTHETIC_FIRST_NAME},
                        **content}}


def voice(file_id: str, duration_s: int, size: int | None = None, mime: str | None = "audio/ogg") -> dict:
    v = {"file_id": file_id, "file_unique_id": f"u-{file_id}", "duration": duration_s, "mime_type": mime,
         "file_size": size}
    return {k: x for k, x in v.items() if x is not None}
