"""The command line: inputs, formats, exit codes and app configs."""

import json
import shutil
import sys

import pytest

from conftest import FAKE, tool
from mcp_anyclient.cli import main

CLEAN = [tool("get_item"), tool("list_items")]
CURSOR_BREAKER = [tool("create_pull_request_review_comment_reply")]  # 40 chars


def write(tmp_path, name, data, raw=False):
    p = tmp_path / name
    p.write_text(data if raw else json.dumps(data), encoding="utf-8")
    return str(p)


def test_clean_file_exits_0(tmp_path, capsys):
    assert main([write(tmp_path, "t.json", {"tools": CLEAN}), "--server-name", "items"]) == 0
    out = capsys.readouterr().out
    assert "No known problems" in out
    assert "Not checked" in out  # a saved file can't show start-up time


def test_breaking_finding_exits_1_and_names_the_rule(tmp_path, capsys):
    path = write(tmp_path, "t.json", {"tools": CURSOR_BREAKER})
    assert main([path, "--server-name", "google_workspace_admin"]) == 1
    out = capsys.readouterr().out
    assert "[BREAKS] Cursor" in out and "CURSOR-NAME-60" in out
    assert "22 + 40 = 62 characters" in out
    assert "a server name of 20 characters or fewer fits" in " ".join(out.split())
    assert "https://forum.cursor.com/t/google-gws-cli-tool-names-too-long/153918" in out


def test_server_name_changes_the_answer(tmp_path):
    path = write(tmp_path, "t.json", {"tools": CURSOR_BREAKER})
    assert main([path, "--server-name", "gws", "--apps", "cursor"]) == 0


def test_fail_on(tmp_path):
    path = write(tmp_path, "t.json", {"tools": [tool(annotations={})]})  # ChatGPT degrades only
    assert main([path, "--apps", "chatgpt"]) == 0
    assert main([path, "--apps", "chatgpt", "--fail-on", "degrades"]) == 1
    path2 = write(tmp_path, "t2.json", {"tools": CURSOR_BREAKER})
    assert main([path2, "--server-name", "google_workspace_admin", "--fail-on", "never"]) == 0


def test_apps_filter_and_unknown_app(tmp_path, capsys):
    path = write(tmp_path, "t.json", {"tools": CLEAN})
    assert main([path, "--apps", "cursor,chatgpt"]) == 0
    out = capsys.readouterr().out
    assert "Cursor" in out and "ChatGPT" in out and "Codex" not in out
    with pytest.raises(SystemExit):
        main([path, "--apps", "notepad"])
    assert "unknown app(s): notepad" in capsys.readouterr().err


