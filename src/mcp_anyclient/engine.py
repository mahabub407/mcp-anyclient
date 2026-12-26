"""Run the rules in rules.json against a Capture and work out a verdict per app."""

import json
from dataclasses import dataclass, field
from importlib import resources
from typing import Any, Dict, List, Optional

from .checks import CHECKS, Capture, Hit

SEVERITIES = ["breaks", "risk", "degrades", "note"]
RANK = {s: i for i, s in enumerate(SEVERITIES)}

# Checks that look at the server as a whole and still make sense when the tool
# list could not be read (for example because the server wants a sign-in).
NO_TOOLS_NEEDED = {"oauth_challenge", "startup_time", "list_changed", "instructions_length", "server_name_pattern"}

# Checks whose answer depends on the name the user gives the server in the app.
NAME_DEPENDENT = {"prefixed_name_length", "combined_name_length", "gemini_truncated", "gemini_collision", "server_name_pattern"}


def load_rules() -> Dict[str, Any]:
    text = resources.files("mcp_anyclient").joinpath("rules.json").read_text(encoding="utf-8")
    db = json.loads(text)
    for rule in db["rules"]:
        if rule["check"] not in CHECKS:
            raise ValueError(f"rule {rule['id']} uses unknown check {rule['check']}")
        if rule["client"] not in db["clients"]:
            raise ValueError(f"rule {rule['id']} names unknown client {rule['client']}")
        if rule["severity"] not in RANK:
            raise ValueError(f"rule {rule['id']} has unknown severity {rule['severity']}")
    return db


@dataclass
class RuleResult:
    rule: Dict[str, Any]
    status: str  # hit | clear | skipped
    hits: List[Hit] = field(default_factory=list)
    hint: Optional[str] = None


@dataclass
class Report:
    capture: Capture
    db: Dict[str, Any]
    clients: List[str]
    results: List[RuleResult]

    def for_client(self, client: str) -> List[RuleResult]:
        return [r for r in self.results if r.rule["client"] == client]

    def verdict(self, client: str) -> str:
        """Worst severity hit for an app, or 'ok'."""
        worst = None
        for r in self.for_client(client):
            if r.status == "hit":
                sev = r.rule["severity"]
                if worst is None or RANK[sev] < RANK[worst]:
                    worst = sev
        return worst or "ok"

    @property
    def hits(self) -> List[RuleResult]:
        found = [r for r in self.results if r.status == "hit"]
        return sorted(found, key=lambda r: (RANK[r.rule["severity"]], self.clients.index(r.rule["client"])))

    @property
    def skipped(self) -> List[RuleResult]:
        return [r for r in self.results if r.status == "skipped"]

    def worst(self) -> Optional[str]:
        sevs = [r.rule["severity"] for r in self.hits]
        return min(sevs, key=lambda s: RANK[s]) if sevs else None


def evaluate(cap: Capture, db: Dict[str, Any], clients: Optional[List[str]] = None) -> Report:
    order = list(db["clients"])
    chosen = [c for c in order if clients is None or c in clients]
    results = []
    for rule in db["rules"]:
        if rule["client"] not in chosen:
            continue
        check = rule["check"]
        if (not cap.listed and check not in NO_TOOLS_NEEDED) or (
            not cap.server_name and check in NAME_DEPENDENT
        ):
            results.append(RuleResult(rule, "skipped"))
            continue
        hits = CHECKS[check](cap, rule.get("params", {}))
        if hits is None:
            results.append(RuleResult(rule, "skipped"))
        elif hits:
            results.append(RuleResult(rule, "hit", hits, _hint(rule, cap)))
        else:
            results.append(RuleResult(rule, "clear"))
    return Report(cap, db, chosen, results)


def _hint(rule: Dict[str, Any], cap: Capture) -> Optional[str]:
    names = [t.get("name", "") for t in cap.tools if isinstance(t.get("name"), str)]
    longest = max((len(n) for n in names), default=0)
    if rule["check"] == "combined_name_length":
        room = rule["params"]["max"] - longest
        if room > 0:
            return f"Your longest tool name is {longest} characters, so a server name of {room} characters or fewer fits."
        return f"Your longest tool name is {longest} characters, so no server name fits; the tool names must get shorter."
    if rule["check"] == "prefixed_name_length":
        overhead = len(rule["params"]["template"].format(server="", tool=""))
        room = rule["params"]["max"] - overhead - longest
        if room > 0:
            return f"Your longest tool name is {longest} characters, so a server name of {room} characters or fewer fits."
    if rule["check"] in ("gemini_truncated", "gemini_collision"):
        room = 63 - len("mcp__") - longest
        if room > 0:
            return f"Your longest tool name is {longest} characters, so a server name of {room} characters or fewer avoids the cut."
    return None
