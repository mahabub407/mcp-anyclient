"""Read MCP server entries from the config files AI apps use.

Supported: Claude Desktop (claude_desktop_config.json), Claude Code (.mcp.json,
~/.claude.json), Cursor (.cursor/mcp.json), Gemini CLI (settings.json) and
Windsurf, which all use "mcpServers"; VS Code (.vscode/mcp.json), which uses
"servers"; and Codex (config.toml, "[mcp_servers.<name>]", Python 3.11+).
"""

import json
import os
import re
import sys
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


class ConfigError(Exception):
    pass


@dataclass
class ServerEntry:
    name: str
    command: Optional[List[str]] = None
    env: Dict[str, str] = field(default_factory=dict)
    cwd: Optional[str] = None
    url: Optional[str] = None
    headers: Dict[str, str] = field(default_factory=dict)
    skipped: Optional[str] = None  # why we can't start it
    project: Optional[str] = None  # Claude Code project folder, not part of the server name


_VAR = re.compile(r"\$\{(?:env:)?([A-Za-z_][A-Za-z0-9_]*)\}")


def _expand(value: Any) -> Any:
    """Expand ${VAR} and ${env:VAR} from the environment; leave other ${...} alone."""
    if isinstance(value, str):
        return _VAR.sub(lambda m: os.environ.get(m.group(1), m.group(0)), value)
    if isinstance(value, list):
        return [_expand(v) for v in value]
    if isinstance(value, dict):
        return {k: _expand(v) for k, v in value.items()}
    return value


_JSONC_TOKEN = re.compile(
    r'"(?:[^"\\]|\\.)*"|//[^\r\n]*|/\*.*?\*/|,|[^\s]', re.DOTALL
)


def _strip_jsonc(text: str) -> str:
    """Blank comments and trailing commas without changing source positions."""
    chars = list(text)
    comma = None
    previous = None
    for match in _JSONC_TOKEN.finditer(text):
        token = match.group()
        if token.startswith(("//", "/*")):
            for pos in range(match.start(), match.end()):
                if chars[pos] not in "\r\n":
                    chars[pos] = " "
            continue
        if comma is not None and token in ("}", "]"):
            chars[comma] = " "
        comma = match.start() if token == "," and previous not in ("{", "[", ",") else None
        previous = token
    return "".join(chars)


def load_config(path: str) -> List[ServerEntry]:
    with open(path, "rb") as fh:
        raw = fh.read()
    if path.endswith(".toml"):
        return _from_toml(raw, path)
    try:
        text = raw.decode("utf-8-sig")
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            data = json.loads(_strip_jsonc(text))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ConfigError(f"{path} is not valid JSON: {exc}") from None
    if not isinstance(data, dict):
        raise ConfigError(f"{path} is not a JSON object")
    servers = data.get("mcpServers")
    if servers is None:
        servers = data.get("servers")  # VS Code
    if servers is None and isinstance(data.get("mcp"), dict):
        servers = data["mcp"].get("servers")  # VS Code settings.json
    base = os.path.dirname(os.path.abspath(path))
    entries = []
    if isinstance(servers, dict):
        entries.extend(_entry(name, spec, base) for name, spec in servers.items())
    elif servers is not None:
        raise ConfigError(f'{path} has no valid "mcpServers" or "servers" section')

    projects = data.get("projects")
    if isinstance(projects, dict):
        for folder, project in projects.items():
            if not isinstance(project, dict) or "mcpServers" not in project:
                continue
            scoped = project["mcpServers"]
            if not isinstance(scoped, dict):
                raise ConfigError(f'{path}: "mcpServers" for project {folder} is not an object')
            project_dir = os.path.join(base, folder)
            disabled = project.get("disabledMcpServers", [])
            for name, spec in scoped.items():
                if isinstance(disabled, list) and name in disabled:
                    spec = {"disabled": True}
                entry = _entry(name, spec, project_dir)
                entry.project = folder
                if entry.command and entry.cwd is None and os.path.isdir(project_dir):
                    entry.cwd = project_dir
                entries.append(entry)
    if servers is None and not entries:
        raise ConfigError(f'{path} has no "mcpServers" or "servers" section')
    return entries


def _entry(name: str, spec: Any, base: str) -> ServerEntry:
    entry = ServerEntry(name=name)
    if not isinstance(spec, dict):
        entry.skipped = "entry is not an object"
        return entry
    spec = _expand(spec)
    if spec.get("disabled") is True or spec.get("enabled") is False:
        entry.skipped = "disabled in the config"
        return entry
    url = spec.get("url") or spec.get("serverUrl") or spec.get("httpUrl")
    kind = str(spec.get("type") or spec.get("transport") or "").lower()
    if url:
        if kind == "sse" or (kind == "" and str(url).rstrip("/").endswith("/sse")):
            entry.skipped = "legacy SSE transport is not supported; use the Streamable HTTP URL"
            return entry
        entry.url = str(url)
        headers = spec.get("headers") or spec.get("http_headers") or {}
        entry.headers = {str(k): str(v) for k, v in headers.items()} if isinstance(headers, dict) else {}
        return entry
    command = spec.get("command")
    if not command:
        entry.skipped = "no command or url"
        return entry
    args = spec.get("args") or []
    entry.command = [str(command)] + [str(a) for a in args]
    env = spec.get("env") or {}
    entry.env = {str(k): str(v) for k, v in env.items()} if isinstance(env, dict) else {}
    cwd = spec.get("cwd")
    if cwd:
        entry.cwd = cwd if os.path.isabs(cwd) else os.path.join(base, cwd)
    return entry


def _from_toml(raw: bytes, path: str) -> List[ServerEntry]:
    if sys.version_info < (3, 11):
        raise ConfigError("reading Codex config.toml needs Python 3.11 or newer")
    import tomllib

    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ConfigError(f"{path} is not valid TOML: {exc}") from None
    servers = data.get("mcp_servers")
    if not isinstance(servers, dict):
        raise ConfigError(f"{path} has no [mcp_servers.<name>] tables")
    base = os.path.dirname(os.path.abspath(path))
    return [_entry(name, spec, base) for name, spec in servers.items()]
