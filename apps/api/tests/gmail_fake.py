"""A local fake of the five Gmail API reads the adapter uses (MVP-4 slice 14b; R-157, R-161), for tests only. It listens
on 127.0.0.1 on a free port, serves one synthetic mailbox and records every request. It asks for no credential; nothing
here talks to Google.

Behaviour as Google documents it, not compared with the real service: every change of the mailbox gets a higher history
id; ``history.list`` answers the records after ``startHistoryId`` with their messages' ids, and HTTP 404 when that id is
too old; ``messages.list`` answers ids only, the newest first, without the bin and spam; ``messages.get`` answers the
labels, and in the format ``raw`` the message in base64url; an empty list is left out.

With ``tls`` it speaks HTTPS with the certificate of that context (slice 14c, part 1; ``tests/test_mail_live.py``)."""
from __future__ import annotations

import base64
import json
import ssl
import threading
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

API = "/gmail/v1/users/me"
SYSTEM = ("INBOX", "SENT", "TRASH", "SPAM", "DRAFT", "CHAT", "UNREAD", "STARRED", "IMPORTANT", "CATEGORY_UPDATES")
Reply = tuple[int, bytes]


def error(status: int, reason: str = "") -> Reply:
    return status, json.dumps({"error": {"code": status, "message": "synthetic error text",
                                         "errors": [{"reason": reason, "domain": "usageLimits"}]}}).encode()


class FakeGmail:
    def __init__(self, address: str, tls: ssl.SSLContext | None = None):
        self.address = address
        self.names: dict[str, str] = {}                  # the owner's labels: id -> name
        self.messages: dict[str, dict] = {}              # id -> {"labels": [...], "raw": bytes}
        self.history: list[dict] = []
        self.hid = 100
        self.oldest = 100                                # the oldest history id that still works
        self.requests: list[tuple[str, str, dict[str, str]]] = []        # method, target, headers
        self.answer: Callable[[str, dict[str, str]], Reply | None] = lambda path, query: None    # takes over a request
        self._lock = threading.RLock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):                # quiet
                pass

            def _any(self):
                fake.requests.append((self.command, self.path, dict(self.headers)))
                url = urlsplit(self.path)
                query = {k: v[0] for k, v in parse_qs(url.query).items()}
                path = url.path.removeprefix(API + "/")
                status, body = error(405) if self.command != "GET" else \
                    fake.answer(path, query) or fake._get(path, query)
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                if status in (301, 302, 307):
                    self.send_header("Location", f"http://127.0.0.1:{fake.port}{API}/profile")
                self.end_headers()
                self.wfile.write(body)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _any

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        if tls is not None:                              # the handshake happens on the request's own thread
            self.server.socket = tls.wrap_socket(self.server.socket, server_side=True, do_handshake_on_connect=False)
            self.server.handle_error = lambda *a: None   # type: ignore[method-assign]  # a caller that hangs up is no news
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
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

    # ----- what happens in the mailbox -----

    def _event(self, kind: str, message_id: str, **more) -> None:
        self.hid += 1
        self.history.append({"id": str(self.hid), "messages": [{"id": message_id, "threadId": message_id}],
                             kind: [{"message": {"id": message_id, "threadId": message_id}, **more}]})

    def label(self, name: str) -> str:
        with self._lock:
            key = next((k for k, n in self.names.items() if n == name), None) or f"Label_{len(self.names) + 1}"
            self.names[key] = name
            return key

    def _ids(self, labels: tuple[str, ...]) -> list[str]:
        return [x if x in SYSTEM else self.label(x) for x in labels]

    def deliver(self, message_id: str, raw: bytes, *labels: str) -> None:
        with self._lock:
            self.messages[message_id] = {"labels": self._ids(labels), "raw": raw}
            self._event("messagesAdded", message_id)

    def add(self, message_id: str, *labels: str) -> None:
        with self._lock:
            ids = self._ids(labels)
            self.messages[message_id]["labels"] += ids
            self._event("labelsAdded", message_id, labelIds=ids)

    def remove(self, message_id: str, *labels: str) -> None:
        with self._lock:
            ids = self._ids(labels)
            m = self.messages[message_id]
            m["labels"] = [x for x in m["labels"] if x not in ids]
            self._event("labelsRemoved", message_id, labelIds=ids)

    def delete(self, message_id: str) -> None:
        with self._lock:
            del self.messages[message_id]
            self._event("messagesDeleted", message_id)

    def forget_history(self) -> None:
        """Every history id handed out so far is too old."""
        with self._lock:
            self.hid += 1
            self.oldest, self.history = self.hid, []

    # ----- the reads -----

    def _get(self, path: str, query: dict[str, str]) -> Reply:
        with self._lock:
            found = self._read(path, query)
        return error(404, "notFound") if found is None else (200, json.dumps(found).encode())

    def _read(self, path: str, query: dict[str, str]) -> dict | None:
        size, start = int(query.get("maxResults", 100)), int(query.get("pageToken", "p0")[1:])
        if path == "profile":
            return {"emailAddress": self.address, "messagesTotal": len(self.messages), "historyId": str(self.hid)}
        if path == "labels":
            return {"labels": [{"id": x, "name": x, "type": "system"} for x in SYSTEM]
                    + [{"id": k, "name": n, "type": "user"} for k, n in self.names.items()]}
        if path == "history":
            since = int(query["startHistoryId"])
            if since < self.oldest:
                return None
            records = [r for r in self.history if int(r["id"]) > since]
            return self._page("history", records, start, size) | {"historyId": str(self.hid)}
        if path == "messages":
            assert query.get("includeSpamTrash") == "false"
            ids = [i for i in reversed(self.messages) if not {"TRASH", "SPAM"} & set(self.messages[i]["labels"])]
            return self._page("messages", [{"id": i, "threadId": i} for i in ids], start, size)
        m = self.messages.get(path.removeprefix("messages/"))
        if m is None:
            return None
        body = {"id": path.removeprefix("messages/"), "labelIds": m["labels"], "historyId": str(self.hid)}
        if not m["labels"]:
            del body["labelIds"]
        if query["format"] == "raw":
            body["raw"] = base64.urlsafe_b64encode(m["raw"]).decode()
        else:
            body["snippet"] = "synthetic snippet that nobody may keep"
        return body

    @staticmethod
    def _page(name: str, found: list, start: int, size: int) -> dict:
        page = found[start:start + size]
        return ({name: page} if page else {}) | (
            {"nextPageToken": f"p{start + size}"} if start + size < len(found) else {})

    # ----- what the tests look at -----

    def paths(self) -> list[str]:
        return [t.removeprefix(API + "/") for _, t, _ in self.requests]

    def fetched(self) -> list[str]:
        """The ids of the messages whose text was asked for, in order."""
        return [p.split("/")[1].split("?")[0] for p in self.paths() if p.endswith("format=raw")]
