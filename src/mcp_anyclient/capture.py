"""Talk to an MCP server just enough to read what an AI app would read.

We send ``initialize``, ``notifications/initialized`` and ``tools/list`` (every
page), time how long that takes, and measure how many bytes the tool list is
on the wire. We never call a tool.
"""

import json
import os
import queue
import shlex
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from . import __version__
from .checks import Capture

PROTOCOL_VERSION = "2025-06-18"
CLIENT_INFO = {"name": "mcp-anyclient", "version": __version__}
MAX_PAGES = 1000


class CaptureError(Exception):
    """The server could not be reached or did not answer like an MCP server."""


# --- saved tool lists --------------------------------------------------------


def load_tools_file(path: str) -> List[Capture]:
    """Read one tools/list answer or the servers written together by --save."""
    if path == "-":
        raw = sys.stdin.buffer.read()
        source = "stdin"
    else:
        with open(path, "rb") as fh:
            raw = fh.read()
        source = path
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CaptureError(f"{source} is not JSON: {exc}") from None
    # A bare array of tools (including []) is still one server.
    if isinstance(data, list) and any(_saved_server(item) for item in data):
        if not all(_saved_server(item) for item in data):
            raise CaptureError(f"{source} mixes saved servers with other entries")
        return [_file_capture(item, source) for item in data]
    return [_file_capture(data, source)]


def _saved_server(data: Any) -> bool:
    return isinstance(data, dict) and "server" in data and "tools" in data and "name" not in data


def _file_capture(data: Any, source: str) -> Capture:
    tools, initialize = _tools_from_json(data)
    if tools is None:
        raise CaptureError(
            f"{source} has no tool list. Expected a tools/list response, "
            '{"tools": [...]}, or a JSON array of tools.'
        )
    cap = Capture(tools=tools, source=source, transport="file", initialize=initialize)
    info = (initialize or {}).get("serverInfo") or {}
    if _saved_server(data) and isinstance(data["server"], str) and data["server"]:
        cap.server_name, cap.server_name_from = data["server"], "saved"
        if isinstance(data.get("project"), str):
            cap.project = data["project"]
    elif isinstance(info.get("name"), str) and info["name"]:
        cap.server_name, cap.server_name_from = info["name"], "serverInfo"
    cap.notes.append(
        "Read from a saved file, so start-up time, sign-in and server capabilities "
        "were not checked unless the file includes them."
    )
    return cap


def _tools_from_json(data: Any) -> Tuple[Optional[List[Dict[str, Any]]], Optional[Dict[str, Any]]]:
    initialize = None
    if isinstance(data, dict) and isinstance(data.get("initialize"), dict):
        # Our own --save format: {"initialize": {...}, "tools": [...]}
        initialize = data["initialize"]
    if isinstance(data, dict) and "result" in data and isinstance(data["result"], dict):
        data = data["result"]
    if isinstance(data, dict) and isinstance(data.get("tools"), list):
        data = data["tools"]
    elif isinstance(data, dict) and "name" in data:
        data = [data]
    if isinstance(data, list) and all(isinstance(t, dict) for t in data):
        return data, initialize
    return None, initialize


# --- stdio ---------------------------------------------------------------------


def split_command(cmd: str) -> List[str]:
    if os.name != "nt":
        return shlex.split(cmd)
    # Windows: keep backslashes, then drop the quotes around each part.
    parts = shlex.split(cmd, posix=False)
    return [p[1:-1] if len(p) >= 2 and p[0] == p[-1] and p[0] in "\"'" else p for p in parts]


def capture_stdio(
    argv: List[str],
    env: Optional[Dict[str, str]] = None,
    cwd: Optional[str] = None,
    timeout: float = 60.0,
) -> Capture:
    if not argv:
        raise CaptureError("no command to start")
    exe = shutil.which(argv[0]) or argv[0]
    full_env = dict(os.environ)
    if env:
        full_env.update({k: str(v) for k, v in env.items()})
    started = time.monotonic()
    try:
        proc = subprocess.Popen(
            [exe] + list(argv[1:]),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=full_env,
            cwd=cwd or None,
        )
    except OSError as exc:
        raise CaptureError(f"could not start {argv[0]}: {exc}") from None

    lines: "queue.Queue[Optional[bytes]]" = queue.Queue()
    stderr_tail: List[bytes] = []

    def read_out():
        for line in iter(proc.stdout.readline, b""):
            lines.put(line)
        lines.put(None)

    def read_err():
        for line in iter(proc.stderr.readline, b""):
            stderr_tail.append(line)
            del stderr_tail[:-20]

    threading.Thread(target=read_out, daemon=True).start()
    threading.Thread(target=read_err, daemon=True).start()

    def send(msg: Dict[str, Any]) -> None:
        try:
            proc.stdin.write((json.dumps(msg) + "\n").encode("utf-8"))
            proc.stdin.flush()
        except OSError:
            raise CaptureError(_died(proc, stderr_tail)) from None

    def wait_for(req_id: int) -> Tuple[Dict[str, Any], int]:
        deadline = started + timeout
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                raise CaptureError(
                    f"no answer within {timeout:.0f} s. Raise --timeout if the server is just slow."
                )
            try:
                line = lines.get(timeout=left)
            except queue.Empty:
                continue
            if line is None:
                raise CaptureError(_died(proc, stderr_tail))
            text = line.strip()
            if not text:
                continue
            try:
                msg = json.loads(text)
            except json.JSONDecodeError:
                # Something printed to stdout that isn't JSON-RPC. Real apps choke on this too.
                raise CaptureError(
                    "the server wrote something that isn't JSON-RPC to stdout: "
                    f"{text[:120]!r}. MCP apps read stdout as protocol, so log to stderr."
                ) from None
            if not isinstance(msg, dict):
                continue
            if "method" in msg and "id" in msg:
                _answer_server_request(send, msg)
                continue
            if msg.get("id") == req_id:
                return msg, len(text)

    try:
        cap = _session(send, wait_for)
        cap.ready_seconds = time.monotonic() - started
        cap.transport = "stdio"
        cap.source = " ".join(argv)
        return cap
    finally:
        _stop(proc)


