import json
import os
import socket
import subprocess
import sys
import time
import urllib.request

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
FAKE = os.path.join(HERE, "servers", "fake_server.py")
SDK = os.path.join(HERE, "servers", "sdk_server.py")


def tool(name="get_item", **extra):
    """A tool that every app is happy with, unless the test changes it."""
    t = {
        "name": name,
        "description": "Get one item by its id.",
        "inputSchema": {"type": "object", "properties": {"id": {"type": "string"}}, "required": ["id"]},
        "annotations": {"readOnlyHint": True, "openWorldHint": False, "destructiveHint": False},
    }
    t.update(extra)
    return t


@pytest.fixture
def spec_file(tmp_path):
    def write(spec):
        path = tmp_path / f"spec{len(list(tmp_path.iterdir()))}.json"
        path.write_text(json.dumps(spec), encoding="utf-8")
        return str(path)

    return write


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_http(port, timeout=20):
    deadline = time.time() + timeout
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    while time.time() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=0.5):
                return
        except OSError:
            time.sleep(0.2)
    raise RuntimeError(f"server on port {port} did not start")


@pytest.fixture
def http_server(spec_file):
    procs = []

    def start(spec, script=FAKE, python=sys.executable):
        port = free_port()
        proc = subprocess.Popen([python, script, spec_file(spec), "--http", str(port)],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        procs.append(proc)
        wait_http(port)
        return f"http://127.0.0.1:{port}/mcp"

    yield start
    for p in procs:
        p.terminate()
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()
