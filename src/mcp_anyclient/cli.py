"""Command line entry point."""

import argparse
import json
import sys
from typing import Dict, List, Optional

from . import __version__
from .capture import CaptureError, capture_http, capture_stdio, load_tools_file, split_command
from .checks import Capture
from .config import ConfigError, load_config
from .engine import RANK, evaluate, load_rules
from .report import rules_text, to_json, to_markdown, to_text

FAIL_LEVELS = ["breaks", "risk", "degrades", "note", "never"]

EPILOG = """\
examples:
  mcp-anyclient tools.json --server-name github
  mcp-anyclient --server-name github -- node build/index.js
  mcp-anyclient --url http://localhost:8000/mcp --header "Authorization: Bearer $TOKEN"
  mcp-anyclient --config .cursor/mcp.json
  mcp-anyclient --list-rules

exit codes: 0 nothing at --fail-on or worse, 1 something was, 2 could not run.
"""


def _parse_headers(values: List[str]) -> Dict[str, str]:
    headers = {}
    for v in values:
        if ":" not in v:
            raise SystemExit(f'mcp-anyclient: --header needs "Name: value", got {v!r}')
        k, _, val = v.partition(":")
        headers[k.strip()] = val.strip()
    return headers


def _parse_env(values: List[str]) -> Dict[str, str]:
    env = {}
    for v in values:
        if "=" not in v:
            raise SystemExit(f"mcp-anyclient: --env needs KEY=VALUE, got {v!r}")
        k, _, val = v.partition("=")
        env[k] = val
    return env


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="mcp-anyclient",
        description=(
            "Check an MCP server against the known limits of Claude Code, Claude Desktop, "
            "ChatGPT, Cursor, VS Code, Gemini CLI, Codex and the Claude and OpenAI APIs. "
            "Each finding names the app, what happens there, the fix and the source."
        ),
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    p.add_argument("tools_file", nargs="?", help="saved tools/list JSON (use - for stdin)")
    p.add_argument("--cmd", help="start a local (stdio) server with this command line")
    p.add_argument("--url", help="check a Streamable HTTP server at this URL")
    p.add_argument("--header", action="append", default=[], metavar="'Name: value'",
                   help="HTTP header for --url, e.g. an Authorization token (repeatable)")
    p.add_argument("--env", action="append", default=[], metavar="KEY=VALUE",
                   help="environment variable for --cmd (repeatable)")
    p.add_argument("--config", help="check every server in an app config file (mcp.json, claude_desktop_config.json, config.toml)")
    p.add_argument("--only", action="append", default=[], metavar="NAME", help="with --config, only these servers")
    p.add_argument("--server-name", help="the name users give the server in their app config (Cursor, Claude Code and Gemini CLI count it in tool names)")
    p.add_argument("--apps", help="comma-separated apps to check (default: all). See --list-rules")
    p.add_argument("--fail-on", choices=FAIL_LEVELS, default="breaks",
                   help="exit 1 when a finding is this bad or worse (default: breaks)")
    p.add_argument("--format", choices=["text", "markdown", "json"], default="text")
    p.add_argument("--save", metavar="PATH", help="also save what the server sent (initialize + tools) as JSON")
    p.add_argument("--timeout", type=float, default=60.0, help="seconds to wait for the server (default 60)")
    p.add_argument("-v", "--verbose", action="store_true", help="list every tool in each finding")
    p.add_argument("--list-rules", action="store_true", help="print every app limit on file, with sources")
    p.add_argument("--version", action="version", version=f"mcp-anyclient {__version__}")
    return p


