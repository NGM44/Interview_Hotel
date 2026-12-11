"""Agent 2, knowledge-base search: the first lane, our own curated restaurants.

Calls kb/search.py. Restaurants the data rules out (an evidenced conflict) are excluded here with
their reason; unknowns are kept for the next agents to check. The dishes query_writer picked rank
restaurants whose menu has them first (keyword search over menus); they never exclude one.
"""

import search as kb  # kb/search.py

from agent.state import PlannerState
from agent.trace import traced

MAX_CANDIDATES = 8


def kb_search(state: PlannerState) -> dict:
    r = state["request"]
    dishes = (state.get("plan") or {}).get("dishes") or []
    with traced("kb_search", {"neighborhood": r.get("neighborhood"), "cuisines": r.get("cuisines"),
                              "budget": r.get("budget"), "diets": r.get("diets"),
                              "party_size": r.get("party_size"), "dishes": dishes}) as entry:
        out = kb.search(neighborhood=r.get("neighborhood"), cuisines=r.get("cuisines") or None,
                        max_price=r.get("budget"), diets=r.get("diets") or [], party_size=r.get("party_size"),
                        limit=MAX_CANDIDATES, dishes=dishes)
        entry["calls"].append({"type": "tool", "tool": "kb.search", "query": out["query"],
                               "matched": out["matched"], "fully_verified": out["fully_verified"],
                               "with_dish": out["with_dish"]})
        entry["decisions"] += [{"restaurant": x["record"]["name"], "dishes_on_menu": x["dishes"]}
                               for x in out["results"] if x["dishes"]]
        excluded = [{"name": e["name"], "stage": "kb_search", "reasons": e["reasons"], "website": e.get("website")}
                    for e in out["excluded"]]
        entry["decisions"] += [{"excluded": e["name"], "reasons": e["reasons"]} for e in excluded]
        entry["output"] = {"candidates": [x["record"]["name"] for x in out["results"]],
                           "matched": out["matched"], "fully_verified": out["fully_verified"]}
    notes = []
    if out["matched"] == 0:
        notes.append(f"The knowledge base has no restaurant in {r.get('neighborhood')} matching this request.")
    return {"kb_candidates": out["results"], "excluded": excluded, "notes": notes, "trace": [entry]}
