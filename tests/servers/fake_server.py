"""A tiny MCP server in plain Python (no dependencies) for tests that must run anywhere.

It serves tools from a JSON spec exactly as written, even shapes the official
SDKs refuse to send (like an inputSchema with no "type"). Over stdio by
default, or Streamable HTTP (JSON responses) with --http PORT.

Spec keys: name, instructions, list_changed, delay, page_size, token,
stdout_noise (print a non-JSON line first), crash (exit before answering),
no_initialize (refuse initialize), tools.
"""

import argparse
import json
import socketserver
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def handle(spec, msg):
    """Return the JSON-RPC answer for one message, or None for notifications."""
    if "id" not in msg:
        return None
    method = msg.get("method")
    rid = msg["id"]
    if method == "initialize":
        if spec.get("no_initialize"):
            return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "Method not found"}}
        result = {
            "protocolVersion": msg.get("params", {}).get("protocolVersion", "2025-06-18"),
            "capabilities": {"tools": {"listChanged": bool(spec.get("list_changed"))}},
            "serverInfo": {"name": spec.get("name", "fake-server"), "version": "1.0.0"},
        }
        if spec.get("instructions"):
            result["instructions"] = spec["instructions"]
        return {"jsonrpc": "2.0", "id": rid, "result": result}
    if method == "tools/list":
        tools = spec.get("tools", [])
        size = spec.get("page_size")
        result = {"tools": tools}
        if size:
            start = int((msg.get("params") or {}).get("cursor") or 0)
            result = {"tools": tools[start:start + size]}
            if start + size < len(tools):
                result["nextCursor"] = str(start + size)
        return {"jsonrpc": "2.0", "id": rid, "result": result}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "Method not found"}}


def run_stdio(spec):
    if spec.get("crash"):
        print("fatal: missing API key", file=sys.stderr)
        sys.exit(3)
    if spec.get("stdout_noise"):
        sys.stdout.write("Server starting on stdio...\n")
        sys.stdout.flush()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        reply = handle(spec, json.loads(line))
        if reply is not None:
            sys.stdout.write(json.dumps(reply) + "\n")
            sys.stdout.flush()


def run_http(spec, port):
    token = spec.get("token")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            if token and self.headers.get("Authorization") != f"Bearer {token}":
                body = b'{"error":"invalid_token"}'
                self.send_response(401)
                self.send_header("WWW-Authenticate", 'Bearer realm="mcp"')
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
            msg = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
            reply = handle(spec, msg)
            if reply is None:
                self.send_response(202)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            body = json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Mcp-Session-Id", "fake-session")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_DELETE(self):
            self.send_response(204)
            self.end_headers()

    class Server(ThreadingHTTPServer):
        def server_bind(self):
            # HTTPServer.server_bind calls socket.getfqdn(), which can stall for
            # a long time on macOS runners. We don't need the name.
            socketserver.TCPServer.server_bind(self)
            self.server_name, self.server_port = "127.0.0.1", self.server_address[1]

    Server(("127.0.0.1", port), Handler).serve_forever()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("spec")
    ap.add_argument("--http", type=int)
    args = ap.parse_args()
    with open(args.spec, encoding="utf-8") as fh:
        spec = json.load(fh)
    if spec.get("delay"):
        time.sleep(float(spec["delay"]))
    if args.http:
        run_http(spec, args.http)
    else:
        run_stdio(spec)


if __name__ == "__main__":
    main()
