"""The checks behind each rule in rules.json.

Every check takes a :class:`Capture` (what we learned about the server) and the
rule's ``params``, and returns a list of :class:`Hit`. An empty list means the
rule does not apply. A check that needs something the capture doesn't have
(for example a start-up time from a saved tool list) returns ``None``, and the
report shows the rule as "not checked".
"""

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

MAX_SAFE_INT = 2 ** 53


@dataclass
class Capture:
    """Everything one run learned about a server."""

    tools: List[Dict[str, Any]]
    source: str = ""
    transport: str = "file"  # file | stdio | http
    server_name: str = ""
    server_name_from: str = "default"  # flag | config | saved | serverInfo | default
    initialize: Optional[Dict[str, Any]] = None
    list_bytes: Optional[int] = None  # size of the tools/list result(s) as sent
    list_bytes_exact: bool = False  # True when measured on the wire
    pages: int = 1
    ready_seconds: Optional[float] = None  # spawn/connect -> tools/list done
    auth_challenge: Optional[Dict[str, Any]] = None  # 401 seen without a token
    notes: List[str] = field(default_factory=list)
    listed: bool = True  # False when the tools could not be read (e.g. sign-in needed)
    project: Optional[str] = None

    @property
    def is_live(self) -> bool:
        return self.transport in ("stdio", "http")


@dataclass
class Hit:
    tool: Optional[str]
    detail: str


def _compact(obj: Any) -> str:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


def _size(obj: Any) -> int:
    return len(_compact(obj).encode("utf-8"))


def _name(tool: Dict[str, Any]) -> str:
    name = tool.get("name")
    return name if isinstance(name, str) else ""


def _input_schema(tool: Dict[str, Any]) -> Dict[str, Any]:
    schema = tool.get("inputSchema")
    return schema if isinstance(schema, dict) else {}


def _walk(node: Any, path: str = "#"):
    """Yield (path, dict) for every JSON object inside a schema."""
    if isinstance(node, dict):
        yield path, node
        for key, value in node.items():
            yield from _walk(value, f"{path}/{key}")
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from _walk(value, f"{path}/{i}")


def sanitize(text: str, pattern: str = r"[^A-Za-z0-9_-]", repl: str = "_") -> str:
    return re.sub(pattern, repl, text)


def gemini_valid_name(name: str) -> str:
    """Port of gemini-cli's generateValidName (packages/core/src/tools/mcp-tool.ts)."""
    name = name if name.startswith("mcp_") else f"mcp_{name}"
    name = re.sub(r"[^a-zA-Z0-9_\-.:]", "_", name)
    if re.match(r"^[^a-zA-Z_]", name):
        name = f"_{name}"
    safe_limit = 64 - 1
    if len(name) > safe_limit:
        name = name[:30] + "..." + name[-30:]
    return name


def gemini_name(server: str, tool: str) -> str:
    """The name Gemini CLI gives an MCP tool: generateValidName(`${server}_${tool}`)."""
    return gemini_valid_name(f"{server}_{tool}")


# --- checks -----------------------------------------------------------------


