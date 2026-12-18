"""One local writer. Queue intake and human decisions have separate credentials."""

import hmac
import json
import os
import re
from http.server import BaseHTTPRequestHandler, HTTPServer

from .inbox import Conflict, open_inbox
from .routing import Request, Review


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # No mail, request headers or credentials in access logs.

    def reply(self, status, body):
        data = json.dumps(body, allow_nan=False).encode()
        self.send_response(status)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def handle_api(self):
        route = self.path
        if route == "/health" and self.command == "GET":
            return self.reply(200, {"status": "ok"})
        if route.startswith("/v1/") and not hmac.compare_digest(
            self.headers.get("Authorization", ""), "Bearer " + os.environ["BRIDGE_TOKEN"]
        ):
            return self.reply(403, {"error": "forbidden"})
        body = {}
        if self.command == "POST":
            if self.headers.get_content_type() != "application/json":
                return self.reply(415, {"error": "json_required"})
            size = int(self.headers.get("Content-Length", "0"))
            if size <= 0 or size > 512 * 1024:
                return self.reply(413, {"error": "invalid_size"})
            body = json.loads(self.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError
        inbox = self.server.inbox
        if self.command == "POST" and route == "/v1/requests":
            return self.reply(200, inbox.submit(Request.model_validate(body)))
        read = re.fullmatch(r"/v1/requests/([0-9a-f]{64})", route)
        if self.command == "GET" and read:
            inbox.store.expire_old()
            return self.reply(200, inbox.receipt(read[1]))
        if self.command == "GET" and route == "/inbox":
            return self.reply(200, {"items": inbox.report()})
        if self.command == "POST" and route == "/decision":
            if not hmac.compare_digest(
                self.headers.get("X-Lab-Approval", ""), os.environ["LAB_REVIEW_PASSWORD"]
            ):
                return self.reply(403, {"error": "forbidden"})
            result = inbox.decide(body["request_id"], body["proposal_id"], body["decision"])
            return self.reply(200, result)
        return self.reply(404, {"error": "not_found"})

    def do_GET(self):
        try:
            self.handle_api()
        except KeyError:
            self.reply(404, {"error": "not_found"})
        except (Conflict, Review):
            self.reply(409, {"error": "review_required"})
        except (ValueError, TypeError):
            self.reply(400, {"error": "invalid_request"})
        except Exception as exc:
            print("Agent service unavailable", type(exc).__name__, flush=True)
            self.reply(503, {"error": "unavailable"})

    do_POST = do_GET


if __name__ == "__main__":
    if not os.environ.get("BRIDGE_TOKEN") or not os.environ.get("LAB_REVIEW_PASSWORD"):
        raise RuntimeError("Configure the isolated Agent credentials")
    with open_inbox(reconcile=True) as inbox, HTTPServer(("0.0.0.0", 8091), Handler) as server:
        server.inbox = inbox
        server.serve_forever()
