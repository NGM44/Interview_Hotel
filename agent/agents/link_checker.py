"""Agent 6, link checker: checks what the web lane found: is the website alive, and where is it?

Knowledge-base restaurants were checked when the knowledge base was built. A web-found restaurant
is dropped only when its site is clearly gone or untrustworthy (domain gone, page gone, redirects
to another domain, which is how hijacked domains show up). Blocked or slow sites are kept: from a
script those are more often our requests being refused than a dead restaurant.

Each web find with an address is also located (agent/geo.py) and given its neighborhood, so the
scorer can rank one outside the requested neighborhood lower, and distance can count for it.

A web find with something confirmed but no phone or no website gets one more web search for its contact
details (find_contact). Code, not the model, takes a phone number, and only from a page about that
restaurant. (Eval brief_holiday_thin, run 20261211-172439: both runs ranked a web find with no phone and
no website, and the report still said "ask when you call".) checker drops a web find that still has
neither: nobody could confirm anything with it.
"""

import re
from concurrent.futures import ThreadPoolExecutor

from enrich import normalize  # kb/scripts/enrich.py
from select_seeds import check_website  # kb/scripts/select_seeds.py

from agent import web
from agent.agents.analyzer import own_website
from agent.geo import geocode, neighborhood_of
from agent.state import PlannerState
from agent.trace import traced

DROP = {"domain_gone", "broken_link", "redirected_offsite"}
MAX_CONTACT_LOOKUPS = 5  # one web search each; only web finds the checker would keep
PHONE = re.compile(r"(?<!\d)\(?(415|628)\)?[\s.\-]?(\d{3})[\s.\-]?(\d{4})(?!\d)")


def phones_in(text: str) -> list[str]:
    return sorted({f"({a}) {b}-{c}" for a, b, c in PHONE.findall(text)})


def contact_from_results(name: str, results: list[dict]) -> dict:
    """The phone and website for `name` from web search results, or {} for what isn't there.
    A phone counts only from a page about this restaurant: its title names it, or its text names it and
    holds just one San Francisco number (a list of places has many, and any one could be another's)."""
    want = normalize(name)
    out = {}
    for r in results:
        title, text = normalize(r.get("title") or ""), normalize(r.get("content") or "")
        phones = phones_in(r.get("content") or "")
        if "phone" not in out and phones and (want in title or (want in text and len(phones) == 1)):
            out["phone"], out["phone_source"] = phones[0], r["url"]
        if "website" not in out and own_website(name, r["url"], {"decisions": []}):
            out["website"] = r["url"]
    return out


def find_contact(c: dict, area: str, entry: dict) -> dict:
    try:
        results = web.search(f'"{c["name"]}" {area} San Francisco phone', entry, max_results=5)
    except Exception as e:
        entry["decisions"].append({"restaurant": c["name"], "contact_lookup_failed": str(e)[:120]})
        return {}
    return contact_from_results(c["name"], results)


def link_checker(state: PlannerState) -> dict:
    candidates = state.get("candidates", [])
    needs_contact = [c for c in candidates if c["origin"] == "web" and not (c["phone"] and c["website"])
                     and any(j["status"] == "match" for j in c["judgments"].values())][:MAX_CONTACT_LOOKUPS]
    with traced("link_checker", {"web_restaurants_missing_contact": [c["name"] for c in needs_contact],
                                 "web_restaurants_with_address": [c["name"] for c in candidates
                                                                  if c["origin"] == "web" and c.get("address")]}) as entry:
        if needs_contact and web.available():
            with ThreadPoolExecutor(max_workers=4) as pool:
                found = list(pool.map(lambda c: find_contact(c, c.get("address") or state["request"]["neighborhood"],
                                                             entry), needs_contact))
            for c, f in zip(needs_contact, found):
                added = {k: f[k] for k in ("phone", "website") if f.get(k) and not c[k]}
                c.update(added)
                if added.get("phone") and f["phone_source"] not in c["sources"]:
                    c["sources"] = [*c["sources"], f["phone_source"]]
                entry["decisions"].append({"restaurant": c["name"], "contact_found": added or "nothing",
                                           **({"phone_from": f["phone_source"]} if added.get("phone") else {})})
        elif needs_contact:
            entry["decisions"].append({"contact_lookup_skipped": web.unavailable_reason()})
        to_check = [c for c in candidates if c["origin"] == "web" and c["website"]]
        entry["input"]["web_restaurants_with_site"] = [c["name"] for c in to_check]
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
