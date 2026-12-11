"""Does a quote say what a claim says? Code rules shared by the knowledge-base build and the agents.

Used twice: kb/scripts/enrich.py applies them to every extracted group and diet claim before it is
stored (a "good for groups: yes" resting on a catering line becomes unknown), and the analyzer
(agent/agents/analyzer.py, through agent/evidence.py) applies them to every match a model makes per request.

quote_found (kb/scripts/enrich.py) proves a quote is on the page; these rules check that it is about
the requirement. Each one comes from the LLM judge's verdicts (evals/judge.py): the same kinds of quotes
were rejected run after run, and the judge only reports them; it does not stop them. Judge run
20261211-141604, 585 claims: 35 of 65 party matches, 30 diet matches and 27 budget matches were weak or
unsupported, and the top party offender ("Catering ... at your next event!", Taqueria La Cumbre) was
shown in a top pick 21 times.

check(key, evidence, ...) returns None when the quote holds up, or the reason it doesn't. Then the
analyzer makes the match unknown, so a hard requirement goes to "confirm with the restaurant" and
is not stated as fact. Price words with no number ("affordable") stay a match with a capped score.
"""

import re

WORD_NUMBERS = "two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty"

# A quote that speaks about seating or booking a group. Catering, trays, events and "family style" don't.
# No closing \b after "groups": scraped labels run words together ("Perfect For:Big GroupsCasual Dinners").
PARTY_SEATING = re.compile(
    rf"\b(large|big) (part(y|ies)|group)"
    rf"|\bpart(y|ies) of (\d+|{WORD_NUMBERS})\b"
    rf"|\bgroups? of (\d+|{WORD_NUMBERS})\b"
    r"|\bprivate (dining|rooms?|events?|part(y|ies))\b"
    r"|\b(seats?|seating for|accommodates?|hosts?|sets) (up to )?\d+\b|\bup to \d+ (guests|people)\b"
    r"|\b(good|great|perfect|ideal) for:? ?(big |large )?groups"
    r"|\bbook (your|a|the) (\w+ )?(part(y|ies)|group|event)\b|\bvenue for\b"
    r"|\bgroups? (welcome|dining|reservations?|bookings?|menus?)\b"
    r"|\b(reservations?|book(ings?)?) for (large )?(groups|parties)\b"
    r"|\baccommodat\w* (large )?(groups|parties)|\bgroups? (up to|of up to) \d+|\bgroups? friendly"
    r"|\bgroups? (&|and) parties|\b(works well|suited|suitable) for [\w, ]{0,25}groups|\bcommunal tables?"
    r"|^\W*groups\W*$"   # a "Groups" label on its own, as listing sites show it
    r"|\bbanquet\b")
CATERING = re.compile(r"\b(cater\w*|trays?|serves \d+|feeds \d+|delivery|take ?out|to go)\b")

DIET_WORDS = {
    "vegan": r"\bvegan|plant[- ]based",                       # vegans, vegano, veganes
    "vegetarian": r"\bveg[ei]?t[ae]rian|\bveggie|\bvegan|plant[- ]based|meatless|\(v\b|\bv/|\(vg\)|\bveg\b",
    "gluten_free": r"\bgluten\b|\bgf\b|celiac|coeliac",
    "halal": r"\bhalal\b|zabiha",
}
DIET_TERM = r"(vegan|vegetarian|veggie|gluten[- ]free|gf|halal|plant[- ]based)"
# "v = vegan", "gf - gluten-free", "g=gluten free": a key to the menu's labels, not a dish.
LABEL = r"(v|vg|vgn|ve|gf|g|h|df)"
LEGEND = re.compile(rf"(?<![\w-]){LABEL}\s*[=:–-]\s*{DIET_TERM}\b|\b{DIET_TERM}\s*[=:–]\s*{LABEL}(?![\w-])")

BUDGET_CEILING = {"$": 15, "$$": 30, "$$$": 50, "$$$$": 10_000}  # mains, as in the analyzer's RULES
DOLLARS = re.compile(r"\$\s?(\d{1,3}(?:\.\d{2})?)|(?<![\d.$])(\d{1,3}\.\d{2})(?![\d])")  # "$14", "14.95"
LEVEL = re.compile(r"(?<![\w$])(\${1,4})(?![\s$]*\d)")
PRICE_WORDS = re.compile(r"\b(cheap|affordable|inexpensive|budget|low[- ]cost|reasonably priced|priced (really )?well|"
                         r"sensible prices|wallet|value)\b")