def test_json_format(tmp_path, capsys):
    path = write(tmp_path, "t.json", {"tools": [tool("items.get")]})
    assert main([path, "--format", "json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["apps"]["claude-api"] == "breaks"
    assert data["apps"]["cursor"] == "note"
    ids = [f["id"] for f in data["findings"]]
    assert "API-NAME" in ids and "OPENAI-NAME-64" in ids
    assert all(f["sources"] for f in data["findings"])


def test_markdown_format(tmp_path, capsys):
    path = write(tmp_path, "t.json", {"tools": [tool("items.get")]})
    main([path, "--format", "markdown"])
    out = capsys.readouterr().out
    assert "| App | Result |" in out and "| Claude API (direct tools) | BREAKS |" in out


@pytest.mark.parametrize(
    "payload",
    [
        {"jsonrpc": "2.0", "id": 2, "result": {"tools": CLEAN}},
        {"tools": CLEAN},
        CLEAN,
    ],
)
def test_tool_file_shapes(tmp_path, payload):
    assert main([write(tmp_path, "t.json", payload), "--server-name", "x"]) == 0


def test_single_tool_and_bom(tmp_path):
    path = tmp_path / "t.json"
    path.write_bytes(b"\xef\xbb\xbf" + json.dumps(tool()).encode())
    assert main([str(path), "--server-name", "x"]) == 0


def test_bad_file(tmp_path, capsys):
    assert main([write(tmp_path, "t.json", "{not json", raw=True)]) == 2
    assert "is not JSON" in capsys.readouterr().err
    assert main([write(tmp_path, "t2.json", {"hello": 1})]) == 2
    assert "has no tool list" in capsys.readouterr().err


def test_needs_exactly_one_input(tmp_path):
    with pytest.raises(SystemExit):
        main([])
    with pytest.raises(SystemExit):
        main([write(tmp_path, "t.json", CLEAN), "--url", "http://localhost/mcp"])


def test_live_command_and_save_round_trip(tmp_path, spec_file, capsys):
    spec = spec_file({"name": "live", "instructions": "hi", "list_changed": True, "tools": CLEAN})
    saved = str(tmp_path / "saved.json")
    code = main(["--save", saved, "--server-name", "items", "--", sys.executable, FAKE, spec])
    assert code == 0
    out = capsys.readouterr().out
    assert "local command" in out and "ready in" in out
    data = json.loads(open(saved, encoding="utf-8").read())
    assert data["initialize"]["serverInfo"]["name"] == "live"
    assert len(data["tools"]) == 2
    # The saved file keeps capabilities, so list_changed rules still run from it.
    main([saved, "--apps", "chatgpt"])
    assert "CHATGPT-FROZEN-LIST" in capsys.readouterr().out


def test_saved_servers_keep_separate_findings_and_projects(tmp_path, spec_file, capsys):
    name = "google_workspace_admin"
    projects = {}
    for folder, tools in [("first", CLEAN), ("second", CURSOR_BREAKER)]:
        spec = {"command": sys.executable, "args": [FAKE, spec_file({"tools": tools})]}
        projects[folder] = {"mcpServers": {name: spec}}
    config = write(tmp_path, ".claude.json", {"projects": projects})
    saved = tmp_path / "saved.json"
    again = tmp_path / "again.json"
    opts = ["--apps", "cursor", "--format", "json"]
    assert main(["--config", config, "--save", str(saved), *opts]) == 1
    live = json.loads(capsys.readouterr().out)
    assert main([str(saved), "--save", str(again), *opts]) == 1
    reports = json.loads(capsys.readouterr().out)
    assert [(r["server"]["name"], r["server"]["project"], r["server"]["tools"]) for r in reports] == [
        (name, "first", 2), (name, "second", 1),
    ]
    assert [r["findings"] for r in reports] == [r["findings"] for r in live]
    assert reports[0]["findings"] == []
    assert reports[1]["findings"][0]["id"] == "CURSOR-NAME-60"
    assert json.loads(again.read_text(encoding="utf-8")) == json.loads(saved.read_text(encoding="utf-8"))


def test_saved_server_name_precedes_server_info_but_not_flag(tmp_path, capsys):
    data = {"server": "google_workspace_admin", "project": "demo", "tools": CURSOR_BREAKER,
            "initialize": {"serverInfo": {"name": "short"}}}
    path = write(tmp_path, "one.json", data)
    assert main([path, "--apps", "cursor", "--format", "json"]) == 1
    server = json.loads(capsys.readouterr().out)["server"]
    assert server["name"] == data["server"] and server["project"] == "demo"
    assert main([path, "--apps", "cursor", "--server-name", "short"]) == 0


def test_saved_global_servers_are_named_in_markdown(tmp_path, capsys):
    path = write(tmp_path, "all.json", [{"server": name, "tools": CLEAN} for name in ("one", "two")])
    assert main([path, "--format", "markdown"]) == 0
    out = capsys.readouterr().out
    assert "Server `one`" in out and "Server `two`" in out


def test_malformed_saved_server_is_not_a_tool(tmp_path, capsys):
    data = [{"server": "one", "tools": CLEAN}, {"server": "two", "tools": None}]
    assert main([write(tmp_path, "bad.json", data)]) == 2
    assert "has no tool list" in capsys.readouterr().err


def test_cmd_flag(spec_file, capsys):
    spec = spec_file({"tools": CLEAN})
    cmd = f'"{sys.executable}" "{FAKE}" "{spec}"'
    assert main(["--cmd", cmd, "--server-name", "x"]) == 0


def test_env_flag_reaches_the_server(tmp_path, capsys):
    script = tmp_path / "envserver.py"
    script.write_text(
        "import json,os,sys\n"
        "for line in sys.stdin:\n"
        "    m=json.loads(line)\n"
        "    if 'id' not in m: continue\n"
        "    r={'capabilities':{},'serverInfo':{'name':'e','version':'1'}} if m['method']=='initialize' "
        "else {'tools':[{'name':os.environ['TOOL_NAME'],'inputSchema':{'type':'object'}}]}\n"
        "    print(json.dumps({'jsonrpc':'2.0','id':m['id'],'result':r}),flush=True)\n",
        encoding="utf-8",
    )
    main(["--env", "TOOL_NAME=from.env", "--apps", "claude-api", "--", sys.executable, str(script)])
    assert "from.env" in capsys.readouterr().out


def test_unreachable_command_exits_2(capsys):
    assert main(["--", "no-such-command-anyclient"]) == 2
    assert "could not start" in capsys.readouterr().err


def test_list_rules(capsys):
    assert main(["--list-rules"]) == 0
    out = capsys.readouterr().out
    assert "CURSOR-NAME-60" in out and "ChatGPT" in out and "https://" in out


def test_config_with_every_kind_of_entry(tmp_path, spec_file, http_server, capsys):
    url = http_server({"tools": CLEAN})
    config = {
        "mcpServers": {
            "google_workspace_admin": {"command": sys.executable, "args": [FAKE, spec_file({"tools": CURSOR_BREAKER})]},
            "remote": {"type": "http", "url": url},
            "old": {"url": "http://localhost:9/sse"},
            "off": {"command": "nope", "disabled": True},
        }
    }
    path = write(tmp_path, "mcp.json", config)
    code = main(["--config", path, "--apps", "cursor"])
    out, err = capsys.readouterr()
    assert code == 1
    assert 'name:    "google_workspace_admin" (the key in your config)' in out
    assert "CURSOR-NAME-60" in out
    assert "skipping old: legacy SSE" in err and "skipping off: disabled" in err
    assert out.count("mcp-anyclient 0.1.0") == 2


def test_vscode_config_and_only(tmp_path, spec_file, capsys):
    config = {"servers": {"a": {"type": "stdio", "command": sys.executable, "args": [FAKE, spec_file({"tools": CLEAN})]},
                          "b": {"command": "never-started"}}}
    path = write(tmp_path, "mcp.json", config)
    assert main(["--config", path, "--only", "a"]) == 0
    assert '"a" (the key in your config)' in capsys.readouterr().out


def test_claude_projects_keep_duplicate_names_and_global_server(tmp_path, spec_file, capsys):
    spec = {"command": sys.executable, "args": [FAKE, spec_file({"tools": CURSOR_BREAKER})]}
    config = {
        "mcpServers": {"items": spec},
        "projects": {
            "/work/first-project": {"mcpServers": {"items": spec}},
            "/work/second-project": {"mcpServers": {"items": spec, "other": {"command": "never-started"}}},
            "/work/empty": {"history": []},
        },
    }
    saved = tmp_path / "saved.json"
    path = write(tmp_path, ".claude.json", config)
    assert main(["--config", path, "--only", "items", "--apps", "cursor",
                 "--format", "json", "--save", str(saved)]) == 0
    reports = json.loads(capsys.readouterr().out)
    servers = [r["server"] for r in reports]
    assert [s["name"] for s in servers] == ["items"] * 3
    assert "project" not in servers[0]
    projects = [None, "/work/first-project", "/work/second-project"]
    assert [s.get("project") for s in servers] == projects
    assert [s.get("project") for s in json.loads(saved.read_text(encoding="utf-8"))] == projects


@pytest.mark.parametrize("fmt", ["text", "markdown"])
def test_project_only_config_reports_project_and_skips_disabled(tmp_path, spec_file, capsys, fmt):
    servers = {"docs": {"command": sys.executable, "args": [FAKE, spec_file({"tools": CLEAN})]},
               "off": {"disabled": True}}
    path = write(tmp_path, ".claude.json", {"projects": {"/work/demo": {"mcpServers": servers}}})
    assert main(["--config", path, "--format", fmt]) == 0
    out, err = capsys.readouterr()
    assert "/work/demo" in out and "docs" in out
    assert "skipping off" in err and "/work/demo" in err


def test_disabled_mcp_servers_only_skips_the_named_project_entry(tmp_path, spec_file, capsys):
    spec = {"command": sys.executable, "args": [FAKE, spec_file({"tools": CLEAN})]}
    config = {
        "mcpServers": {"items": spec},
        "projects": {
            "first": {"mcpServers": {"items": spec}, "disabledMcpServers": ["items"]},
            "second": {"mcpServers": {"items": spec}},
        },
    }
    path = write(tmp_path, ".claude.json", config)
    assert main(["--config", path, "--only", "items", "--format", "json"]) == 0
    out, err = capsys.readouterr()
    assert "skipping items (project: first): disabled in the config" in err
    assert [r["server"].get("project") for r in json.loads(out)] == [None, "second"]


def test_project_server_starts_in_project_folder_by_default(tmp_path, spec_file, monkeypatch, capsys):
    folder = tmp_path / "project"
    folder.mkdir()
    shutil.copyfile(FAKE, folder / "server.py")
    spec = {"command": sys.executable, "args": ["./server.py", spec_file({"tools": CLEAN})]}
    path = write(tmp_path, ".claude.json", {"projects": {str(folder): {"mcpServers": {"items": spec}}}})
    monkeypatch.chdir(tmp_path)
    assert main(["--config", path, "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)["server"]["project"] == str(folder)


def test_config_env_expansion(tmp_path, spec_file, monkeypatch, capsys):
    monkeypatch.setenv("ANYCLIENT_SPEC", spec_file({"tools": [tool("from.env.var")]}))
    config = {"mcpServers": {"x": {"command": sys.executable, "args": [FAKE, "${ANYCLIENT_SPEC}"]}}}
    main(["--config", write(tmp_path, "c.json", config), "--apps", "claude-api"])
    assert "from.env.var" in capsys.readouterr().out


@pytest.mark.skipif(sys.version_info < (3, 11), reason="tomllib needs Python 3.11")
def test_codex_toml_config(tmp_path, spec_file, capsys):
    spec = spec_file({"tools": CLEAN}).replace("\\", "/")
    exe = sys.executable.replace("\\", "/")
    fake = FAKE.replace("\\", "/")
    path = tmp_path / "config.toml"
    path.write_text(f'[mcp_servers.docs]\ncommand = "{exe}"\nargs = ["{fake}", "{spec}"]\n', encoding="utf-8")
    assert main(["--config", str(path)]) == 0
    assert '"docs" (the key in your config)' in capsys.readouterr().out


def test_bad_config(tmp_path, capsys):
    assert main(["--config", write(tmp_path, "c.json", {"other": {}})]) == 2
    assert 'no "mcpServers" or "servers"' in capsys.readouterr().err