def prefixed_name_length(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    server = cap.server_name
    if p.get("sanitize_server"):
        server = sanitize(server)
    hits = []
    for tool in cap.tools:
        full = p["template"].format(server=server, tool=_name(tool))
        if len(full) > p["max"]:
            hits.append(Hit(_name(tool), f"{full} is {len(full)} characters"))
    return hits


def combined_name_length(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    hits = []
    for tool in cap.tools:
        total = len(cap.server_name) + len(_name(tool))
        if total > p["max"]:
            hits.append(
                Hit(_name(tool), f"{len(cap.server_name)} + {len(_name(tool))} = {total} characters")
            )
    return hits


def tool_name_pattern(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    rx = re.compile(p["pattern"])
    hits = []
    for tool in cap.tools:
        name = _name(tool)
        if not rx.match(name):
            bad = sorted(set(re.sub(r"[A-Za-z0-9_-]", "", name)))
            why = []
            if bad:
                why.append("has " + " ".join(repr(c) for c in bad))
            why.append(f"{len(name)} characters")
            hits.append(Hit(name, ", ".join(why)))
    return hits


def server_name_pattern(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    if not re.match(p["pattern"], cap.server_name):
        return [Hit(None, f'server name "{cap.server_name}" ({len(cap.server_name)} characters)')]
    return []


def name_has_chars(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    return [Hit(_name(t), "") for t in cap.tools if any(c in _name(t) for c in p["chars"])]


def name_collision(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    groups: Dict[str, List[str]] = {}
    for tool in cap.tools:
        key = re.sub(p["replace"], p["with"], _name(tool))
        groups.setdefault(key, []).append(_name(tool))
    return [
        Hit(names[0], "same as " + ", ".join(names[1:]) + f" once punctuation becomes {p['with']}")
        for names in groups.values()
        if len(set(names)) > 1
    ]


def gemini_truncated(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    hits = []
    for tool in cap.tools:
        final = gemini_name(cap.server_name, _name(tool))
        if "..." in final and "..." not in _name(tool):
            hits.append(Hit(_name(tool), f"becomes {final}"))
    return hits


def gemini_collision(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    groups: Dict[str, List[str]] = {}
    for tool in cap.tools:
        groups.setdefault(gemini_name(cap.server_name, _name(tool)), []).append(_name(tool))
    return [
        Hit(names[0], f"{' and '.join(names)} all become {final}")
        for final, names in groups.items()
        if len(names) > 1
    ]


def property_keys(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    rx = re.compile(p["pattern"])
    hits = []
    for tool in cap.tools:
        props = _input_schema(tool).get("properties")
        if not isinstance(props, dict):
            continue
        bad = [k for k in props if not rx.match(k)]
        if bad:
            hits.append(Hit(_name(tool), "argument " + ", ".join(repr(k) for k in bad)))
    return hits


def missing_root_type(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    return [
        Hit(_name(t), "inputSchema has no \"type\"")
        for t in cap.tools
        if "type" not in _input_schema(t)
    ]


def root_composition(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    hits = []
    for tool in cap.tools:
        keys = [k for k in p["keys"] if k in _input_schema(tool)]
        if keys:
            hits.append(Hit(_name(tool), "root has " + ", ".join(keys)))
    return hits


def root_composition_with_properties(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    hits = []
    for tool in cap.tools:
        schema = _input_schema(tool)
        keys = [k for k in ("oneOf", "anyOf") if k in schema]
        if keys and "properties" in schema:
            hits.append(Hit(_name(tool), "root has properties and " + ", ".join(keys)))
    return hits


def has_output_schema(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    return [Hit(_name(t), "") for t in cap.tools if isinstance(t.get("outputSchema"), dict)]


def output_schema_features(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    hits = []
    for tool in cap.tools:
        schema = tool.get("outputSchema")
        if not isinstance(schema, dict):
            continue
        found = set()
        for _, node in _walk(schema):
            for key in p["keys"]:
                if key in node:
                    found.add(key)
            if p.get("null_type"):
                t = node.get("type")
                if t == "null" or (isinstance(t, list) and "null" in t):
                    found.add('type "null"')
        if found:
            hits.append(Hit(_name(tool), "outputSchema has " + ", ".join(sorted(found))))
    return hits


def int64_args(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    hits = []
    for tool in cap.tools:
        names = []
        for path, node in _walk(_input_schema(tool)):
            if node.get("type") not in ("integer", ["integer"]) and not (
                isinstance(node.get("type"), list) and "integer" in node["type"]
            ):
                continue
            fmt = node.get("format")
            big = any(
                isinstance(node.get(k), (int, float)) and abs(node[k]) > MAX_SAFE_INT
                for k in ("maximum", "minimum", "exclusiveMaximum", "exclusiveMinimum")
            )
            if fmt in ("int64", "uint64") or big:
                names.append(path.replace("#/properties/", "").replace("/properties/", "."))
        if names:
            hits.append(Hit(_name(tool), ", ".join(names)))
    return hits


def startup_time(cap: Capture, p: Dict[str, Any]) -> Optional[List[Hit]]:
    if cap.transport == "http":
        return []  # a remote server is already running; nothing to start
    if cap.ready_seconds is None:
        return None
    if cap.ready_seconds > p["max_seconds"]:
        return [Hit(None, f"ready after {cap.ready_seconds:.1f} s (limit {p['max_seconds']} s)")]
    return []


def tool_count(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    if len(cap.tools) > p["max"]:
        return [Hit(None, f"{len(cap.tools)} tools (limit {p['max']})")]
    return []


def tool_count_between(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    if p["min"] <= len(cap.tools) <= p["max"]:
        return [Hit(None, f"{len(cap.tools)} tools")]
    return []


def _list_bytes(cap: Capture) -> int:
    if cap.list_bytes is not None:
        return cap.list_bytes
    return _size({"tools": cap.tools})


def _mb(n: int) -> str:
    if n < 100_000:
        return f"{n / 1000:.1f} KB"
    return f"{n / 1_000_000:.2f} MB"


def list_bytes(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    n = _list_bytes(cap)
    if n > p["min_bytes"]:
        return [Hit(None, f"tools/list is {_mb(n)}{_biggest(cap)}")]
    return []


def list_bytes_between(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    n = _list_bytes(cap)
    if p["min_bytes"] < n <= p["max_bytes"]:
        return [Hit(None, f"tools/list is {_mb(n)}{_biggest(cap)}")]
    return []


def _biggest(cap: Capture) -> str:
    if not cap.tools:
        return ""
    parts = {"outputSchema": 0, "inputSchema": 0, "_meta": 0}
    for tool in cap.tools:
        for key in parts:
            if key in tool:
                parts[key] += _size(tool[key])
    key, n = max(parts.items(), key=lambda kv: kv[1])
    if n == 0:
        return ""
    return f"; {key} makes up {_mb(n)}"


def schema_bytes(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    hits = []
    for tool in cap.tools:
        n = _size(_input_schema(tool))
        if n >= p["min_bytes"]:
            hits.append(Hit(_name(tool), f"inputSchema is {n / 1024:.1f} KB"))
    return hits


def enum_in_composition(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    hits = []
    for tool in cap.tools:
        schema = _input_schema(tool)
        if _size(schema) <= p["min_bytes"]:
            continue
        found = False
        for _, node in _walk(schema):
            for key in ("anyOf", "oneOf"):
                branches = node.get(key)
                if isinstance(branches, list) and any(
                    "enum" in b for _, b in _walk(branches)
                ):
                    found = True
        if found:
            hits.append(Hit(_name(tool), f"inputSchema is {_size(schema) / 1024:.1f} KB"))
    return hits


def has_keyword(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    hits = []
    for tool in cap.tools:
        if any(p["keyword"] in node for _, node in _walk(_input_schema(tool))):
            hits.append(Hit(_name(tool), ""))
    return hits


def _annotations(tool: Dict[str, Any]) -> Dict[str, Any]:
    ann = tool.get("annotations")
    return ann if isinstance(ann, dict) else {}


def missing_annotation(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    key = p["annotation"]
    return [Hit(_name(t), "") for t in cap.tools if not isinstance(_annotations(t).get(key), bool)]


def missing_any_annotation(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    hits = []
    for tool in cap.tools:
        missing = [k for k in p["annotations"] if not isinstance(_annotations(tool).get(k), bool)]
        # readOnlyHint alone is reported by CHATGPT-READONLY; only flag the others here.
        missing = [k for k in missing if k != "readOnlyHint"]
        if missing:
            hits.append(Hit(_name(tool), "no " + ", ".join(missing)))
    return hits


def description_length(cap: Capture, p: Dict[str, Any]) -> List[Hit]:
    hits = []
    for tool in cap.tools:
        desc = tool.get("description")
        if isinstance(desc, str) and len(desc) > p["max"]:
            hits.append(Hit(_name(tool), f"{len(desc):,} characters"))
    return hits


def _capabilities(cap: Capture) -> Optional[Dict[str, Any]]:
    if cap.initialize is None:
        return None
    caps = cap.initialize.get("capabilities")
    return caps if isinstance(caps, dict) else {}


def list_changed(cap: Capture, p: Dict[str, Any]) -> Optional[List[Hit]]:
    caps = _capabilities(cap)
    if caps is None:
        return None
    tools = caps.get("tools")
    if isinstance(tools, dict) and tools.get("listChanged") is True:
        return [Hit(None, "capabilities.tools.listChanged is true")]
    return []


def instructions_length(cap: Capture, p: Dict[str, Any]) -> Optional[List[Hit]]:
    if cap.initialize is None:
        return None
    text = cap.initialize.get("instructions")
    if isinstance(text, str) and len(text) > p["max"]:
        return [Hit(None, f"instructions are {len(text):,} characters")]
    return []


def oauth_challenge(cap: Capture, p: Dict[str, Any]) -> Optional[List[Hit]]:
    if cap.transport == "stdio":
        return []  # local servers don't sign in over HTTP
    if cap.transport != "http":
        return None
    if cap.auth_challenge:
        header = cap.auth_challenge.get("www_authenticate") or "no WWW-Authenticate header"
        return [Hit(None, f"401 without a token ({header})")]
    return []


CHECKS: Dict[str, Callable[[Capture, Dict[str, Any]], Optional[List[Hit]]]] = {
    "prefixed_name_length": prefixed_name_length,
    "combined_name_length": combined_name_length,
    "tool_name_pattern": tool_name_pattern,
    "server_name_pattern": server_name_pattern,
    "name_has_chars": name_has_chars,
    "name_collision": name_collision,
    "gemini_truncated": gemini_truncated,
    "gemini_collision": gemini_collision,
    "property_keys": property_keys,
    "missing_root_type": missing_root_type,
    "root_composition": root_composition,
    "root_composition_with_properties": root_composition_with_properties,
    "has_output_schema": has_output_schema,
    "output_schema_features": output_schema_features,
    "int64_args": int64_args,
    "startup_time": startup_time,
    "tool_count": tool_count,
    "tool_count_between": tool_count_between,
    "list_bytes": list_bytes,
    "list_bytes_between": list_bytes_between,
    "schema_bytes": schema_bytes,
    "enum_in_composition": enum_in_composition,
    "has_keyword": has_keyword,
    "missing_annotation": missing_annotation,
    "missing_any_annotation": missing_any_annotation,
    "description_length": description_length,
    "list_changed": list_changed,
    "instructions_length": instructions_length,
    "oauth_challenge": oauth_challenge,
}