PRICE_WORD_CAP = 60


def _t(text: str) -> str:
    # Scraped quotes sometimes carry a literal backslash-n ("Price\\n\\n$$").
    return " ".join(text.lower().replace("\\n", " ").replace("’", "'").split())


def party(ev: str) -> str | None:
    t = _t(ev)
    if not PARTY_SEATING.search(t):
        if CATERING.search(t):
            return "catering or takeout says nothing about seating a group"
        return "the quote doesn't say they seat or book groups"
    return None


def diet(key: str, ev: str) -> str | None:
    d = key.removeprefix("diet_")
    t = _t(ev)
    if d in DIET_WORDS and not re.search(DIET_WORDS[d], t):
        return f"the quote doesn't mention {d.replace('_', '-')}"
    # Only a legend: remove it and see whether any diet word is left.
    if LEGEND.search(t) and not re.search(DIET_WORDS.get(d, DIET_TERM), LEGEND.sub(" ", t)):
        return "a menu legend only; it doesn't show a dish"
    return None


def budget(ev: str, wanted: str | None) -> tuple[str | None, int | None]:
    """(reason it fails, score cap). A dollar amount or a $-level is compared with the budget; price words
    alone ("affordable") keep the match with a capped score; no price at all is no evidence."""
    if not wanted:
        return None, None
    t = _t(ev)
    ceiling = BUDGET_CEILING[wanted]
    amounts = [float(a or b) for a, b in DOLLARS.findall(t) if float(a or b) <= 200]  # 500 is a currency or a total, not a main
    levels = LEVEL.findall(t)
    if amounts:
        if max(amounts) <= ceiling:
            return None, None
        return f"prices up to ${max(amounts):g} are above {wanted}", None
    if len(levels) == 1:  # "Price Range: $$"; "$ $ $$" is a rating widget, not one level
        return (None, None) if len(levels[0]) <= len(wanted) else (f"{levels[0]} is above {wanted}", None)
    if len(levels) > 1:
        return "the price symbols can't be read as one level", None
    if PRICE_WORDS.search(t):
        return None, PRICE_WORD_CAP
    return "the quote names no price", None


TIME = re.compile(r"(?<![\d:])(\d{1,2})(?::(\d{2}))?\s*(am|pm|a\.m\.|p\.m\.|a|p)?(?![\d])")


def times_in(text: str) -> set[int]:
    """Every clock time the text could mean, in minutes after midnight. "5pm" -> 17:00; "5:00" -> 5:00 and
    17:00 (no am/pm); "noon" and "midnight" too."""
    t = _t(text)
    out = set()
    if "noon" in t:
        out.add(720)
    if "midnight" in t:
        out.add(0)
    for h, m, ampm in TIME.findall(t):
        h, m = int(h), int(m or 0)
        if h > 24 or m > 59:
            continue
        if ampm.startswith("p"):
            out.add((h % 12 + 12) * 60 + m)
        elif ampm.startswith("a"):
            out.add((h % 12) * 60 + m)
        else:
            out |= {(h % 24) * 60 + m, ((h % 12) + 12) * 60 + m}
    return out


def hours_shown(ev: str, covering: tuple[int, int]) -> bool:
    """Does the quote itself show the opening range that covers the requested time? (Judge: Cha-Ya's
    "Weekend Lunch 12:00PM - 2:30PM" was quoted for 19:00; the dinner hours came from elsewhere.)"""
    shown = times_in(ev)
    a, b = covering
    return a % 1440 in shown and b % 1440 in shown


def check(key: str, ev: str, budget_wanted: str | None = None) -> tuple[str | None, int | None]:
    """(why the match fails, score cap). Opening hours are checked in the analyzer, which has the ranges."""
    if key == "party":
        return party(ev), None
    if key.startswith("diet_"):
        return diet(key, ev), None
    if key == "budget":
        return budget(ev, budget_wanted)
    return None, None
