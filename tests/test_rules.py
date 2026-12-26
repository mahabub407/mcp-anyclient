"""Every rule fires on a server that breaks it, and stays quiet on one that doesn't."""

import copy
import re

import pytest

from conftest import tool
from mcp_anyclient.checks import Capture, gemini_valid_name
from mcp_anyclient.engine import evaluate, load_rules

DB = load_rules()
RULE_IDS = [r["id"] for r in DB["rules"]]
INIT = {"capabilities": {"tools": {}}, "serverInfo": {"name": "x", "version": "1"}}


def live(tools, **kw):
    """A capture as if read from a running stdio server that started fast."""
    base = dict(tools=tools, transport="stdio", server_name="srv", server_name_from="flag",
                initialize=copy.deepcopy(INIT), ready_seconds=0.5, list_bytes=None)
    base.update(kw)
    return Capture(**base)


def schema(**props):
    return {"type": "object", "properties": props}


BIG_ENUM_UNION = {
    "type": "object",
    "properties": {
        "mode": {"anyOf": [{"type": "string", "enum": ["a", "b"]}, {"type": "null"}]},
        "pad": {"type": "string", "description": "x" * 6000},
    },
}

TRIGGERS = {
    "CC-NAME-128": lambda: live([tool("t" * 120)], server_name="github"),
    "CC-PROPKEY": lambda: live([tool(inputSchema=schema(**{"$filter": {"type": "string"}}))]),
    "CC-NO-ROOT-TYPE": lambda: live([tool(inputSchema={"properties": {}})]),
    "CC-NAME-COLLIDE": lambda: live([tool("fetch.page"), tool("fetch_page")]),
    "CC-OUTPUTSCHEMA": lambda: live([tool(outputSchema={"type": "object"})]),
    "CC-INT64": lambda: live([tool(inputSchema=schema(id={"type": "integer", "format": "int64"}))]),
    "CC-STARTUP-30S": lambda: live([tool()], ready_seconds=31),
    "CD-PROPKEY": lambda: live([tool(inputSchema=schema(**{"ids[]": {"type": "array", "items": {}}}))]),
    "CD-OUTPUTSCHEMA": lambda: live([tool(outputSchema={"type": "object", "$defs": {"A": {}}, "properties": {"a": {"$ref": "#/$defs/A"}}})]),
    "API-NAME": lambda: live([tool("items.get")]),
    "API-PROPKEY": lambda: live([tool(inputSchema=schema(**{"StartTime<": {"type": "string"}}))]),
    "API-TOP-COMPOSITION": lambda: live([tool(inputSchema={"type": "object", "oneOf": [{"required": ["a"]}, {"required": ["b"]}]})]),
    "CURSOR-NAME-60": lambda: live([tool("create_pull_request_review_comment_reply")], server_name="google_workspace_admin"),
    "CURSOR-DOT-WARNING": lambda: live([tool("items.get")]),
    "CURSOR-DESC-6500": lambda: live([tool(description="d" * 6501)]),
    "VSCODE-128": lambda: live([tool(f"t{i}") for i in range(129)]),
    "VSCODE-HEADROOM": lambda: live([tool(f"t{i}") for i in range(101)]),
    "GEMINI-NAME-TRUNC": lambda: live([tool("a" * 60)]),
    "GEMINI-NAME-COLLIDE": lambda: live([tool("my tool"), tool("my_tool")]),
    "GEMINI-SERVER-NAME": lambda: live([tool()], server_name="my server"),
    "CODEX-STARTUP-10S": lambda: live([tool()], ready_seconds=10.5),
    "CODEX-TOOLS-2048": lambda: live([tool(f"t{i}") for i in range(2049)]),
    "CODEX-SCHEMA-14KB": lambda: live([tool(inputSchema=schema(q={"type": "string", "description": "x" * 15000}))]),
    "CODEX-ROOT-COMPOSITION": lambda: live([tool(inputSchema={"type": "object", "properties": {"a": {}}, "anyOf": [{"required": ["a"]}]})]),
    "CODEX-ENUM-IN-UNION": lambda: live([tool(inputSchema=BIG_ENUM_UNION)]),
    "CODEX-PREFIXITEMS": lambda: live([tool(inputSchema=schema(p={"type": "array", "prefixItems": [{"type": "string"}]}))]),
    "CODEX-INT64": lambda: live([tool(inputSchema=schema(n={"type": "integer", "maximum": 2 ** 63 - 1}))]),
    "CODEX-STALE-LIST": lambda: live([tool()], initialize={"capabilities": {"tools": {"listChanged": True}}}),
    "CHATGPT-3MB": lambda: live([tool()], list_bytes=3_100_000),
    "CHATGPT-SCHEMA-TEXT": lambda: live([tool()], list_bytes=2_430_000),
    "CHATGPT-READONLY": lambda: live([tool(annotations={"openWorldHint": False, "destructiveHint": False})]),
    "CHATGPT-SUBMIT-HINTS": lambda: live([tool(annotations={"readOnlyHint": True})]),
    "CHATGPT-OAUTH-401": lambda: live([tool()], transport="http", ready_seconds=None,
                                      auth_challenge={"status": 401, "www_authenticate": "Bearer"}),
    "CHATGPT-FROZEN-LIST": lambda: live([tool()], initialize={"capabilities": {"tools": {"listChanged": True}}}),
    "CHATGPT-INSTRUCTIONS-512": lambda: live([tool()], initialize={"capabilities": {}, "instructions": "i" * 513}),
    "OPENAI-NAME-64": lambda: live([tool("x" * 65)]),
}


def hit_ids(cap):
    return {r.rule["id"] for r in evaluate(cap, DB).results if r.status == "hit"}


def test_every_rule_has_a_trigger_case():
    assert set(TRIGGERS) == set(RULE_IDS)