def main(argv: Optional[List[str]] = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    command: List[str] = []
    if "--" in argv:
        i = argv.index("--")
        argv, command = argv[:i], argv[i + 1:]
    parser = build_parser()
    args = parser.parse_args(argv)
    db = load_rules()

    if args.list_rules:
        print(rules_text(db))
        return 0

    apps = None
    if args.apps:
        apps = [a.strip() for a in args.apps.split(",") if a.strip()]
        unknown = [a for a in apps if a not in db["clients"]]
        if unknown:
            parser.error(f"unknown app(s): {', '.join(unknown)}. Choose from: {', '.join(db['clients'])}")

    sources = sum(bool(x) for x in (args.tools_file, args.cmd, args.url, args.config, command))
    if sources != 1:
        parser.error("give exactly one of: a tools file, --cmd, --url, --config, or -- COMMAND")

    jobs = []  # (label, callable returning Capture, config entry if any)
    if args.config:
        try:
            entries = load_config(args.config)
        except (OSError, ConfigError) as exc:
            print(f"mcp-anyclient: {exc}", file=sys.stderr)
            return 2
        if args.only:
            entries = [e for e in entries if e.name in args.only]
            if not entries:
                print("mcp-anyclient: none of --only matched a server in the config", file=sys.stderr)
                return 2
        for e in entries:
            label = f"{e.name} (project: {e.project})" if e.project else e.name
            if e.skipped:
                print(f"mcp-anyclient: skipping {label}: {e.skipped}", file=sys.stderr)
                continue
            if e.url:
                jobs.append((label, lambda e=e: capture_http(e.url, e.headers, args.timeout), e))
            else:
                jobs.append((label, lambda e=e: capture_stdio(e.command, e.env, e.cwd, args.timeout), e))
        if not jobs:
            print("mcp-anyclient: no servers to check in the config", file=sys.stderr)
            return 2
    elif args.url:
        headers = _parse_headers(args.header)
        jobs.append((args.url, lambda: capture_http(args.url, headers, args.timeout), None))
    elif args.cmd or command:
        argv_cmd = command or split_command(args.cmd)
        env = _parse_env(args.env)
        jobs.append((" ".join(argv_cmd), lambda: capture_stdio(argv_cmd, env, None, args.timeout), None))
    else:
        try:
            captures = load_tools_file(args.tools_file)
        except (OSError, CaptureError) as exc:
            print(f"mcp-anyclient: {args.tools_file}: {exc}", file=sys.stderr)
            if args.format == "json":
                print("[]")
            return 2
        for cap in captures:
            jobs.append((args.tools_file, lambda cap=cap: cap, None))

    worst_rank = None
    outputs = []
    saved = []
    failed = False
    for label, run, entry in jobs:
        if args.format == "text" and (args.cmd or command or args.config):
            print(f"starting {label} ...", file=sys.stderr)
        try:
            cap = run()
        except CaptureError as exc:
            print(f"mcp-anyclient: {label}: {exc}", file=sys.stderr)
            failed = True
            continue
        _name_server(cap, args.server_name, entry.name if entry else None)
        if entry and entry.project:
            cap.project = entry.project
        saved.append({"server": cap.server_name, "initialize": cap.initialize, "tools": cap.tools})
        if cap.project:
            saved[-1]["project"] = cap.project
        rep = evaluate(cap, db, apps)
        if args.format == "json":
            outputs.append(json.loads(to_json(rep)))
        elif args.format == "markdown":
            outputs.append(to_markdown(rep))
        else:
            outputs.append(to_text(rep, verbose=args.verbose))
        w = rep.worst()
        if w is not None and (worst_rank is None or RANK[w] < worst_rank):
            worst_rank = RANK[w]

    if args.format == "json":
        print(json.dumps(outputs[0] if len(jobs) == 1 and outputs else outputs, indent=2))
    else:
        print("\n".join(outputs), end="")

    if args.save and saved:
        with open(args.save, "w", encoding="utf-8") as fh:
            json.dump(saved[0] if len(saved) == 1 else saved, fh, indent=2)
            fh.write("\n")

    if failed and not outputs:
        return 2
    if args.fail_on != "never" and worst_rank is not None and worst_rank <= RANK[args.fail_on]:
        return 1
    return 2 if failed else 0


def _name_server(cap: Capture, flag: Optional[str], config_name: Optional[str]) -> None:
    if flag:
        cap.server_name, cap.server_name_from = flag, "flag"
    elif config_name:
        cap.server_name, cap.server_name_from = config_name, "config"
    elif not cap.server_name:
        cap.server_name, cap.server_name_from = "server", "default"
