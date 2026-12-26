"""Real servers: the official Python and TypeScript SDKs, and published reference servers.

These need extra software, so they are skipped unless it is there:
- Python SDK: the "mcp" package importable by the Python running the tests.
- TypeScript SDK: node, and SDK_DIR pointing at a folder whose node_modules has
  @modelcontextprotocol/sdk.
- Reference servers: npx and uvx on PATH, and network access (set ANYCLIENT_NETWORK=1).
"""

import importlib.util
import os
import shutil
import sys

import pytest

from conftest import SDK, tool
from mcp_anyclient.capture import capture_http, capture_stdio
from mcp_anyclient.engine import evaluate, load_rules

pytestmark = pytest.mark.real
DB = load_rules()
HERE = os.path.dirname(os.path.abspath(__file__))
TS = os.path.join(HERE, "servers", "ts_server.mjs")

needs_py_sdk = pytest.mark.skipif(importlib.util.find_spec("mcp") is None, reason="pip install mcp")
needs_ts_sdk = pytest.mark.skipif(
    not (shutil.which("node") and os.environ.get("SDK_DIR")), reason="needs node and SDK_DIR"
)
needs_network = pytest.mark.skipif(os.environ.get("ANYCLIENT_NETWORK") != "1", reason="set ANYCLIENT_NETWORK=1")

# A server that trips a rule for most apps, in shapes the official SDKs will send.
TRIPWIRE = {
    "name": "tripwire",
    "instructions": "Use these tools to manage items. " * 20,
    "list_changed": True,
    "page_size": 2,
    "tools": [
        tool("list_items", inputSchema={"type": "object", "properties": {"$filter": {"type": "string"}}}),
        tool("items.get"),
        tool("items_get"),
        tool("search", annotations={}, inputSchema={"type": "object", "properties": {"a": {}}, "anyOf": [{"required": ["a"]}]}),
        tool("create_pull_request_review_comment_reply_in_thread"),
        tool("pair", inputSchema={"type": "object", "properties": {"p": {"type": "array", "prefixItems": [{"type": "string"}]},
                                                                  "n": {"type": "integer", "format": "int64"}}}),
        tool("describe", description="d" * 7000),
    ],
}
TRIPWIRE_EXPECT = {
    "CC-PROPKEY", "CD-PROPKEY", "API-PROPKEY", "API-NAME", "API-TOP-COMPOSITION", "OPENAI-NAME-64",
    "CC-NAME-COLLIDE", "CC-INT64", "CODEX-INT64", "CODEX-ROOT-COMPOSITION", "CODEX-PREFIXITEMS",
    "CODEX-STALE-LIST", "CHATGPT-FROZEN-LIST", "CHATGPT-INSTRUCTIONS-512", "CHATGPT-READONLY",
    "CHATGPT-SUBMIT-HINTS", "CURSOR-NAME-60", "CURSOR-DOT-WARNING", "CURSOR-DESC-6500",
    "GEMINI-NAME-TRUNC",
}


def big_spec(n=30, kb=105):
    """A tool list just over ChatGPT's 3 MB, made of large output schemas (like the real report)."""
    tools = []
    for i in range(n):
        props = {f"field_{j}": {"type": "string", "description": "x" * 1000} for j in range(kb)}
        tools.append(tool(f"report_{i}", outputSchema={"type": "object", "properties": props}))
    return {"name": "big", "tools": tools}


def ids(cap):
    return {r.rule["id"] for r in evaluate(cap, DB).hits}


def named(cap, name):
    cap.server_name, cap.server_name_from = name, "flag"
    return cap


@needs_py_sdk
def test_python_sdk_stdio_tripwire(spec_file):
    cap = named(capture_stdio([sys.executable, SDK, spec_file(TRIPWIRE)]), "github_enterprise")
    assert cap.pages == 4 and len(cap.tools) == 7
    assert cap.initialize["serverInfo"]["name"] == "tripwire"
    assert TRIPWIRE_EXPECT <= ids(cap)