def _answer_server_request(send, msg: Dict[str, Any]) -> None:
    if msg.get("method") == "ping":
        send({"jsonrpc": "2.0", "id": msg["id"], "result": {}})
    elif msg.get("method") == "roots/list":
        send({"jsonrpc": "2.0", "id": msg["id"], "result": {"roots": []}})
    else:
        send(
            {
                "jsonrpc": "2.0",
                "id": msg["id"],
                "error": {"code": -32601, "message": "mcp-anyclient does not support this"},
            }
        )


def _died(proc: subprocess.Popen, tail: List[bytes]) -> str:
    try:
        code = proc.wait(timeout=2)
    except subprocess.TimeoutExpired:
        code = None
    err = b"".join(tail).decode("utf-8", "replace").strip()
    msg = "the server closed its output" + (f" (exit code {code})" if code is not None else "")
    if err:
        msg += ". Its last error output:\n" + "\n".join("    " + l for l in err.splitlines()[-10:])
    return msg


def _stop(proc: subprocess.Popen) -> None:
    try:
        proc.stdin.close()
    except OSError:
        pass
    try:
        proc.wait(timeout=3)
        return
    except subprocess.TimeoutExpired:
        pass
    proc.terminate()
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait(timeout=3)


# --- shared session logic ------------------------------------------------------


def _session(send, wait_for) -> Capture:
    """Run initialize + tools/list using a send/wait pair. Returns a Capture."""
    send(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {},
                "clientInfo": CLIENT_INFO,
            },
        }
    )
    reply, _ = wait_for(1)
    initialize = None
    notes = []
    if "result" in reply and isinstance(reply["result"], dict):
        initialize = reply["result"]
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
    else:
        err = reply.get("error") or {}
        notes.append(
            f"initialize was refused ({err.get('message', 'no message')}); "
            "listed tools without it."
        )

    tools: List[Dict[str, Any]] = []
    total_bytes = 0
    cursor = None
    pages = 0
    req_id = 2
    seen_cursors = set()
    while True:
        params = {"cursor": cursor} if cursor else {}
        send({"jsonrpc": "2.0", "id": req_id, "method": "tools/list", "params": params})
        reply, size = wait_for(req_id)
        req_id += 1
        pages += 1
        total_bytes += size
        if "error" in reply:
            err = reply["error"] or {}
            raise CaptureError(f"tools/list failed: {err.get('message', err)}")
        result = reply.get("result") or {}
        page = result.get("tools")
        if not isinstance(page, list):
            raise CaptureError("tools/list answered without a tools array")
        tools.extend(t for t in page if isinstance(t, dict))
        cursor = result.get("nextCursor")
        if not cursor:
            break
        if cursor in seen_cursors or pages >= MAX_PAGES:
            notes.append("tools/list kept returning the same nextCursor; stopped paging.")
            break
        seen_cursors.add(cursor)

    server_info = (initialize or {}).get("serverInfo") or {}
    cap = Capture(
        tools=tools,
        initialize=initialize,
        list_bytes=total_bytes,
        list_bytes_exact=True,
        pages=pages,
        notes=notes,
    )
    if isinstance(server_info.get("name"), str) and server_info["name"]:
        cap.server_name = server_info["name"]
        cap.server_name_from = "serverInfo"
    return cap


# --- Streamable HTTP -----------------------------------------------------------


def _opener(url: str):
    host = urllib.parse.urlsplit(url).hostname or ""
    if host in ("localhost", "127.0.0.1", "::1") or host.endswith(".localhost"):
        return urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener()


