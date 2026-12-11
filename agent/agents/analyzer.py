"""Agent 5, analyzer: judges every requirement for every candidate as match, mismatch or unknown.

Two model calls, one per lane (knowledge base, open web), run side by side. Rules, enforced in code
after the model answers:
- A match needs evidence. If the quote is really in the source it is "quoted"; if not, it is
  "inferred" and its score is capped at INFERRED_CAP. No evidence at all makes it unknown.
- A mismatch needs a quote showing the conflict; without one it becomes unknown. Absence of
  evidence is unknown, never mismatch.
- On a holiday, regular weekly hours do not prove the restaurant is open: "open" stays unknown
  unless the evidence mentions the holiday.
- A dish (dish_*) is a match only if the quote names that dish: every word of it, in one quote.
  'Beef Birria Quesadillas' is not birria tacos; that becomes unknown.
- The quote must be about the requirement (agent/evidence.py): a party match must speak of seating or
  booking a group (catering is not seating), a diet match must name the diet (a menu legend alone is
  not a dish), a budget match must carry a price within the budget, and an opening match must itself
  show the hours that cover the requested time, on a holiday too. Otherwise it becomes unknown.
If a lane's model call fails on every model, its restaurants keep all requirements unknown and the
notes say so; the pipeline continues.
"""

import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from typing import Literal

from enrich import normalize, quote_found  # kb/scripts/enrich.py
from pydantic import BaseModel, Field
from search import dish_in  # kb/search.py
from select_seeds import host  # kb/scripts/select_seeds.py

from agent import evidence, llm
from agent.requirements import PlanRequest, holiday, mentions_holiday
from agent.state import PlannerState
from agent.trace import traced

INFERRED_CAP = 75
RECORD_FIELDS = ("name", "cuisines", "description", "price_level", "service_style", "good_for_groups",
                 "takes_reservations", "dietary", "allergen_notes", "menu_highlights", "hours", "website")


class Judgment(BaseModel):
    key: str = Field(description="The requirement key, verbatim.")
    status: Literal["match", "mismatch", "unknown"]
    score: int = Field(description="0-100. 90-100: the source states it and you quote it. 60-89: inferred "
                                   "from a closely related stated fact. 0 for mismatch and unknown.")
    evidence: str = Field(description="For match/mismatch: an exact quote copied from the source. "
                                      "For unknown: what is missing.")
    source_url: str | None
    day_closed: bool | None = Field(description="Only for [open]: true if the source says it is closed on the "
                                                 "requested weekday, or its listed days leave that weekday out "
                                                 "(e.g. 'W-Sa' for a Tuesday). Null otherwise.")
    hours_on_day: list[str] = Field(description="Only for [open]: the opening ranges the source lists for the requested "
                                                "weekday, 24-hour 'HH:MM-HH:MM' (e.g. ['12:00-15:00', '17:00-21:30']). "
                                                "Empty if not stated or for other requirements.")


class KBVerdict(BaseModel):
    id: str
    judgments: list[Judgment]


class KBAnalysis(BaseModel):
    restaurants: list[KBVerdict]


class WebRestaurant(BaseModel):
    name: str
    website: str | None = Field(description="The restaurant's own website, only if a source gives it.")
    phone: str | None
    address: str | None
    in_area: bool = Field(description="True only if a source places it in or next to the requested neighborhood.")
    source_url: str = Field(description="The source this restaurant was found in.")
    judgments: list[Judgment]


class WebAnalysis(BaseModel):
    restaurants: list[WebRestaurant]