@needs_py_sdk
@pytest.mark.parametrize("json_response", [False, True], ids=["sse", "json"])
def test_python_sdk_http_tripwire(http_server, json_response):
    url = http_server(dict(TRIPWIRE, json_response=json_response), script=SDK)
    cap = named(capture_http(url), "github_enterprise")
    assert len(cap.tools) == 7
    assert TRIPWIRE_EXPECT <= ids(cap)


@needs_py_sdk
def test_python_sdk_http_oauth(http_server):
    url = http_server(dict(TRIPWIRE, token="t0ken"), script=SDK)
    locked = capture_http(url)
    assert not locked.listed and "resource_metadata" in locked.auth_challenge["www_authenticate"]
    opened = capture_http(url, {"Authorization": "Bearer t0ken"})
    assert len(opened.tools) == 7
    assert "CHATGPT-OAUTH-401" in ids(opened)


@needs_py_sdk
def test_python_sdk_over_3mb_breaks_chatgpt(spec_file, http_server):
    spec = big_spec()
    cap = capture_stdio([sys.executable, SDK, spec_file(spec)])
    assert cap.list_bytes > 3_000_000
    rep = evaluate(cap, DB, ["chatgpt"])
    assert rep.verdict("chatgpt") == "breaks"
    url = http_server(spec, script=SDK)
    assert "CHATGPT-3MB" in ids(capture_http(url))


@needs_py_sdk
def test_python_sdk_many_tools_break_vscode(spec_file):
    spec = {"tools": [tool(f"t{i}") for i in range(130)]}
    cap = capture_stdio([sys.executable, SDK, spec_file(spec)])
    assert len(cap.tools) == 130
    assert evaluate(cap, DB, ["vscode"]).verdict("vscode") == "breaks"


@needs_py_sdk
def test_python_sdk_slow_start_breaks_codex(spec_file):
    cap = capture_stdio([sys.executable, SDK, spec_file(dict(TRIPWIRE, delay=10.5))])
    assert cap.ready_seconds > 10
    assert "CODEX-STARTUP-10S" in ids(cap)


@needs_ts_sdk
def test_typescript_sdk_stdio_tripwire(spec_file):
    spec = dict(TRIPWIRE)
    # The TypeScript SDK (unlike the Python one) will serve a schema with no root type.
    spec["tools"] = TRIPWIRE["tools"] + [tool("loose", inputSchema={"properties": {"q": {"type": "string"}}})]
    cap = named(capture_stdio(["node", TS, spec_file(spec)]), "github_enterprise")
    assert len(cap.tools) == 8
    assert TRIPWIRE_EXPECT | {"CC-NO-ROOT-TYPE"} <= ids(cap)


# Published reference servers should not be reported as broken anywhere.
REFERENCE = [
    ("everything", ["npx", "-y", "@modelcontextprotocol/server-everything"]),
    ("filesystem", ["npx", "-y", "@modelcontextprotocol/server-filesystem", HERE]),
    ("memory", ["npx", "-y", "@modelcontextprotocol/server-memory"]),
    ("time", ["uvx", "mcp-server-time"]),
    ("fetch", ["uvx", "mcp-server-fetch"]),
    ("git", ["uvx", "mcp-server-git"]),
]


@needs_network
@pytest.mark.parametrize("name,argv", REFERENCE, ids=[r[0] for r in REFERENCE])
def test_reference_servers_have_no_breaking_findings(name, argv):
    if not shutil.which(argv[0]):
        pytest.skip(f"{argv[0]} not installed")
    cap = named(capture_stdio(argv, timeout=180), name)
    assert cap.tools, "server listed no tools"
    rep = evaluate(cap, DB)
    breaking = [(r.rule["id"], [h.tool for h in r.hits]) for r in rep.hits if r.rule["severity"] in ("breaks", "risk")]
    # Start-up time includes the first download, so it isn't a fair test here.
    breaking = [b for b in breaking if "STARTUP" not in b[0]]
    assert breaking == []
