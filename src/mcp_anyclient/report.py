"""Turn a Report into text, Markdown or JSON."""

import json
import textwrap
from typing import Any, Dict, List

from . import __version__
from .checks import Capture
from .engine import Report, RuleResult

LABEL = {"breaks": "BREAKS", "risk": "RISK", "degrades": "WARN", "note": "note", "ok": "ok"}
VERDICT_TEXT = {
    "breaks": "BREAKS",
    "risk": "MAY BREAK",
    "degrades": "WORKS, WITH PROBLEMS",
    "note": "ok (notes only)",
    "ok": "ok",
}
NAME_FROM = {
    "flag": "from --server-name",
    "config": "the key in your config",
    "saved": "from the saved file",
    "serverInfo": "from serverInfo; pass --server-name with the key users put in their config",
    "default": "a guess; pass --server-name with the key users put in their config",
}
WIDTH = 78
MAX_TOOLS = 5


def _summary_lines(cap: Capture) -> List[str]:
    out = []
    kind = {"stdio": "local command", "http": "Streamable HTTP", "file": "saved tool list"}[cap.transport]
    out.append(f"server:  {cap.source} ({kind})")
    if cap.project:
        out.append(f"project: {cap.project}")
    out.append(f'name:    "{cap.server_name}" ({NAME_FROM.get(cap.server_name_from, "")})')
    if cap.listed:
        bits = [f"{len(cap.tools)} tools"]
        if cap.list_bytes is not None or cap.tools:
            from .checks import _list_bytes, _mb

            n = _list_bytes(cap)
            bits.append(f"tools/list {_mb(n)}" + ("" if cap.list_bytes_exact else " (estimated)"))
        if cap.pages > 1:
            bits.append(f"{cap.pages} pages")
        if cap.ready_seconds is not None:
            bits.append(f"ready in {cap.ready_seconds:.1f} s")
        out.append("tools:   " + ", ".join(bits))
    return out


def _hit_tools(r: RuleResult, verbose: bool) -> List[str]:
    lines = []
    hits = r.hits if verbose else r.hits[:MAX_TOOLS]
    for h in hits:
        who = h.tool if h.tool is not None else ""
        text = who + (f": {h.detail}" if who and h.detail else h.detail)
        lines.append(text)
    more = len(r.hits) - len(hits)
    if more > 0:
        lines.append(f"...and {more} more (use --verbose to see all)")
    return lines


def _wrap(text: str, indent: str, rest: str = "") -> List[str]:
    return textwrap.wrap(
        text,
        WIDTH,
        initial_indent=indent,
        subsequent_indent=rest or (indent + "  "),
        break_on_hyphens=False,
        break_long_words=False,
    ) or [indent]


def source_text(src: Dict[str, Any]) -> str:
    when = f"read {src['date']}" if src["kind"] == "docs" else src["date"]
    return f"{src['title']} ({src['kind']}, {when}) {src['url']}"


def to_text(rep: Report, verbose: bool = False) -> str:
    cap = rep.capture
    db = rep.db
    out = [f"mcp-anyclient {__version__} (app limits last checked {db['checked']})"]
    out += _summary_lines(cap)
    for note in cap.notes:
        out += _wrap(note, "note:    ", " " * 9)
    out.append("")
    width = max(len(db["clients"][c]["name"]) for c in rep.clients) + 2
    for c in rep.clients:
        v = rep.verdict(c)
        count = sum(1 for r in rep.for_client(c) if r.status == "hit")
        extra = f"  ({count} finding{'s' if count != 1 else ''})" if count else ""
        out.append(f"  {db['clients'][c]['name']:<{width}}{VERDICT_TEXT[v]}{extra}")
    out.append("")
    for r in rep.hits:
        rule = r.rule
        name = db["clients"][rule["client"]]["name"]
        head = f"[{LABEL[rule['severity']]}] {name} - {rule['title']}  ({rule['id']})"
        out += _wrap(head, "")
        for line in _hit_tools(r, verbose):
            out += _wrap(line, "    ")
        version = f" Seen on version {rule['version']}." if rule.get("version") else ""
        out += _wrap("What happens: " + rule["happens"] + version, "  ")
        out += _wrap("Fix: " + rule["fix"], "  ")
        if r.hint:
            out += _wrap(r.hint, "  ")
        for src in rule["sources"]:
            out += _wrap("Source: " + source_text(src), "  ")
        out.append("")
    if rep.skipped:
        ids = ", ".join(r.rule["id"] for r in rep.skipped)
        why = "a saved tool list has no" if cap.transport == "file" else "this run could not see the"
        out += _wrap(f"Not checked ({why} data they need): {ids}", "")
        out.append("")
    total = len(rep.hits)
    if total == 0:
        out.append("No known problems in the apps checked. That means none of the limits on file apply,")
        out.append("not that every app is guaranteed to work. Run --list-rules to see what is checked.")
    else:
        counts = {s: sum(1 for r in rep.hits if r.rule["severity"] == s) for s in ("breaks", "risk", "degrades", "note")}
        out.append(
            f"{counts['breaks']} breaking, {counts['risk']} risky, {counts['degrades']} degrading, {counts['note']} notes"
        )
    return "\n".join(out) + "\n"