RULES = """Judge EVERY requirement for EVERY restaurant, using the requirement keys verbatim.
- match: the source states something that satisfies the requirement. Quote it exactly.
- mismatch: the source states something that conflicts (e.g. "maximum party of four" for a group of 8,
  "our dishes cannot be prepared without gluten"). Quote the conflict.
- unknown: the source does not say. Absence of evidence is ALWAYS unknown, never mismatch.
- Never infer from the cuisine or reputation (an Indian restaurant is not therefore halal).
- A policy for large parties (a gratuity for parties of 6+, "book your party", private dining) means
  the restaurant does take large parties: that is a match, not a mismatch.
- Evidence quotes must be copied word for word from the source text, not paraphrased.
- Price bands for budget: $ = mains under $15, $$ = $15-30, $$$ = $30-50, $$$$ = over $50.
- Opening: for [open], read the hours for the requested weekday into hours_on_day (or day_closed) and
  quote them; code compares them with the requested time. Quote the line with the hours that cover the
  requested time (the dinner hours for a dinner, not the lunch line). If the date is a holiday, regular
  weekly hours prove nothing either way: unknown, unless a source mentions that holiday; then put that
  holiday's hours in hours_on_day.
- Quote the words that state the requirement itself: for a group, seating or booking a group (catering,
  takeout and "events" are not seating); for a diet, a dish or statement that names the diet (a menu's
  label key such as "v = vegan" is not a dish); for budget, a price."""

KB_INSTRUCTIONS = ("You check restaurants from a curated knowledge base against a group's requirements. "
                   "Each restaurant comes with its knowledge-base record (facts already extracted from its own "
                   "website, with quotes) and possibly fresh pages from its own website.\n" + RULES)

WEB_INSTRUCTIONS = ("You read web search results and extract real San Francisco restaurants that could suit "
                    "a group. Skip pages that are not about specific restaurants. A list article counts only "
                    "for what it states about each named restaurant. Return at most 8 restaurants.\n" + RULES)


def requirements_block(reqs: list[dict], req: PlanRequest) -> str:
    lines = [f"- [{r['key']}] {r['text']}{' (hard)' if r['hard'] else ''}" for r in reqs]
    return (f"Group: {req.party_size} people, neighborhood {req.neighborhood}, holiday: {holiday(req) or 'none'}\n"
            "Requirements (use the key in brackets, e.g. party):\n" + "\n".join(lines))


TIME_RANGE = re.compile(r"(\d{1,2}):?(\d{2})?\s*-\s*(\d{1,2}):?(\d{2})?")


def _parse_ranges(ranges: list[str]) -> list[tuple[int, int]]:
    parsed = []
    for r in ranges:
        found = TIME_RANGE.search(r)
        if found:
            a = int(found[1]) * 60 + int(found[2] or 0)
            b = int(found[3]) * 60 + int(found[4] or 0)
            parsed.append((a, b + 1440 if b <= a else b))
    return parsed


def covering(ranges: list[str], hhmm: str) -> tuple[int, int] | None:
    """The 'HH:MM-HH:MM' range (in minutes) that contains HH:MM; overnight ranges (17:00-02:00) handled."""
    h, m = (int(x) for x in hhmm.split(":"))
    t = h * 60 + m
    return next(((a, b) for a, b in _parse_ranges(ranges) if a <= t < b or a <= t + 1440 < b), None)


def open_at(ranges: list[str], hhmm: str) -> bool | None:
    """Is HH:MM inside any 'HH:MM-HH:MM' range? None if no range parses."""
    if not _parse_ranges(ranges):
        return None
    return covering(ranges, hhmm) is not None


DAY_WORDS = {"monday": 0, "mon": 0, "mo": 0, "m": 0, "tuesday": 1, "tues": 1, "tue": 1, "tu": 1, "t": 1,
             "wednesday": 2, "weds": 2, "wed": 2, "we": 2, "w": 2, "thursday": 3, "thurs": 3, "thur": 3,
             "thu": 3, "th": 3, "friday": 4, "fri": 4, "fr": 4, "f": 4, "saturday": 5, "sat": 5, "sa": 5,
             "sunday": 6, "sun": 6, "su": 6}
