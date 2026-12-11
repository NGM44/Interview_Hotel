"""Agent 9, writer: a short report, in the planner's voice, that helps the group choose.

The voice: a friendly local who has done the homework. Warm, direct, a little playful, never salesy.
It leads with a clear pick, says why in plain words, and is honest about what still needs a phone
call. It speaks only from what earlier agents confirmed: the model sees the top picks' confirmed
facts (with their quotes) and their open questions, nothing else.

Code checks every report before it reaches the screen: the recommended pick is one of the ranked
places, no ruled-out restaurant is named, nothing about where the facts came from is mentioned
(the user doesn't care, and "knowledge base" means nothing to them), no atmosphere or verdict words
the facts can't back ("vibe", "cozy", "safest", "cleanest"), and it stays short. A report
that breaks a rule gets one rewrite with the problems listed; if that fails too, a plain template
report is used and the trace says so.
"""

import re

from pydantic import BaseModel, Field

from enrich import normalize  # kb/scripts/enrich.py

from agent import llm
from agent.agents.scorer import MAX_PICKS
from agent.requirements import PlanRequest, holiday
from agent.state import PlannerState
from agent.trace import traced

TOP_N = MAX_PICKS
MAX_WORDS = 230          # the brief asks for about 200
# The LLM judge failed 18 of 22 reports on "faithful" (judge run 20261211-141604), nearly all for words
# like these: "a different vibe", "the safest bet", "the cleanest pick", "a more casual backup". No
# brief ever confirms a feel or a verdict, so they are invented. Allowed when the group asked for a style.
UNBACKED = re.compile(r"\b(vibes?|vibey|feels?(?! free)|feeling|atmosphere|ambiance|ambience|cozy|cosy|casual|"
                      r"lively|buzzy|intimate|upscale|laid back|no drama|safest|safe bet|cleanest|solid|"
                      r"bare bones|celebratory|festive)\b")
# Verdict words the ranking itself backs once softened: the first pick IS the best-ranked one. The model
# kept writing "cleanest" even when told not to (eval run 20261211-144940: 2 of 18 reports fell back to
# the template over that one word), so code swaps these instead of throwing a good report away.
SWAPS = {"cleanest": "best", "safest": "best", "safe bet": "good bet", "solid": "good"}
# A price comparison needs a price on both sides. (Judge run 20261211-152217: both failed reports offered "a
# lower listed price" backup next to a first pick with no listed price.)
COMPARES_PRICE = re.compile(r"\b(cheaper|cheapest|less expensive|lower (listed )?prices?|lower priced|pricier|"
                            r"more expensive|lower cost)\b")
SOURCE_WORDS = ("knowledge base", "database", "web search", "search result", "our data", "dataset",
                "agent", "the model", "scraped", "tavily", "openstreetmap", "vetted list")


class Report(BaseModel):
    headline: str = Field(description="One line, at most 10 words, that names the top pick.")
    top_pick: str = Field(description="The name of the restaurant you recommend first, exactly as given.")
    paragraphs: list[str] = Field(description="2 or 3 short paragraphs, about 200 words in total.")


VOICE = """You are the voice of a San Francisco dinner planner: a friendly local who has done the homework.
Write a short report (about 200 words) that helps a group choose between the places listed.

Voice: warm, direct, a little playful, never salesy. Talk to the group as "you". Short sentences.
At most one exclamation mark. No emojis, no bullet points, no headings inside the paragraphs.

Content:
- Open by recommending the first place listed (it is ranked best), with the one or two reasons that matter
  most for THIS group.
- Then compare: when would they pick the second or third option instead? Use only differences the facts
  show: closer, a lower listed price, a diet or dish confirmed at one place and not another, fewer things
  left to confirm. Never compare on anything else. Compare prices only between places whose price level is
  listed; a place with "price level: not listed" is neither cheaper nor pricier than anything.
- Every statement about a place must come from its "confirmed" list, its location, distance or price.
  Do not describe the food, the room, the mood or the service. No feel or atmosphere words ("vibe",
  "cozy", "casual", "lively", "feels like") and no verdict words the facts can't back ("safest",
  "cleanest", "solid", "no-drama"). Say plainly why a place fits instead.
- Be honest: anything listed under "still to confirm" must be framed as something to ask when they call,
  never as a fact. If a place has nothing to confirm, don't tell them to call about it.
- If the date is a holiday and opening is unconfirmed, tell them to call ahead.
- If an allergy is listed, remind them to tell the restaurant.
- Mention only the places listed below, by their exact names.
- Never mention where the information came from (no "knowledge base", "database", "web", "search",
  "sources", "our list", "data") and never mention scores or numbers out of 100."""


