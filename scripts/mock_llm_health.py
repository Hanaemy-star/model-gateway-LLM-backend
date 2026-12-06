"""Local-only health endpoint for CI; it does not generate model responses."""

import argparse
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class HealthOnlyHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path != "/v1/models":
            self.send_error(404)
            return

        body = json.dumps({"object": "list", "data": [{"id": "qwen2.5:0.5b"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self) -> None:
        self.send_error(503, "No real model is running in this CI helper")

    def log_message(self, format: str, *args: object) -> None:
        logging.getLogger("gateway.ci.health").debug(format, *args)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--ports", nargs="+", type=int, default=[11434, 11435])
    args = parser.parse_args()

    servers = [ThreadingHTTPServer(("127.0.0.1", port), HealthOnlyHandler) for port in args.ports]
    for server in servers[1:]:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
    try:
        servers[0].serve_forever()
    finally:
        for server in servers:
            server.server_close()


if __name__ == "__main__":
    main()