class _Http:
    def __init__(self, url: str, headers: Dict[str, str], timeout: float):
        self.url = url
        self.headers = dict(headers)
        self.timeout = timeout
        self.session_id: Optional[str] = None
        self.protocol: Optional[str] = None
        self.opener = _opener(url)
        self.pending: Dict[int, Tuple[Dict[str, Any], int]] = {}

    def post(self, msg: Dict[str, Any], with_auth: bool = True):
        body = json.dumps(msg).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": f"mcp-anyclient/{__version__}",
        }
        for k, v in self.headers.items():
            if with_auth or k.lower() != "authorization":
                headers[k] = v
        if self.session_id:
            headers["Mcp-Session-Id"] = self.session_id
        if self.protocol:
            headers["MCP-Protocol-Version"] = self.protocol
        req = urllib.request.Request(self.url, data=body, headers=headers, method="POST")
        return self.opener.open(req, timeout=self.timeout)

    def send(self, msg: Dict[str, Any]) -> None:
        try:
            resp = self.post(msg)
        except urllib.error.HTTPError as exc:
            if exc.code == 401:
                raise _Unauthorized(exc.headers.get("WWW-Authenticate")) from None
            detail = exc.read(300).decode("utf-8", "replace").strip()
            raise CaptureError(f"HTTP {exc.code} from the server: {detail or exc.reason}") from None
        except (urllib.error.URLError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise CaptureError(f"could not reach {self.url}: {reason}") from None
        with resp:
            sid = resp.headers.get("Mcp-Session-Id")
            if sid:
                self.session_id = sid
            ctype = (resp.headers.get("Content-Type") or "").lower()
            raw = resp.read()
        if "id" not in msg:
            return
        if "text/event-stream" in ctype:
            for data in _sse_events(raw):
                self._keep(data)
        elif raw.strip():
            self._keep(raw)

    def _keep(self, raw: bytes) -> None:
        try:
            msg = json.loads(raw)
        except json.JSONDecodeError:
            raise CaptureError("the server answered with something that isn't JSON") from None
        for m in msg if isinstance(msg, list) else [msg]:
            if isinstance(m, dict) and "id" in m and ("result" in m or "error" in m):
                self.pending[m["id"]] = (m, len(raw))

    def wait_for(self, req_id: int):
        if req_id not in self.pending:
            raise CaptureError(f"the server sent no answer to request {req_id}")
        return self.pending.pop(req_id)

    def close(self) -> None:
        if not self.session_id:
            return
        headers = {"Mcp-Session-Id": self.session_id}
        headers.update(self.headers)
        req = urllib.request.Request(self.url, headers=headers, method="DELETE")
        try:
            self.opener.open(req, timeout=5).close()
        except Exception:
            pass


class _Unauthorized(Exception):
    def __init__(self, www_authenticate: Optional[str]):
        super().__init__("401")
        self.www_authenticate = www_authenticate


def _sse_events(raw: bytes):
    data: List[str] = []
    for line in raw.decode("utf-8", "replace").splitlines():
        if line.startswith("data:"):
            data.append(line[5:].lstrip())
        elif line == "" and data:
            yield "\n".join(data).encode("utf-8")
            data = []
    if data:
        yield "\n".join(data).encode("utf-8")


def _probe_unauthenticated(url: str, timeout: float) -> Optional[Dict[str, Any]]:
    """Send initialize with no credentials and report a 401 if we get one."""
    req = urllib.request.Request(
        url,
        data=json.dumps(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": PROTOCOL_VERSION, "capabilities": {}, "clientInfo": CLIENT_INFO},
            }
        ).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "User-Agent": f"mcp-anyclient/{__version__}",
        },
        method="POST",
    )
    try:
        with _opener(url).open(req, timeout=timeout) as resp:
            resp.read(1)
            return None
    except urllib.error.HTTPError as exc:
        if exc.code == 401:
            return {"status": 401, "www_authenticate": exc.headers.get("WWW-Authenticate")}
        return None
    except (urllib.error.URLError, OSError):
        return None


def capture_http(url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 60.0) -> Capture:
    headers = headers or {}
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise CaptureError(f"{url} is not an http(s) URL")
    client = _Http(url, headers, timeout)
    started = time.monotonic()

    def send(msg):
        client.send(msg)
        if msg.get("method") == "initialize" and "id" in msg:
            reply = client.pending.get(msg["id"], ({}, 0))[0]
            version = (reply.get("result") or {}).get("protocolVersion")
            client.protocol = version if isinstance(version, str) else PROTOCOL_VERSION

    has_auth = any(k.lower() == "authorization" for k in headers)
    try:
        cap = _session(send, client.wait_for)
    except _Unauthorized as exc:
        cap = Capture(tools=[], source=url, transport="http")
        cap.listed = False
        cap.auth_challenge = {"status": 401, "www_authenticate": exc.www_authenticate}
        cap.notes.append(
            "The server asked for sign-in (HTTP 401), so its tools could not be listed. "
            'Pass a token with --header "Authorization: Bearer ..." to check the tools too.'
        )
        return cap
    finally:
        client.close()
    cap.ready_seconds = time.monotonic() - started
    cap.transport = "http"
    cap.source = url
    if has_auth:
        cap.auth_challenge = _probe_unauthenticated(url, timeout)
    return cap