def _label(req: dict) -> str:
    return req["text"]


def brief(state: PlannerState) -> str:
    req = PlanRequest(**state["request"])
    reqs = {r["key"]: r for r in state.get("requirements", [])}
    lines = [f"Group: {req.party_size} people, {req.neighborhood}, San Francisco"]
    if req.date:
        lines.append(f"When: {req.date} {req.time or ''} {('(' + holiday(req) + ')') if holiday(req) else ''}".strip())
    lines.append(f"Allergies: {', '.join(req.allergies)}" if req.allergies else "Allergies: none (do not mention allergies)")
    lines.append("Must have: " + "; ".join(_label(r) for r in reqs.values() if r["hard"]) or "nothing specific")
    lines.append("\nThe places, best first:")
    top = state.get("ranked", [])[:TOP_N]
    # Code says which is closest: the model misread the distances and called the wrong place "the
    # closest" in 3 of 66 replayed reports (evals/replay.py writer).
    dists = [x["distance_km"] for x in top if x.get("distance_km") is not None]
    closest = min(dists) if len(dists) > 1 else None
    for x in top:
        confirmed = [f"{_label(reqs[k])} (\"{j['evidence'].strip(chr(34))[:110]}\")"
                     for k, j in x["judgments"].items() if j["status"] == "match" and k in reqs]
        open_q = [_label(reqs[k]) for k in x["to_confirm"] if k in reqs]
        # The neighborhood is a fact the writer may state. (Judge run 20261211-100154: "it sits right in the
        # Mission" failed faithfulness because the brief never said where each place is.)
        where = ", ".join(w for w in [f"in {x['area']}" if x.get("area") else "",
                                      f"{x['distance_km']:.1f} km from {req.near_label}"
                                      if x.get("distance_km") is not None and req.near_label else "",
                                      "the closest of these" if closest is not None and x.get("distance_km") == closest
                                      and req.near_label else ""] if w)
        lines.append(f"\n{x['rank']}. {x['name']}" + (f" — {where}" if where else ""))
        lines.append("   confirmed: " + ("; ".join(confirmed) or "nothing yet"))
        lines.append("   still to confirm: " + (", ".join(open_q) or "nothing"))
        lines.append(f"   price level: {x['price']}" if x.get("price") else "   price level: not listed")
        if x.get("penalties"):
            lines.append("   note: " + ", ".join(p["why"] for p in x["penalties"]))
    return "\n".join(lines)


def problems(report: Report, ranked: list[dict], excluded: list[dict], allergies: list[str] | None = None,
             style_asked: bool = False) -> list[str]:
    """Rules every report must pass before it is shown."""
    text = " ".join([report.headline, *report.paragraphs])
    norm = normalize(text)
    names = [x["name"] for x in ranked]
    found = []
    if normalize(report.top_pick) not in {normalize(n) for n in names}:
        found.append(f"top_pick '{report.top_pick}' is not one of the listed places")
    # The scorer's order is the decision; the report explains it. (Judge, eval run 20261211-144940: the report
    # led with Rosamunde while the screen ranked Señor Sisig first.)
    elif names and normalize(report.top_pick) != normalize(names[0]):
        found.append(f"top_pick is {report.top_pick}, but {names[0]} is ranked first: recommend it first")
    ranked_norm = {normalize(n) for n in names}
    for e in excluded:
        n = normalize(e["name"])
        if n and n not in ranked_norm and re.search(rf"\b{re.escape(n)}\b", norm):
            found.append(f"mentions {e['name']}, which was ruled out")
    for w in SOURCE_WORDS:
        if re.search(rf"\b{re.escape(w)}\b", norm):
            found.append(f"mentions where the information came from ('{w}')")
    # Run 20261211 (brief example): "Tell them about any allergy when you call" for a group with none.
    if allergies == [] and re.search(r"\ballerg", norm):
        found.append("mentions allergies, but the group listed none")
    if COMPARES_PRICE.search(norm):
        unpriced = [x["name"] for x in ranked if not x.get("price") and normalize(x["name"]) in norm]
        if unpriced:
            said = " ".join(f'"{t}"' for t in price_comparisons(report))
            found.append(f"compares prices, but {', '.join(unpriced)} has no listed price: remove {said}")
    if not style_asked:
        said = sorted({m.group(0) for m in UNBACKED.finditer(norm)})
        if said:
            found.append(f"claims a feel or verdict no fact backs ({', '.join(said)}); say why it fits instead")
    words = len(text.split())
    if words > MAX_WORDS:
        found.append(f"{words} words; keep it under {MAX_WORDS - 30}")
    if not report.paragraphs:
        found.append("no paragraphs")
    return found


