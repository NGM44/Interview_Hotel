"""Agent 7, checker: merges duplicates across lanes and enforces the hard requirements.

Duplicates (same website domain, or same name) are merged into the knowledge-base entry; a web
finding fills a requirement the knowledge base left unknown. Then any HARD requirement that is a
mismatch removes the restaurant, with the quoted reason. Hard unknowns are kept, flagged for the
person to confirm.
"""

from enrich import normalize  # kb/scripts/enrich.py
from select_seeds import host  # kb/scripts/select_seeds.py

from agent.state import PlannerState
from agent.trace import traced


GENERIC = {"pizza", "pizzeria", "taqueria", "cafe", "kitchen", "grill", "sushi", "curry", "ramen", "bakery",
           "deli", "bistro", "diner", "tacos", "burrito", "noodle", "noodles", "thai", "pho", "bar", "restaurant"}


def same_name(a: str, b: str) -> bool:
    """'Curry Up Now' and 'Curry Up Now Indian Restaurant & Catering' are the same place: one name
    starts with the other. The shorter name needs two words, or one distinctive word (5+ letters, not a
    generic word like 'pizza'). (Judge run 20261211-100620: excluded 'Shizen' came back from the web as
    'Shizen Vegan Sushi Bar & Izakaya' and was ranked for a group of 6.) Identical names always match."""
    a, b = sorted((normalize(a), normalize(b)), key=len)
    distinctive = len(a.split()) >= 2 or (len(a) >= 5 and a not in GENERIC)
    return a == b or (distinctive and b.startswith(a + " "))


def merge(into: dict, other: dict) -> None:
    for key, j in other["judgments"].items():
        if into["judgments"][key]["status"] == "unknown" and j["status"] != "unknown":
            into["judgments"][key] = {**j, "from": "web"}
    into["sources"] += [s for s in other["sources"] if s not in into["sources"]]


def checker(state: PlannerState) -> dict:
    hard = {r["key"] for r in state["requirements"] if r["hard"]}
    with traced("checker", {"candidates": len(state.get("candidates", [])), "hard_requirements": sorted(hard)}) as entry:
        merged: dict[str, dict] = {}
        for c in sorted(state.get("candidates", []), key=lambda c: c["origin"] != "kb"):  # KB entries first
            key = c["key"] if c["key"] in merged else next(
                (k for k, m in merged.items() if same_name(m["name"], c["name"])), None)
            if key:
                merge(merged[key], c)
                entry["decisions"].append({"merged": c["name"], "into": merged[key]["name"]})
            else:
                merged[c["key"]] = c

        # A restaurant excluded earlier for an evidenced conflict stays excluded if the web finds it again.
        # (Regression: San Ho Won, excluded for "cannot be prepared without gluten", came back from the
        # web lane as "SAN HO WON" and was ranked first.)
        earlier = [e for e in state.get("excluded", [])]
        kept, excluded = [], []
        for c in list(merged.values()):
            prior = next((e for e in earlier if same_name(e["name"], c["name"]) or
                          (e.get("website") and c["website"] and host(e["website"]) == host(c["website"]))), None)
            if prior:
                excluded.append({"name": c["name"], "stage": "checker",
                                 "reasons": [f"already excluded as {prior['name']}: {prior['reasons'][0]}"]})
                entry["decisions"].append({"excluded": c["name"], "reasons": excluded[-1]["reasons"]})
                del merged[c["key"]]
        for c in merged.values():
            # A web-only find with nothing confirmed has no reason to be recommended. (Run 20261210-172016
            # ranked "Mission District San Francisco Restaurant Menus", a page title, with every
            # requirement unknown.)
            if c["origin"] == "web" and not any(j["status"] == "match" for j in c["judgments"].values()):
                excluded.append({"name": c["name"], "stage": "checker",
                                 "reasons": ["found on the web, but no requirement confirmed"]})
                entry["decisions"].append({"excluded": c["name"], "reasons": excluded[-1]["reasons"]})
                continue
            conflicts = [f"{k}: {j['evidence']}" for k, j in c["judgments"].items() if k in hard and j["status"] == "mismatch"]
            if conflicts:
                excluded.append({"name": c["name"], "stage": "checker", "reasons": conflicts})
                entry["decisions"].append({"excluded": c["name"], "reasons": conflicts})
            else:
                c["to_confirm"] = [k for k, j in c["judgments"].items() if k in hard and j["status"] == "unknown"]
                kept.append(c)
        entry["output"] = {"kept": [c["name"] for c in kept], "excluded": [e["name"] for e in excluded]}
    return {"candidates": kept, "excluded": excluded, "trace": [entry]}
