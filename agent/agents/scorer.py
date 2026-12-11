"""Agent 8, scorer: ranks the restaurants with a deterministic, weighted score. No model involved.

Factors (each 0-100; None = not applicable and left out of the average):
  fit    requirements   average over ALL requirements; only matches earn their score. A mismatch
                        and an unknown both count 0, so thin evidence can never score high.
         nearby         100 within NEAR_KM of the starting point, falling to 0 at FAR_KM.
                        Unknown location counts 0; no starting point given = not applicable.
  trust  verified       100 knowledge base, enriched from the restaurant's own site;
                        80 knowledge base, from other web pages about it (no working site of its own);
                        60 knowledge base, OpenStreetMap data only; 30 found on the web with a
                        live website; 0 found on the web without a website.
overall = weighted average of the factors, times any penalties:
  outside the requested neighborhood x0.6 · location unknown x0.8 · no website x0.7 · no phone x0.85
A web find that is elsewhere or can't be reached is still shown, ranked lower, with the reason, rather
than dropped: it may still suit the group, but they should know. Weights can be changed per request
(`weights`), so the list can be re-ranked without searching again.

Only the best MAX_PICKS are passed on and shown: search studies find most clicks go to the top three
results, and a short list is easier to choose from. The trace still records the full ranking.
"""

import math

from agent.state import PlannerState
from agent.trace import traced

DEFAULT_WEIGHTS = {"requirements": 5, "nearby": 2, "verified": 2}
GROUPS = {"fit": ["requirements", "nearby"], "trust": ["verified"]}
NEAR_KM, FAR_KM = 0.5, 3.0
VERIFIED = {"website": 100, "web": 80, "osm_only": 60}
MAX_PICKS = 5
PENALTY = {"outside": 0.6, "unlocated": 0.8, "no_website": 0.7, "no_phone": 0.85}


def penalties(c: dict, neighborhood: str) -> list[dict]:
    out = []
    area = c.get("area")
    if area is None and c["origin"] == "web":
        out.append({"why": "location unknown", "factor": PENALTY["unlocated"]})
    elif area and area.lower() != neighborhood.lower():
        out.append({"why": f"outside {neighborhood} ({area})", "factor": PENALTY["outside"]})
    if not c.get("website"):
        out.append({"why": "no website", "factor": PENALTY["no_website"]})
    if not c.get("phone"):
        out.append({"why": "no phone", "factor": PENALTY["no_phone"]})
    return out


def km(lat1, lon1, lat2, lon2) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = math.sin((p2 - p1) / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lon2 - lon1) / 2) ** 2
    return 6371 * 2 * math.asin(math.sqrt(a))


def factors(c: dict, near: tuple | None) -> tuple[dict, float | None]:
    js = list(c["judgments"].values())
    requirements = round(sum(j["score"] for j in js if j["status"] == "match") / len(js)) if js else None
    distance = km(*near, c["lat"], c["lon"]) if near and c["lat"] is not None else None
    if not near:
        nearby = None
    elif distance is None:
        nearby = 0
    else:
        nearby = round(100 * max(0.0, min(1.0, (FAR_KM - distance) / (FAR_KM - NEAR_KM))))
    verified = VERIFIED.get(c["coverage"], 30 if c["website"] else 0)
    return {"requirements": requirements, "nearby": nearby, "verified": verified}, distance


def weighted(fs: dict, weights: dict, keys) -> int:
    pairs = [(weights.get(k, 0), fs[k]) for k in keys if fs.get(k) is not None and weights.get(k, 0) > 0]
    total = sum(w for w, _ in pairs)
    return round(sum(w * v for w, v in pairs) / total) if total else 0


def scorer(state: PlannerState) -> dict:
    r = state["request"]
    weights = {**DEFAULT_WEIGHTS, **(r.get("weights") or {})}
    near = (r["near_lat"], r["near_lon"]) if r.get("near_lat") is not None else None
    with traced("scorer", {"weights": weights, "near": near, "candidates": len(state.get("candidates", []))}) as entry:
        ranked = []
        for c in state.get("candidates", []):
            fs, distance = factors(c, near)
            pens = penalties(c, r.get("neighborhood") or "")
            overall = weighted(fs, weights, weights.keys())
            for p in pens:
                overall *= p["factor"]
            ranked.append({**c, "factors": fs, "distance_km": round(distance, 2) if distance is not None else None,
                           "fit": weighted(fs, weights, GROUPS["fit"]),
                           "trust": weighted(fs, weights, GROUPS["trust"]),
                           "penalties": pens, "overall": round(overall)})
        ranked.sort(key=lambda x: (-x["overall"], len(x["to_confirm"]), x["distance_km"] or 99))
        for i, x in enumerate(ranked, 1):
            x["rank"] = i
        entry["output"] = [{"rank": x["rank"], "name": x["name"], "overall": x["overall"], "fit": x["fit"],
                            "trust": x["trust"], "factors": x["factors"],
                            "penalties": [p["why"] for p in x["penalties"]]} for x in ranked]
        if len(ranked) > MAX_PICKS:
            entry["decisions"].append({"cut": [x["name"] for x in ranked[MAX_PICKS:]],
                                       "why": f"only the top {MAX_PICKS} are shown"})
    return {"ranked": ranked[:MAX_PICKS], "trace": [entry]}