def _sentences(text: str) -> list[str]:
    return [t for t in re.split(r"(?<=[.!?])\s+", text.strip()) if t]


def price_comparisons(report: Report) -> list[str]:
    return [t for para in report.paragraphs for t in _sentences(para) if COMPARES_PRICE.search(normalize(t))]


def drop_price_comparisons(report: Report) -> Report:
    """The last repair before the template: the model kept a price comparison through its rewrite
    (catering_is_not_seating, dish_birria_tacos replays), so code removes those sentences. Losing one
    sentence beats losing the report."""
    paras = [" ".join(t for t in _sentences(p) if not COMPARES_PRICE.search(normalize(t))) for p in report.paragraphs]
    return Report(headline=report.headline, top_pick=report.top_pick, paragraphs=[p for p in paras if p])


def soften(report: Report) -> tuple[Report, list[str]]:
    """Swap the verdict words in SWAPS for plain ones; returns the report and the words swapped."""
    swapped = []

    def fix(text: str) -> str:
        for word, plain in SWAPS.items():
            def sub(m):
                swapped.append(m.group(0).lower())
                return plain.capitalize() if m.group(0)[0].isupper() else plain
            text = re.sub(rf"\b{word}\b", sub, text, flags=re.IGNORECASE)
        return text

    out = Report(headline=fix(report.headline), top_pick=report.top_pick, paragraphs=[fix(p) for p in report.paragraphs])
    return out, sorted(set(swapped))


def template_report(state: PlannerState) -> Report:
    ranked = state.get("ranked", [])
    reqs = {r["key"]: r for r in state.get("requirements", [])}
    if not ranked:
        return Report(headline="Nothing fits every must this time", top_pick="",
                      paragraphs=["No place we found meets every must-have for your group. Try dropping one "
                                  "requirement, widening the budget, or picking another day, and search again."])
    top = ranked[0]
    good = [reqs[k]["text"] for k, j in top["judgments"].items() if j["status"] == "match" and k in reqs]
    ask = [reqs[k]["text"] for k in top["to_confirm"] if k in reqs]
    paras = [f"{top['name']} is the strongest fit: it {'; it '.join(good) if good else 'fits the most of what you asked for'}."]
    if ask:
        paras.append(f"Before you book, call and ask whether it {', and whether it '.join(ask)}.")
    if len(ranked) > 1:
        paras.append("Other good options: " + ", ".join(x["name"] for x in ranked[1:TOP_N]) + ".")
    return Report(headline=f"Our pick: {top['name']}", top_pick=top["name"], paragraphs=paras)


def writer(state: PlannerState) -> dict:
    ranked, excluded = state.get("ranked", []), state.get("excluded", [])
    notes = []
    with traced("writer", {"top": [x["name"] for x in ranked[:TOP_N]]}) as entry:
        if not ranked:
            report = template_report(state)
            entry["decisions"].append({"fallback": "nothing ranked: template report"})
        else:
            user = brief(state)
            allergies = state["request"].get("allergies") or []
            style = bool(state["request"].get("style"))
            def check(r: Report) -> tuple[Report, list[str]]:
                r, swapped = soften(r)
                if swapped:
                    entry["decisions"].append({"softened": swapped})
                return r, problems(r, ranked, excluded, allergies, style)

            try:
                report, issues = check(llm.call("writer", entry, VOICE, user, Report))
                if issues:
                    entry["decisions"].append({"rewrite": issues})
                    # The rewrite sees its own draft, so it fixes what broke instead of starting over.
                    draft = "\n\n".join([report.headline, *report.paragraphs])
                    report, issues = check(llm.call(
                        "writer", entry, VOICE, user + f"\n\nYour last draft:\n{draft}\n\nIt broke these rules: "
                        + "; ".join(issues) + ". Keep the draft and change only what breaks them.", Report))
                if issues and any(i.startswith("compares prices") for i in issues):
                    report, issues = check(drop_price_comparisons(report))
                    entry["decisions"].append({"dropped": "price comparison sentences"})
                if issues:
                    entry["decisions"].append({"fallback": f"template report used: {'; '.join(issues)}"})
                    report = template_report(state)
            except RuntimeError as e:
                entry["decisions"].append({"fallback": f"template report used: {e}"})
                notes.append("The writer's model failed, so a template report was used.")
                report = template_report(state)
        out = {**report.model_dump(), "words": len(" ".join([report.headline, *report.paragraphs]).split())}
        entry["output"] = out
    return {"report": out, "notes": notes, "trace": [entry]}