_D = "|".join(sorted(DAY_WORDS, key=len, reverse=True))
DAY_RANGE = re.compile(rf"\b({_D})\s*(?:-|to|thru|through)\s*([a-z]+)\b")
DAY_SINGLE = re.compile(r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday|mon|tues|tue|wed|weds|thu|thur|thurs|fri|sat|sun)s?\b")
DAY_LISTED = re.compile(r",\s*(mo|tu|we|th|fr|sa|su)\b(?=\s*(?:\d|,|;|$))")  # OSM style "Mo-Th,Su 11:30"
DAY_BEFORE_TIME = re.compile(r"\b(mo|tu|we|th|fr|sa|su)\b(?=\s*\d)")         # "Su 11a-3p"
CLOSED_AFTER = re.compile(r"\s*[\[(:]?\s*closed")
CLOSED_BEFORE = re.compile(r"closed(\s+on)?\s*$")


def days_covered(text: str) -> set[int] | None:
    """Weekdays (0 = Monday) a quoted schedule says the restaurant is open, read in code:
    "W-Sa" -> {2,3,4,5}; "Mo-Th,Su" -> {0,1,2,3,6}; "M-T [closed] W-Sa ... Su" -> {2,3,4,5,6};
    "Closed Mondays" -> every day but Monday; "daily" -> all. None when the text names no days, or
    names them in a way we can't read safely (e.g. the typo "Monday-Friay"); then code does not decide."""
    t = " ".join(text.lower().replace("–", "-").replace("—", "-").split())
    if re.search(r"\b(daily|every day|7 days|seven days)\b", t):
        return set(range(7))
    open_days, closed_days = set(), set()
    taken = []  # spans already read as part of a range

    def add(days: set[int], a: int, b: int) -> None:
        closed = CLOSED_AFTER.match(t, b) or CLOSED_BEFORE.search(t[max(0, a - 12):a])
        (closed_days if closed else open_days).update(days)

    for m in DAY_RANGE.finditer(t):
        start, end = m.group(1), m.group(2)
        if end not in DAY_WORDS:
            return None
        a, b = DAY_WORDS[start], DAY_WORDS[end]
        add({d % 7 for d in range(a, b + 1 if b >= a else b + 8)}, m.start(), m.end())
        taken.append(m.span())
    for pattern in (DAY_SINGLE, DAY_LISTED, DAY_BEFORE_TIME):
        for m in pattern.finditer(t):
            if not any(a <= m.start(1) < b for a, b in taken):
                add({DAY_WORDS[m.group(1)]}, m.start(1), m.end())
    if not open_days and not closed_days:
        return None
    return (open_days or set(range(7))) - closed_days


