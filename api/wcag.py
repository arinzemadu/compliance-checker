"""WCAG criteria, regions, and turning axe-core results into a per-criterion report."""

import json
import re
from pathlib import Path

DATA = Path(__file__).parent / "data"
CRITERIA = json.loads((DATA / "wcag.json").read_text())
REGIONS = {r["id"]: r for r in json.loads((DATA / "regions.json").read_text())}

# axe-core rule tags for each WCAG version (A + AA).
AXE_TAGS = {
    "2.0": ["wcag2a", "wcag2aa"],
    "2.1": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"],
    "2.2": ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"],
}

_SC_TAG = re.compile(r"^wcag(\d)(\d)(\d{1,2})$")  # wcag143 -> 1.4.3, wcag1410 -> 1.4.10
IMPACTS = ["critical", "serious", "moderate", "minor"]
MAX_ELEMENTS = 15


def criteria_for(version: str) -> list[dict]:
    return [c for c in CRITERIA
            if c["since"] <= version and not (c.get("removed_in") and c["removed_in"] <= version)]


def rule_criteria(rule: dict) -> list[str]:
    out = []
    for tag in rule.get("tags", []):
        m = _SC_TAG.match(tag)
        if m:
            out.append(".".join(m.groups()))
    return out


def _issue(rule: dict, in_scope: set[str]) -> dict:
    nodes = rule.get("nodes") or []
    return {
        "rule": rule.get("id"),
        "impact": rule.get("impact"),
        "help": rule.get("help"),
        "description": rule.get("description"),
        "help_url": rule.get("helpUrl"),
        "criteria": [c for c in rule_criteria(rule) if c in in_scope],
        "count": len(nodes),
        "elements": [
            {
                "html": (n.get("html") or "")[:600],
                "target": " ".join(str(t) for t in (n.get("target") or [])),
                "summary": (n.get("failureSummary") or "")[:800],
            }
            for n in nodes[:MAX_ELEMENTS]
        ],
    }


def build_report(axe: dict, version: str) -> dict:
    criteria = criteria_for(version)
    in_scope = {c["id"] for c in criteria}

    by_status: dict[str, dict[str, list[str]]] = {"fail": {}, "review": {}, "pass": {}}
    for key, status in (("violations", "fail"), ("incomplete", "review"), ("passes", "pass")):
        for rule in axe.get(key) or []:
            for sc in rule_criteria(rule):
                by_status[status].setdefault(sc, []).append(rule["id"])

    rows = []
    for c in criteria:
        sc = c["id"]
        if sc in by_status["fail"]:
            status, rules = "fail", by_status["fail"][sc]
        elif sc in by_status["review"]:
            status, rules = "review", by_status["review"][sc]
        elif sc in by_status["pass"]:
            status, rules = "pass", by_status["pass"][sc]
        else:
            status, rules = "manual", []
        rows.append({**{k: c[k] for k in ("id", "name", "level")}, "status": status, "rules": sorted(set(rules))})

    issues = [_issue(r, in_scope) for r in axe.get("violations") or []]
    issues.sort(key=lambda i: (IMPACTS.index(i["impact"]) if i["impact"] in IMPACTS else 9, -i["count"]))
    review = [_issue(r, in_scope) for r in axe.get("incomplete") or []]

    counts = {s: sum(1 for r in rows if r["status"] == s) for s in ("fail", "review", "pass", "manual")}
    return {
        "summary": {
            "criteria": len(rows),
            **counts,
            "issues": len(issues),
            "elements": sum(i["count"] for i in issues),
            "by_impact": {lvl: sum(1 for i in issues if i["impact"] == lvl) for lvl in IMPACTS},
        },
        "criteria": rows,
        "issues": issues,
        "review": review,
    }
