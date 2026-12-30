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


@pytest.mark.parametrize("content", ['{"servers": {},,}', '{"servers": {,}}', '{"servers": {} /*'])
def test_reject_invalid_jsonc(tmp_path, content):
    path = tmp_path / "mcp.json"
    path.write_text(content)
    with pytest.raises(ConfigError, match="not valid JSON"):
        load_config(str(path))
