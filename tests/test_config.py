import json

import pytest

from mcp_anyclient.config import ConfigError, load_config


def test_load_vscode_jsonc(tmp_path):
    path = tmp_path / "mcp.json"
    path.write_text(
        r'''{
            // Local configuration
            "servers": {
                "remote": {"url": "https://example.org/mcp",},
                "local": {
                    "command": "node",
                    "args": ["/* literal */", "a\",]", /* end */ ],
                }, // last server
            },
        }'''
    )
    remote, local = load_config(str(path))
    assert remote.url == "https://example.org/mcp"
    assert local.command == ["node", "/* literal */", 'a",]']


def test_project_relative_cwd_and_http(tmp_path):
    path = tmp_path / ".claude.json"
    (tmp_path / "demo").mkdir()
    folder = str(tmp_path / "demo")
    servers = {"local": {"command": "node", "cwd": "tools"}, "remote": {"url": "https://example.org/mcp"}}
    path.write_text(json.dumps({"projects": {folder: {"mcpServers": servers}}}), encoding="utf-8")
    local, remote = load_config(str(path))
    assert local.project == remote.project == folder
    assert local.cwd == str(tmp_path / "demo" / "tools")
    assert remote.url == "https://example.org/mcp"
    assert remote.cwd is None


def test_only_existing_project_folders_supply_a_default_cwd(tmp_path):
    path = tmp_path / ".claude.json"
    (tmp_path / "demo").mkdir()
    servers = {"items": {"command": "node"}}
    projects = {folder: {"mcpServers": servers} for folder in ("demo", "missing")}
    path.write_text(json.dumps({"mcpServers": servers, "projects": projects}), encoding="utf-8")
    global_entry, existing, missing = load_config(str(path))
    assert global_entry.cwd is None
    assert existing.cwd == str(tmp_path / "demo")
    assert missing.cwd is None


def test_bad_project_server_section_identifies_folder(tmp_path):
    path = tmp_path / ".claude.json"
    path.write_text('{"projects": {"demo": {"mcpServers": []}}}', encoding="utf-8")
    with pytest.raises(ConfigError, match="project demo"):
        load_config(str(path))


@pytest.mark.parametrize("content", ['{"servers": {},,}', '{"servers": {,}}', '{"servers": {} /*'])
def test_reject_invalid_jsonc(tmp_path, content):
    path = tmp_path / "mcp.json"
    path.write_text(content)
    with pytest.raises(ConfigError, match="not valid JSON"):
        load_config(str(path))