def validate(j: dict, req_key: str, source: str, hol: str | None,
             req_time: str | None = None, req_date: str | None = None,
             budget: str | None = None) -> tuple[dict, str | None]:
    """Apply the evidence rules. Returns the checked judgment and, if it changed, why."""
    status, score, ev = j["status"], max(0, min(100, j["score"])), (j.get("evidence") or "").strip()
    out = {"status": status, "score": score, "evidence": ev, "source_url": j.get("source_url"), "basis": None}
    # The key spells the dish (requirements.dish_key). Regression: eval dish_birria_tacos, run
    # 20261211-124149, matched Loló's "Beef Birria Quesadillas" as birria tacos.
    if req_key.startswith("dish_") and status == "match" and not dish_in(ev, req_key.removeprefix("dish_").replace("_", " ")):
        return ({**out, "status": "unknown", "score": 0, "evidence": f"the quote does not name the dish ({ev[:80]})"},
                "dish match whose quote is another dish")
    # On a holiday, regular weekly hours settle nothing either way: only evidence that mentions the
    # holiday can make "open" a match or a mismatch. (Regression: a run marked every restaurant
    # "mismatch" on Christmas Day by quoting regular hours that include the requested time.)
    if req_key == "open" and hol and status != "unknown":
        if not mentions_holiday(ev, req_date, hol):
            return ({**out, "status": "unknown", "score": 0,
                     "evidence": f"regular hours don't say whether it opens on {hol}"},
                    f"holiday: {status} from regular hours")
        # Naming the holiday is not enough for a match: the quote must show it open at that time.
        # (Judge: "Friday December 25th" alone, and "Christmas Day hours aren't published", were matches.)
        if status == "match" and req_time:
            cov = covering(j.get("hours_on_day") or [], req_time)
            if not cov or not evidence.hours_shown(ev, cov):
                return ({**out, "status": "unknown", "score": 0,
                         "evidence": f"names {hol} but doesn't show it open at {req_time} ({ev[:80]})"},
                        "holiday match without hours covering the time")
    # Ordinary day: the model only reads the hours; code decides. (Regression: "W-Sa 12p-3pm | 5pm-9:30p"
    # was judged open on a Tuesday.)
    if req_key == "open" and not hol:
        weekday = date.fromisoformat(req_date).weekday() if req_date else None
        covered = days_covered(ev) if ev else None
        if j.get("day_closed") or (weekday is not None and covered is not None and weekday not in covered):
            decided, how = "mismatch", f"closed on {date.fromisoformat(req_date):%A}s" if req_date else "closed that weekday"
        elif req_time and open_at(j.get("hours_on_day") or [], req_time) is not None:
            inside = open_at(j["hours_on_day"], req_time)
            decided, how = ("match" if inside else "mismatch"), f"{req_time} vs {', '.join(j['hours_on_day'])}"
            # The quote must show the range that covers the time. (Judge: Cha-Ya was "open at 19:00" on
            # the quote "Weekend Lunch 12:00PM - 2:30PM"; the dinner hours were elsewhere on the page.)
            if inside and not evidence.hours_shown(ev, covering(j["hours_on_day"], req_time)):
                decided, how = "unknown", f"the quote doesn't show the hours at {req_time} ({ev[:80]})"
        elif not req_time and j.get("hours_on_day"):
            decided, how = "match", "open that weekday"
        else:
            decided, how = "unknown", "hours for that day not stated"
        why = f"computed: {how}" if decided != status else None
        if decided == "unknown":
            return {**out, "status": "unknown", "score": 0, "evidence": f"{how}"}, why
        status = decided
        out = {**out, "status": decided, "score": 95 if decided == "match" else 0}
        if decided == "mismatch":
            if ev and quote_found(ev, source):
                return {**out, "basis": "quoted", "evidence": f"{ev} ({how})"}, why
            return {**out, "status": "unknown", "evidence": f"closing hours not quoted from the source ({how})"}, \
                "computed mismatch without a quote"
    if status == "match":
        if not ev:
            return {**out, "status": "unknown", "score": 0, "evidence": "no evidence given"}, "match without evidence"
        not_about, cap = evidence.check(req_key, ev, budget)
        if not_about:
            return ({**out, "status": "unknown", "score": 0, "evidence": f"{not_about} ({ev[:80]})"},
                    f"quote not about the requirement: {not_about}")
        if cap:
            out["score"] = score = min(score, cap)
        if quote_found(ev, source):
            return {**out, "basis": "quoted"}, None
        return {**out, "basis": "inferred", "score": min(score, INFERRED_CAP)}, "quote not found in source"
    if status == "mismatch":
        if ev and quote_found(ev, source):
            return {**out, "score": 0, "basis": "quoted"}, None
        return {**out, "status": "unknown", "score": 0}, "mismatch without a quote from the source"
    return {**out, "score": 0}, None


def clean_key(key: str) -> str:
    """Models sometimes return the whole requirement line ('party: can seat... (hard)') as the key."""
    return re.split(r"[:\s]", key.strip().strip("[]").strip())[0].strip("[]")