def to_markdown(rep: Report, verbose: bool = True) -> str:
    cap = rep.capture
    db = rep.db
    out = [f"### mcp-anyclient: `{cap.source}`", ""]
    if cap.project:
        out.extend([f"Server `{cap.server_name}` in project `{cap.project}`", ""])
    elif cap.server_name_from == "saved":
        out.extend([f"Server `{cap.server_name}`", ""])
    out.append("| App | Result |")
    out.append("|---|---|")
    for c in rep.clients:
        v = rep.verdict(c)
        out.append(f"| {db['clients'][c]['name']} | {VERDICT_TEXT[v]} |")
    out.append("")
    for r in rep.hits:
        rule = r.rule
        name = db["clients"][rule["client"]]["name"]
        out.append(f"**{LABEL[rule['severity']]}: {name}, {rule['title']}** (`{rule['id']}`)")
        out.append("")
        for line in _hit_tools(r, verbose):
            out.append(f"- `{line}`" if line and not line.startswith("...") else f"- {line}")
        out.append("")
        out.append(f"{rule['happens']} Fix: {rule['fix']}")
        if r.hint:
            out.append(f"{r.hint}")
        srcs = "; ".join(f"[{s['title']}]({s['url']}) ({s['kind']}, {s['date']})" for s in rule["sources"])
        out.append(f"Source: {srcs}")
        out.append("")
    out.append(f"_App limits last checked {db['checked']}._")
    return "\n".join(out) + "\n"


def to_json(rep: Report) -> str:
    cap = rep.capture
    data: Dict[str, Any] = {
        "tool": f"mcp-anyclient {__version__}",
        "limits_checked": rep.db["checked"],
        "server": {
            "source": cap.source,
            "transport": cap.transport,
            "name": cap.server_name,
            "name_from": cap.server_name_from,
            "tools": len(cap.tools),
            "tools_listed": cap.listed,
            "list_bytes": cap.list_bytes,
            "ready_seconds": cap.ready_seconds,
            "notes": cap.notes,
        },
        "apps": {c: rep.verdict(c) for c in rep.clients},
        "findings": [
            {
                "id": r.rule["id"],
                "app": r.rule["client"],
                "severity": r.rule["severity"],
                "title": r.rule["title"],
                "items": [{"tool": h.tool, "detail": h.detail} for h in r.hits],
                "happens": r.rule["happens"],
                "fix": r.rule["fix"],
                "hint": r.hint,
                "sources": r.rule["sources"],
            }
            for r in rep.hits
        ],
        "not_checked": [r.rule["id"] for r in rep.skipped],
    }
    if cap.project:
        data["server"]["project"] = cap.project
    return json.dumps(data, indent=2) + "\n"


def rules_text(db: Dict[str, Any]) -> str:
    out = [f"App limits on file (last checked {db['checked']}):", ""]
    for c, info in db["clients"].items():
        rules = [r for r in db["rules"] if r["client"] == c]
        if not rules:
            continue
        out.append(info["name"])
        for r in rules:
            out += _wrap(f"{r['id']:<24} {LABEL[r['severity']]:<6} {r['title']}", "  ")
            for s in r["sources"]:
                out += _wrap(source_text(s), "      ")
        out.append("")
    return "\n".join(out)
