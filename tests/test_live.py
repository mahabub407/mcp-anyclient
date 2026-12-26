"""Live checks against the dependency-free test server, over stdio and HTTP."""

import json
import sys

import pytest

from conftest import FAKE, tool
from mcp_anyclient.capture import CaptureError, capture_http, capture_stdio
from mcp_anyclient.engine import evaluate, load_rules

DB = load_rules()


def run(spec_file, spec, **kw):
    return capture_stdio([sys.executable, FAKE, spec_file(spec)], **kw)


def test_reads_every_page_and_measures_the_wire(spec_file):
    tools = [tool(f"t{i}") for i in range(7)]
    cap = run(spec_file, {"name": "paged", "page_size": 3, "tools": tools})
    assert [t["name"] for t in cap.tools] == [f"t{i}" for i in range(7)]
    assert cap.pages == 3
    assert cap.list_bytes_exact
    assert cap.list_bytes > len(json.dumps({"tools": tools})) * 0.9
    assert cap.server_name == "paged" and cap.server_name_from == "serverInfo"
    assert cap.ready_seconds is not None and cap.ready_seconds < 10


def test_reads_capabilities_and_instructions(spec_file):
    cap = run(spec_file, {"list_changed": True, "instructions": "i" * 600, "tools": [tool()]})
    ids = {r.rule["id"] for r in evaluate(cap, DB).hits}
    assert {"CHATGPT-FROZEN-LIST", "CODEX-STALE-LIST", "CHATGPT-INSTRUCTIONS-512"} <= ids


def test_shape_the_sdks_refuse_to_send_still_gets_checked(spec_file):
    # Official SDKs won't serve an inputSchema with no "type"; hand-written servers do.
    cap = run(spec_file, {"tools": [tool(inputSchema={"anyOf": [{"type": "object"}]})]})
    ids = {r.rule["id"] for r in evaluate(cap, DB).hits}
    assert {"CC-NO-ROOT-TYPE", "API-TOP-COMPOSITION"} <= ids


def test_slow_start_breaks_codex_but_not_claude_code(spec_file):
    cap = run(spec_file, {"delay": 10.6, "tools": [tool()]})
    rep = evaluate(cap, DB)
    ids = {r.rule["id"] for r in rep.hits}
    assert "CODEX-STARTUP-10S" in ids
    assert "CC-STARTUP-30S" not in ids
    assert rep.verdict("codex") == "breaks"


def test_stdout_noise_is_reported_plainly(spec_file):
    with pytest.raises(CaptureError, match="isn't JSON-RPC.*log to stderr"):
        run(spec_file, {"stdout_noise": True, "tools": [tool()]})


def test_crash_shows_the_servers_error_output(spec_file):
    with pytest.raises(CaptureError, match="(?s)exit code 3.*missing API key"):
        run(spec_file, {"crash": True})


def test_server_that_refuses_initialize_is_still_listed(spec_file):
    cap = run(spec_file, {"no_initialize": True, "tools": [tool()]})
    assert len(cap.tools) == 1
    assert cap.initialize is None
    assert any("initialize was refused" in n for n in cap.notes)


def test_hung_server_times_out(spec_file):
    with pytest.raises(CaptureError, match="no answer within 2 s"):
        run(spec_file, {"delay": 30, "tools": []}, timeout=2)


def test_missing_command():
    with pytest.raises(CaptureError, match="could not start"):
        capture_stdio(["this-command-does-not-exist-anyclient"])


def test_http_server(http_server):
    url = http_server({"name": "remote", "tools": [tool("items.get")]})
    cap = capture_http(url)
    assert cap.transport == "http" and cap.listed
    assert [t["name"] for t in cap.tools] == ["items.get"]
    assert cap.auth_challenge is None
    ids = {r.rule["id"] for r in evaluate(cap, DB).hits}
    assert "API-NAME" in ids and "CC-STARTUP-30S" not in ids


def test_http_sign_in_without_token(http_server):
    url = http_server({"token": "abc", "tools": [tool()]})
    cap = capture_http(url)
    assert not cap.listed
    assert cap.auth_challenge["status"] == 401
    rep = evaluate(cap, DB)
    assert [r.rule["id"] for r in rep.hits] == ["CHATGPT-OAUTH-401"]


def test_http_sign_in_with_token_lists_tools_and_still_spots_oauth(http_server):
    url = http_server({"token": "abc", "tools": [tool()]})
    cap = capture_http(url, {"Authorization": "Bearer abc"})
    assert cap.listed and len(cap.tools) == 1
    assert cap.auth_challenge and cap.auth_challenge["www_authenticate"] == 'Bearer realm="mcp"'


def test_http_unreachable():
    from conftest import free_port

    with pytest.raises(CaptureError, match="could not reach"):
        capture_http(f"http://127.0.0.1:{free_port()}/mcp", timeout=3)