@pytest.mark.parametrize("rule_id", RULE_IDS)
def test_rule_fires(rule_id):
    assert rule_id in hit_ids(TRIGGERS[rule_id]())


def test_clean_server_has_no_findings():
    cap = live([tool("get_item"), tool("list_items"), tool("delete_item")])
    rep = evaluate(cap, DB)
    assert rep.hits == []
    assert rep.skipped == []
    assert all(rep.verdict(c) == "ok" for c in DB["clients"])


EDGES = {
    "CC-NAME-128": lambda: live([tool("t" * (128 - len("mcp__github__")))], server_name="github"),
    "CURSOR-NAME-60": lambda: live([tool("t" * 50)], server_name="s" * 10),
    "CURSOR-DESC-6500": lambda: live([tool(description="d" * 6500)]),
    "VSCODE-128": lambda: live([tool(f"t{i}") for i in range(128)]),
    "VSCODE-HEADROOM": lambda: live([tool(f"t{i}") for i in range(100)]),
    "GEMINI-NAME-TRUNC": lambda: live([tool("a" * (63 - len("mcp_srv_")))]),
    "CODEX-STARTUP-10S": lambda: live([tool()], ready_seconds=10.0),
    "CC-STARTUP-30S": lambda: live([tool()], ready_seconds=30.0),
    "CODEX-TOOLS-2048": lambda: live([tool(f"t{i}") for i in range(2048)]),
    "CHATGPT-3MB": lambda: live([tool()], list_bytes=3_000_000),
    "CHATGPT-SCHEMA-TEXT": lambda: live([tool()], list_bytes=1_800_000),
    "CHATGPT-INSTRUCTIONS-512": lambda: live([tool()], initialize={"capabilities": {}, "instructions": "i" * 512}),
    "OPENAI-NAME-64": lambda: live([tool("x" * 64)]),
    "API-PROPKEY": lambda: live([tool(inputSchema=schema(**{"a" * 64: {"type": "string"}}))]),
}


@pytest.mark.parametrize("rule_id", sorted(EDGES))
def test_limits_are_exact_at_the_edge(rule_id):
    """Just inside each numeric limit must not fire."""
    assert rule_id not in hit_ids(EDGES[rule_id]())


def test_rules_database_is_well_formed():
    seen = set()
    for rule in DB["rules"]:
        assert rule["id"] not in seen
        seen.add(rule["id"])
        assert rule["sources"], rule["id"]
        for src in rule["sources"]:
            assert src["url"].startswith("https://"), rule["id"]
            assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", src["date"]), rule["id"]
            assert src["kind"] in {"docs", "staff", "issue", "report", "measured", "source"}, rule["id"]
        for key in ("title", "happens", "fix"):
            assert rule[key].strip(), (rule["id"], key)
    for client in DB["clients"]:
        assert any(r["client"] == client for r in DB["rules"]), client


# Expected values copied from gemini-cli's own tests (packages/core/src/tools/mcp-tool.test.ts).
@pytest.mark.parametrize(
    "name,expected",
    [
        ("myFunction", "mcp_myFunction"),
        ("invalid-name with spaces", "mcp_invalid-name_with_spaces"),
        ("x" * 80, "mcp_xxxxxxxxxxxxxxxxxxxxxxxxxx...xxxxxxxxxxxxxxxxxxxxxxxxxxxxxx"),
        ("!@#$%^&*()", "mcp___________"),
        ("My Tool", "mcp_My_Tool"),
        ("namespace:tool", "mcp_namespace:tool"),
        ("alsoValid-123.name", "mcp_alsoValid-123.name"),
    ],
)
def test_gemini_name_matches_gemini_cli(name, expected):
    assert gemini_valid_name(name) == expected


@pytest.mark.parametrize("length", [63, 64, 80])
def test_gemini_name_length_matches_gemini_cli(length):
    assert len(gemini_valid_name("a" * length)) == 63


def test_gemini_middle_cut_matches_gemini_cli():
    assert re.fullmatch(r"mcp_a{26}\.\.\.b{30}", gemini_valid_name("a" * 40 + "__" + "b" * 40))


def test_cursor_hint_says_how_long_the_server_name_can_be():
    rep = evaluate(TRIGGERS["CURSOR-NAME-60"](), DB, ["cursor"])
    (r,) = [r for r in rep.hits if r.rule["id"] == "CURSOR-NAME-60"]
    longest = len("create_pull_request_review_comment_reply")
    assert f"{60 - longest} characters or fewer" in r.hint


def test_tool_rules_are_skipped_when_tools_could_not_be_listed():
    cap = Capture(tools=[], transport="http", listed=False, auth_challenge={"status": 401, "www_authenticate": None})
    rep = evaluate(cap, DB, ["chatgpt"])
    assert [r.rule["id"] for r in rep.hits] == ["CHATGPT-OAUTH-401"]
    assert "CHATGPT-READONLY" in {r.rule["id"] for r in rep.skipped}


def test_saved_file_skips_what_it_cannot_know():
    cap = Capture(tools=[tool()], transport="file")
    skipped = {r.rule["id"] for r in evaluate(cap, DB).skipped}
    assert {"CC-STARTUP-30S", "CODEX-STARTUP-10S", "CHATGPT-OAUTH-401", "CODEX-STALE-LIST"} <= skipped


def test_readme_lists_every_rule():
    import os

    readme = open(os.path.join(os.path.dirname(__file__), "..", "README.md"), encoding="utf-8").read()
    assert f"Last checked {DB['checked']}" in readme
    for rule in DB["rules"]:
        assert rule["title"].replace("|", "/") in readme, rule["id"]
        for src in rule["sources"]:
            assert src["url"] in readme, (rule["id"], src["url"])