def checked_judgments(raw: list[Judgment], reqs: list[dict], source: str, hol: str | None,
                      name: str, entry: dict, req_time: str | None = None, req_date: str | None = None,
                      budget: str | None = None) -> dict:
    by_key = {clean_key(j.key): j.model_dump() for j in raw}
    result = {}
    for r in reqs:
        j = by_key.get(r["key"]) or {"status": "unknown", "score": 0, "evidence": "not judged", "source_url": None}
        result[r["key"]], why = validate(j, r["key"], source, hol, req_time, req_date, budget)
        if why:
            entry["decisions"].append({"restaurant": name, "requirement": r["key"], "was": j["status"],
                                       "now": result[r["key"]]["status"], "why": why})
    return result


def analyze_kb(state, reqs, req, entry) -> tuple[list[dict], list[str]]:
    cands = state.get("kb_candidates", [])
    if not cands:
        return [], []
    site = state.get("site_sources", {})
    blocks, sources = [], {}
    for c in cands:
        rec = c["record"]
        subset = {k: rec[k] for k in RECORD_FIELDS}
        if c.get("dishes"):  # menu lines kb_search found for the requested dishes, to quote for [dish_*]
            subset["menu_matches"] = c["dishes"]
        pages = site.get(rec["id"], [])
        sources[rec["id"]] = normalize(json.dumps(subset, ensure_ascii=False) + " " + " ".join(p["content"] for p in pages))
        blocks.append(f"### id: {rec['id']}\nKnowledge-base record: {json.dumps(subset, ensure_ascii=False)}\n"
                      + "".join(f"Own-site page {p['url']}: {p['content']}\n" for p in pages))
    user = requirements_block(reqs, req) + "\n\nRestaurants:\n" + "\n".join(blocks)
    notes = []
    try:
        verdicts = {v.id: v.judgments for v in llm.call("analyzer", entry, KB_INSTRUCTIONS, user, KBAnalysis).restaurants}
    except RuntimeError:
        verdicts = {}
        notes.append("Checking the knowledge-base restaurants failed on every model, so their requirements are unverified.")
    out = []
    for c in cands:
        rec = c["record"]
        out.append({
            # A record from the web step may have no website: key it by name so checker can't merge it by "".
            "key": host(rec["website"]) if rec["website"] else "name:" + normalize(rec["name"]),
            "origin": "kb", "id": rec["id"], "name": rec["name"],
            "website": rec["website"], "phone": rec["phone"], "address": rec["address"],
            "lat": rec["lat"], "lon": rec["lon"], "coverage": rec["coverage"],
            # The writer may compare prices only when it is told them (judge: "Pancho Villa is cheaper").
            "price": rec["price_level"]["value"] if rec["price_level"]["value"] in PRICE_RANK else None,
            "sources": [s["url"] for s in rec["sources"]] + [p["url"] for p in site.get(rec["id"], [])],
            "judgments": checked_judgments(verdicts.get(rec["id"], []), reqs, sources[rec["id"]], holiday(req),
                                           rec["name"], entry, req.time, req.date, req.budget),
        })
        computed_budget(out[-1], rec, req, entry)
        diet_by_level(out[-1], rec, entry)
    return out, notes


PRICE_RANK = {"$": 1, "$$": 2, "$$$": 3, "$$$$": 4}
DIET_LEVEL_SCORE = {"dedicated": 100, "many_options": 90, "some_options": 70}


def diet_by_level(c: dict, rec: dict, entry: dict) -> None:
    """A fully vegan restaurant meets a vegan group better than a taqueria with two vegan dishes.
    For a matched diet, the score comes from the knowledge base's evidenced level. (Eval
    small_group_vegan, run 20261210-170556: five places tied at 99, the vegan restaurants among them.)"""
    for key, j in c["judgments"].items():
        level = rec["dietary"].get(key.removeprefix("diet_"), {}).get("level") if key.startswith("diet_") else None
        if j["status"] == "match" and level in DIET_LEVEL_SCORE:
            if j["score"] != DIET_LEVEL_SCORE[level]:
                entry["decisions"].append({"restaurant": rec["name"], "requirement": key,
                                           "score": f"{j['score']} -> {DIET_LEVEL_SCORE[level]} (KB level {level})"})
            j["score"] = DIET_LEVEL_SCORE[level]


