"""Agent 6, link checker: checks what the web lane found: is the website alive, and where is it?

Knowledge-base restaurants were checked when the knowledge base was built. A web-found restaurant
is dropped only when its site is clearly gone or untrustworthy (domain gone, page gone, redirects
to another domain, which is how hijacked domains show up). Blocked or slow sites are kept: from a
script those are more often our requests being refused than a dead restaurant.

Each web find with an address is also located (agent/geo.py) and given its neighborhood, so the
scorer can rank one outside the requested neighborhood lower, and distance can count for it.
"""

from concurrent.futures import ThreadPoolExecutor

from select_seeds import check_website  # kb/scripts/select_seeds.py

from agent.geo import geocode, neighborhood_of
from agent.state import PlannerState
from agent.trace import traced

DROP = {"domain_gone", "broken_link", "redirected_offsite"}


def link_checker(state: PlannerState) -> dict:
    candidates = state.get("candidates", [])
    to_check = [c for c in candidates if c["origin"] == "web" and c["website"]]
    with traced("link_checker", {"web_restaurants_with_site": [c["name"] for c in to_check],
                                 "web_restaurants_with_address": [c["name"] for c in candidates
                                                                  if c["origin"] == "web" and c.get("address")]}) as entry:
        to_locate = [c for c in candidates if c["origin"] == "web" and c.get("address") and c["lat"] is None]
        with ThreadPoolExecutor(max_workers=6) as pool:
            checks = dict(zip([id(c) for c in to_check], pool.map(lambda c: check_website(c["website"]), to_check)))
            points = dict(zip([id(c) for c in to_locate], pool.map(lambda c: geocode(c["address"], entry), to_locate)))
        for c in candidates:
            if c["origin"] == "kb":
                c["area"] = state["request"]["neighborhood"]  # the knowledge-base search filtered on it
            elif points.get(id(c)):
                c["lat"], c["lon"] = points[id(c)]
                c["area"] = neighborhood_of(c["lat"], c["lon"]) or "outside San Francisco"
                entry["decisions"].append({"restaurant": c["name"], "located": c["area"]})
            else:
                c["area"] = None
        kept, excluded = [], []
        for c in candidates:
            check = checks.get(id(c))
            if check:
                entry["calls"].append({"type": "tool", "tool": "website_check", "url": c["website"],
                                       "status": check["status"]})
            if check and check["status"] in DROP:
                excluded.append({"name": c["name"], "stage": "link_checker", "reasons": [f"website {check['status']}"]})
            else:
                kept.append(c)
        entry["output"] = {"kept": len(kept), "dropped": [e["name"] for e in excluded],
                           "located": {c["name"]: c["area"] for c in kept if c["origin"] == "web"}}
    return {"candidates": kept, "excluded": excluded, "trace": [entry]}