def computed_budget(c: dict, rec: dict, req: PlanRequest, entry: dict) -> None:
    """The knowledge base already computed a price level from the whole menu: use it rather than a
    model's reading, which once excluded a $$ restaurant over a single $53 dish."""
    level, basis = rec["price_level"]["value"], rec["price_level"]["basis"]
    if not req.budget or level not in PRICE_RANK:
        return
    ok = PRICE_RANK[level] <= PRICE_RANK[req.budget]
    before = c["judgments"]["budget"]["status"]
    c["judgments"]["budget"] = {"status": "match" if ok else "mismatch", "score": 95 if ok else 0,
                                "evidence": f"price level {level} ({basis})", "source_url": rec["website"],
                                "basis": "computed"}
    if before != c["judgments"]["budget"]["status"]:
        entry["decisions"].append({"restaurant": rec["name"], "requirement": "budget", "was": before,
                                   "now": c["judgments"]["budget"]["status"], "why": "computed from the KB price level"})


def own_website(name: str, website: str | None, entry: dict) -> str | None:
    """A web-found website counts only if its domain carries part of the restaurant's name.
    Otherwise it is usually the article the restaurant was mentioned in, not the restaurant's site."""
    if not website:
        return None
    domain = host(website).replace("-", "")
    tokens = [t for t in normalize(name).split() if len(t) >= 4]
    if any(t in domain for t in tokens) or normalize(name).replace(" ", "") in domain:
        return website
    entry["decisions"].append({"restaurant": name, "website_rejected": website,
                               "why": "domain does not match the restaurant's name"})
    return None


def analyze_web(state, reqs, req, entry) -> tuple[list[dict], list[str]]:
    pages = state.get("web_sources", [])
    if not pages:
        return [], []
    user = (requirements_block(reqs, req) + "\n\nSearch results:\n"
            + "\n".join(f"### {p['url']}\nTitle: {p['title']}\n{p['content']}" for p in pages))
    try:
        found = llm.call("analyzer", entry, WEB_INSTRUCTIONS, user, WebAnalysis).restaurants
    except RuntimeError:
        return [], ["Reading the web search results failed on every model, so no web-only restaurants are included."]
    by_url = {p["url"]: p["content"] for p in pages}
    all_text = " ".join(by_url.values())
    out = []
    for w in found:
        if not w.in_area:
            entry["decisions"].append({"restaurant": w.name, "dropped": "not placed in the requested area"})
            continue
        source = normalize(by_url.get(w.source_url, all_text))
        website = own_website(w.name, w.website, entry)
        out.append({
            "key": host(website) if website else "name:" + normalize(w.name), "origin": "web", "id": None,
            "name": w.name, "website": website, "phone": w.phone, "address": w.address,
            "lat": None, "lon": None, "coverage": "web_only", "sources": [w.source_url],
            "judgments": checked_judgments(w.judgments, reqs, source, holiday(req), w.name, entry, req.time,
                                           req.date, req.budget),
        })
    return out, []


def analyzer(state: PlannerState) -> dict:
    req = PlanRequest(**state["request"])
    reqs = state["requirements"]
    with traced("analyzer", {"kb_candidates": len(state.get("kb_candidates", [])),
                             "web_pages": len(state.get("web_sources", []))}) as entry:
        with ThreadPoolExecutor(max_workers=2) as pool:
            kb_future = pool.submit(analyze_kb, state, reqs, req, entry)
            web_future = pool.submit(analyze_web, state, reqs, req, entry)
            (kb_out, kb_notes), (web_out, web_notes) = kb_future.result(), web_future.result()
        candidates = kb_out + web_out
        entry["output"] = {c["name"]: {k: j["status"] for k, j in c["judgments"].items()} for c in candidates}
    return {"candidates": candidates, "notes": kb_notes + web_notes, "trace": [entry]}
