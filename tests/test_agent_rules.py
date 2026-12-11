"""Regression tests for the agents' code-enforced rules. Every failure found in a real run gets a test here."""

import agent  # noqa: F401  (makes kb/ importable)
from agent.agents.analyzer import clean_key, computed_budget, own_website, validate
from agent.requirements import PlanRequest
from agent.agents.checker import same_name
from agent.agents.scorer import factors
from enrich import normalize

HOURS_PAGE = normalize("Hours: Friday 11:30 AM - 11:00 PM. Closed on Christmas Day. Large Party & Private Dining")


def judgment(status, evidence, score=95):
    return {"status": status, "score": score, "evidence": evidence, "source_url": None}


# Run 20261210-121552: every restaurant was excluded on Christmas Day because regular hours were called a mismatch.
def test_holiday_regular_hours_mismatch_becomes_unknown():
    out, why = validate(judgment("mismatch", "Friday 11:30 AM - 11:00 PM", 0), "open", HOURS_PAGE, "Christmas Day")
    assert out["status"] == "unknown" and why


def test_holiday_regular_hours_match_becomes_unknown():
    out, _ = validate(judgment("match", "Friday 11:30 AM - 11:00 PM"), "open", HOURS_PAGE, "Christmas Day")
    assert out["status"] == "unknown"


def test_holiday_quote_that_names_the_holiday_stands():
    out, _ = validate(judgment("mismatch", "Closed on Christmas Day", 0), "open", HOURS_PAGE, "Christmas Day")
    assert out["status"] == "mismatch"


def test_regular_day_hours_match_stands():
    j = {**judgment("match", "Friday 11:30 AM - 11:00 PM"), "hours_on_day": ["11:30-23:00"], "day_closed": None}
    out, _ = validate(j, "open", HOURS_PAGE, None, "19:00")
    assert out["status"] == "match" and out["basis"] == "quoted"


# Eval closed_day, run 20261210-170229: "W-Sa 12p-3pm | 5pm-9:30p" was judged open on a Tuesday.
PRUBECHU = normalize("Hours W-Sa 12p-3pm | 5pm-9:30p")


def test_closed_weekday_is_mismatch_even_if_model_says_match():
    j = {**judgment("match", "W-Sa 12p-3pm | 5pm-9:30p"), "hours_on_day": [], "day_closed": True}
    out, _ = validate(j, "open", PRUBECHU, None, "21:30")
    assert out["status"] == "mismatch"


def test_time_outside_hours_is_mismatch():
    j = {**judgment("match", "W-Sa 12p-3pm | 5pm-9:30p"), "hours_on_day": ["12:00-15:00", "17:00-21:30"], "day_closed": None}
    assert validate(j, "open", PRUBECHU, None, "21:30")[0]["status"] == "mismatch"  # closes at 21:30
    assert validate(j, "open", PRUBECHU, None, "19:00")[0]["status"] == "match"


def test_overnight_hours():
    from agent.agents.analyzer import open_at
    assert open_at(["11:00-02:00"], "01:00") and open_at(["11:00-02:00"], "23:00")
    assert not open_at(["11:00-02:00"], "03:00")


def test_no_hours_for_the_day_is_unknown():
    j = {**judgment("match", "Open daily"), "hours_on_day": [], "day_closed": None}
    assert validate(j, "open", HOURS_PAGE, None, "19:00")[0]["status"] == "unknown"


def test_match_with_quote_not_on_page_is_capped_as_inferred():
    out, _ = validate(judgment("match", "Seats up to 20 guests", 95), "party", HOURS_PAGE, None)
    assert out["status"] == "match" and out["basis"] == "inferred" and out["score"] <= 75


def test_mismatch_without_quote_is_unknown():
    out, _ = validate(judgment("mismatch", "no halal mentioned", 0), "diet_halal", HOURS_PAGE, None)
    assert out["status"] == "unknown"


# Run 20261210-121450: web-found restaurants got the article's URL as their website.
def test_article_url_is_not_the_restaurant_website():
    e = {"decisions": []}
    assert own_website("Mission Curry House", "https://glufind.com/gluten-free-restaurants/sf", e) is None
    assert own_website("Pica Pica Arepa Kitchen", "https://www.picapica.com", e) == "https://www.picapica.com"


# Run 20261210-121552: the knowledge base's Curry Up Now and the web's longer name were listed twice.
def test_same_restaurant_with_longer_name_is_merged():
    assert same_name("Curry Up Now", "Curry Up Now Indian Restaurant & Catering")
    assert not same_name("Curry Up Now", "Curry House")
    assert not same_name("Bao", "Bao Bei")  # one-word names are too risky to merge by prefix
    assert same_name("Prubechu", "Prubechu")  # run 20261210-121742: identical one-word names were not merged


# Run 20261210-121742: the web lane returned whole requirement lines as keys, so nothing was judged.
def test_requirement_key_is_cleaned():
    assert clean_key("party: can seat a group of 8 together (hard)") == "party"
    assert clean_key("[diet_halal] has halal options") == "diet_halal"
    assert clean_key("open") == "open"


# Run 20261210-121742: a $$ restaurant was excluded over one $53 dish.
def test_budget_uses_the_computed_price_level():
    c = {"judgments": {"budget": {"status": "mismatch", "score": 0, "evidence": "TROUT 53.04"}}}
    rec = {"name": "Prubechu", "website": "x", "price_level": {"value": "$$", "basis": "median of 20 prices"}}
    computed_budget(c, rec, PlanRequest(party_size=8, budget="$$"), {"decisions": []})
    assert c["judgments"]["budget"]["status"] == "match"


def test_unknown_and_mismatch_earn_nothing():
    c = {"judgments": {"a": {"status": "match", "score": 90}, "b": {"status": "unknown", "score": 0},
                       "c": {"status": "mismatch", "score": 0}},
         "lat": None, "lon": None, "coverage": "website", "website": "x"}
    fs, _ = factors(c, None)
    assert fs["requirements"] == 30 and fs["nearby"] is None


# Eval gluten_free_korean, run 20261210-170229: San Ho Won, excluded by kb_search, came back from the
# web lane as "SAN HO WON" and was ranked first.
def test_web_copy_of_an_excluded_restaurant_stays_excluded():
    from agent.agents.checker import checker
    unknown = {"status": "unknown", "score": 0, "evidence": "", "source_url": None}
    web_copy = {"key": "name:san ho won", "origin": "web", "name": "SAN HO WON", "website": None, "sources": [],
                "judgments": {"diet_gluten_free": unknown}, "lat": None, "lon": None, "coverage": "web_only"}
    state = {"requirements": [{"key": "diet_gluten_free", "text": "", "hard": True}], "candidates": [web_copy],
             "excluded": [{"name": "San Ho Won", "stage": "kb_search", "website": "https://www.sanhowon.com/",
                           "reasons": ["gluten_free: none"]}]}
    out = checker(state)
    assert out["candidates"] == [] and out["excluded"][0]["name"] == "SAN HO WON"


# Run 20261210-170556: the grader failed Apna Chulha's real Christmas hours; the analyzer accepted
# them only because the page said "Happy Holidays".
def test_holiday_evidence_must_name_the_holiday_or_date():
    from agent.requirements import mentions_holiday
    assert mentions_holiday("Friday December 25th Happy Holidays! 11:00 AM - 11:00 PM", "2026-12-25", "Christmas Day")
    assert mentions_holiday("Closed on Christmas Day", "2026-12-25", "Christmas Day")
    assert mentions_holiday("Open 12/25 for dinner", "2026-12-25", "Christmas Day")
    assert not mentions_holiday("Holiday Parties: the perfect venue for your Holiday Party!", "2026-12-25", "Christmas Day")
    assert not mentions_holiday("Dec 2 special menu", "2026-12-25", "Christmas Day")


# Run 20261210-170556: a fully vegan restaurant tied with places offering a few vegan dishes.
def test_diet_score_follows_the_evidenced_level():
    from agent.agents.analyzer import diet_by_level
    c = {"judgments": {"diet_vegan": {"status": "match", "score": 95}}}
    diet_by_level(c, {"name": "Shizen", "dietary": {"vegan": {"level": "dedicated"}}}, {"decisions": []})
    assert c["judgments"]["diet_vegan"]["score"] == 100
    c = {"judgments": {"diet_vegan": {"status": "match", "score": 95}}}
    diet_by_level(c, {"name": "Taqueria", "dietary": {"vegan": {"level": "some_options"}}}, {"decisions": []})
    assert c["judgments"]["diet_vegan"]["score"] == 70


# Run 20261210-171055: Prubechu ("W-Sa") was excluded on a Tuesday only because 21:30 is its closing
# time; the model still gave it Tuesday hours. Code now reads the days.
def test_days_covered():
    from agent.agents.analyzer import days_covered
    assert days_covered("W-Sa 12p-3pm | 5pm-9:30p") == {2, 3, 4, 5}
    assert days_covered("Mo-Th,Su 11:30-22:00; Fr-Sa 11:30-23:00") == set(range(7))
    assert days_covered("We are open daily 5-10pm") == set(range(7))
    assert days_covered("Friday: 11 AM-3 PM | 5-11 PM") == {4}
    assert days_covered("Saturday-Sunday 3pm to 10 pm Monday-Friay 4pm to 10pm") is None  # typo: don't decide
    assert days_covered("Open 5pm to 10pm") is None
    # Eval closed_day_early, run 20261210-171534: Prubechu's real schedule.
    assert days_covered("M-T [closed] W-Sa 12p-3pm | 5pm-9:30p Su 11a-3p") == {2, 3, 4, 5, 6}
    assert days_covered("Closed Mondays. Tue-Sun 5-10pm") == {1, 2, 3, 4, 5, 6}
    assert days_covered("Closed on Mondays") == {1, 2, 3, 4, 5, 6}


def test_tuesday_is_closed_for_a_wednesday_to_saturday_place():
    j = {**judgment("match", "W-Sa 12p-3pm | 5pm-9:30p"), "hours_on_day": ["17:00-21:30"], "day_closed": False}
    out, _ = validate(j, "open", PRUBECHU, None, "19:00", "2026-12-15")  # a Tuesday
    assert out["status"] == "mismatch" and "Tuesday" in out["evidence"]
    out, _ = validate(j, "open", PRUBECHU, None, "19:00", "2026-12-16")  # a Wednesday
    assert out["status"] == "match"


# Run 20261210-172016: a web page title with every requirement unknown was ranked.
def test_web_find_with_nothing_confirmed_is_not_ranked():
    from agent.agents.checker import checker
    unknown = {"status": "unknown", "score": 0, "evidence": "", "source_url": None}
    page = {"key": "name:menus", "origin": "web", "name": "Mission District San Francisco Restaurant Menus",
            "website": None, "sources": [], "judgments": {"party": unknown}, "lat": None, "lon": None,
            "coverage": "web_only"}
    out = checker({"requirements": [{"key": "party", "text": "", "hard": True}], "candidates": [page], "excluded": []})
    assert out["candidates"] == [] and "no requirement confirmed" in out["excluded"][0]["reasons"][0]


# Run 20261211-013644: "The Bite", 996 Mission St (South of Market), no website or phone, was ranked
# as if it were in the Mission. It stays in the list, with a smaller score and the reasons.
def test_neighborhood_lookup():
    from agent.geo import neighborhood_of
    assert neighborhood_of(37.781074, -122.408681) == "South of Market"  # 996 Mission St
    assert neighborhood_of(37.761410, -122.419391) == "Mission"          # 2224 Mission St
    assert neighborhood_of(37.80, -122.60) is None                       # in the Pacific


def test_elsewhere_and_unreachable_picks_score_lower():
    from agent.agents.scorer import scorer
    match = {"status": "match", "score": 95}
    base = {"origin": "web", "judgments": {"diet_halal": match}, "coverage": "web_only", "to_confirm": [],
            "lat": 37.7614, "lon": -122.4194, "sources": []}
    inside = {**base, "key": "a", "name": "A", "area": "Mission", "website": "https://a.com", "phone": "+1 415"}
    outside = {**inside, "key": "b", "name": "B", "area": "South of Market"}
    bare = {**outside, "key": "c", "name": "C", "website": None, "phone": None}
    req = {"neighborhood": "Mission", "near_lat": 37.765, "near_lon": -122.4194}
    ranked = scorer({"request": req, "candidates": [bare, outside, inside]})["ranked"]
    assert [x["name"] for x in ranked] == ["A", "B", "C"]
    assert ranked[0]["penalties"] == []
    assert [p["why"] for p in ranked[2]["penalties"]] == ["outside Mission (South of Market)", "no website", "no phone"]
    assert ranked[2]["overall"] < ranked[1]["overall"] < ranked[0]["overall"]
    assert ranked[1]["overall"] == round(ranked[0]["overall"] * 0.6)  # same facts, only the area differs


def test_only_the_top_five_are_shown():
    from agent.agents.scorer import MAX_PICKS, scorer
    base = {"origin": "kb", "coverage": "website", "to_confirm": [], "lat": 37.7614, "lon": -122.4194,
            "sources": [], "area": "Mission", "website": "https://x.com", "phone": "+1 415"}
    cands = [{**base, "key": str(i), "name": f"R{i}", "judgments": {"diet_halal": {"status": "match", "score": 20 + 10 * i}}}
             for i in range(8)]
    out = scorer({"request": {"neighborhood": "Mission"}, "candidates": cands})
    assert MAX_PICKS == 5
    assert [x["name"] for x in out["ranked"]] == ["R7", "R6", "R5", "R4", "R3"]
    assert out["trace"][0]["decisions"][-1]["cut"] == ["R2", "R1", "R0"]


# The writer's report is checked in code before the user sees it.
def _report(**kw):
    from agent.agents.writer import Report
    return Report(**{"headline": "Go with Prubechu", "top_pick": "Prubechu",
                     "paragraphs": ["Prubechu takes large parties. Call to ask about halal."], **kw})


def test_report_rules():
    from agent.agents.writer import problems
    ranked = [{"name": "Prubechu"}, {"name": "Taqueria La Cumbre"}]
    excluded = [{"name": "Shizen"}]
    assert problems(_report(), ranked, excluded) == []
    assert problems(_report(top_pick="Shizen"), ranked, excluded)                       # not a ranked place
    assert problems(_report(top_pick="Taqueria La Cumbre"), ranked, excluded)           # not the first-ranked place
    assert problems(_report(paragraphs=["Skip Shizen, it seats four."]), ranked, excluded)  # ruled-out place named
    assert problems(_report(paragraphs=["Our knowledge base says it is great."]), ranked, excluded)  # source talk
    assert problems(_report(paragraphs=["word " * 300]), ranked, excluded)               # too long
    allergy = _report(paragraphs=["Prubechu fits. Tell them about any allergy when you call."])
    assert problems(allergy, ranked, excluded, allergies=[])                             # none were listed
    assert problems(allergy, ranked, excluded, allergies=["peanuts"]) == []


def test_template_report_when_nothing_fits():
    from agent.agents.writer import template_report
    r = template_report({"ranked": [], "requirements": []})
    assert r.top_pick == "" and r.paragraphs


# The eval judge's plumbing (no model calls): claims are deduplicated across runs, computed budget claims
# are skipped, and judge-human agreement is counted only on labelled rows.
def test_judge_collects_each_claim_once():
    from pathlib import Path
    from agent import ROOT
    from evals.judge import collect_claims
    j = {"status": "match", "score": 95, "evidence": "\"Large Party & Private Dining\"", "source_url": None, "basis": "quoted"}
    run = {"request": {"party_size": 8}, "requirements": [{"key": "party", "text": "seat 8", "hard": True},
                                                         {"key": "budget", "text": "$$", "hard": True}],
           "ranked": [{"name": "Prubechu", "rank": 1, "judgments": {
               "party": j, "budget": {**j, "basis": "computed"}}}]}
    claims = collect_claims([(ROOT / "traces/a.json", run), (ROOT / "traces/b.json", run)])
    assert len(claims) == 1
    (c,) = claims.values()
    assert c["requirement_key"] == "party" and len(c["seen_in"]) == 2 and c["shown_top"] == 2


def test_judge_agreement_counts_only_labelled_rows():
    from evals.judge import agreement
    rows = [{"human_verdict": "supports", "judge_verdict": "supports"},
            {"human_verdict": "weak", "judge_verdict": "supports"},
            {"human_verdict": "", "judge_verdict": "weak"}]
    a = agreement(rows)
    assert a["labelled"] == 2 and a["agree"] == 1 and a["disagreements"] == {"human weak / judge supports": 1}


# Judge run 20261211-100427: the judge, not told which dates are holidays, called a Saturday one.
def test_judge_is_told_whether_a_date_is_a_holiday():
    from evals.judge import holiday_line
    assert holiday_line("open on Friday 2026-12-25 at 19:00 (Christmas Day)") == " · public holiday: Christmas Day"
    assert holiday_line("open on Saturday 2026-12-12 at 19:00") == " · public holiday: no, an ordinary day"
    assert holiday_line("has vegan options") == ""


# Judge run 20261211-100620: excluded "Shizen" was ranked as "Shizen Vegan Sushi Bar & Izakaya", and
# Shizen was listed twice for a small group. A distinctive one-word name now matches its longer form.
def test_one_word_names_merge_when_distinctive():
    from agent.agents.checker import same_name
    assert same_name("Shizen", "Shizen Vegan Sushi Bar & Izakaya")
    assert same_name("Prubechu", "Prubechu Restaurant")
    assert not same_name("Pizza", "Pizza Hut")          # generic word
    assert not same_name("Yamo", "Yamo Thai Kitchen")   # too short to be sure
    assert not same_name("Shizen", "Shizenji Temple")   # a different word


def test_oe_review_digest_keeps_model_answers_and_drops_search_results():
    from agent.oe_review import PROMPT_CHARS, digest
    trace = {"run_id": "20261211-000000-000", "tag": "OE",
             "request": {"party_size": 4, "neighborhood": "Mission", "cuisines": ["thai"]},
             "requirements": [{"key": "party", "text": "can seat 4", "hard": True}],
             "ranked": [{"rank": 1, "name": "A", "origin": "kb", "overall": 90, "to_confirm": [],
                         "penalties": [], "judgments": {"party": {"status": "match", "evidence": "x"}}}],
             "trace": [{"agent": "analyzer", "decisions": [{"why": "quote not found in source"}],
                        "calls": [{"type": "model", "model": "m", "input": "p" * 9000, "output": {"A": "ok"}},
                                  {"type": "tool", "tool": "tavily", "results": ["https://a.com"] * 50}]}],
             "oe": {"checks": {"c1": {"pass": True, "detail": ""}, "c2": {"pass": False, "detail": "bad"}}}}
    d = digest(trace)
    assert d["request"] == "4 people · Mission · thai"
    assert [c["answer"] for c in d["model_calls"]] == [{"A": "ok"}]   # tool results are left out
    assert len(d["model_calls"][0]["prompt"]) == PROMPT_CHARS
    assert d["ranked"][0]["final_status"] == {"party": "match"}
    assert d["decisions"] == [{"agent": "analyzer", "decision": {"why": "quote not found in source"}}]
    assert d["failed_checks"] == {"c2": "bad"}


# The model may only pick a dish the group wrote, from any answer: the note or a cuisine.
def test_dishes_must_come_from_what_the_group_wrote():
    from agent.requirements import dish_requirements, grounded_dishes
    req = PlanRequest(party_size=4, cuisines=["ramen"], note="We're craving birria tacos, something warm")
    kept, dropped = grounded_dishes(["Birria Tacos", "ramen", "pho", "birria tacos"], req)
    assert kept == ["Birria Tacos", "ramen"] and dropped == ["pho", "birria tacos"]
    assert dish_requirements(kept)[0] == {"key": "dish_birria_tacos", "text": "has Birria Tacos on the menu", "hard": False}


# Eval dish_birria_tacos, run 20261211-124149: Loló's "Beef Birria Quesadillas" was matched as birria tacos.
def test_dish_match_must_quote_that_dish():
    src = normalize("Beef Birria Quesadillas; Fish Tacos; Quesabirria Tacos (3)")
    other, why = validate(judgment("match", "Beef Birria Quesadillas"), "dish_birria_tacos", src, None)
    assert other["status"] == "unknown" and why
    same, why = validate(judgment("match", "Quesabirria Tacos (3)"), "dish_birria_tacos", src, None)
    assert same["status"] == "match" and same["basis"] == "quoted" and why is None


# ---- Evidence must be about the requirement (agent/evidence.py). Each quote below was a match in a real
# run that the LLM judge rejected (judge run 20261211-141604), or one it accepted that must stay a match.
def test_party_quote_must_speak_of_seating_a_group():
    from agent.evidence import party
    for quote in ["Catering Have our delicious food catered at your next event!",   # Taqueria La Cumbre, top pick 21x
                  "Family Fiesta (serves 6 persons)", "Full Party Tray-8 Sandwiches",
                  "We encourage eating “family style” Sharing is good!", "Perfect for meetings, parties, and campus events.",
                  "weddings, office lunches, birthday celebrations", "Start with one of these for the table."]:
        assert party(quote), quote
    for quote in ["Large Party & Private Dining", "A 20% gratuity will be added to parties of 6 or more.",
                  "Perfect For:Big GroupsCasual DinnersDrinking Great CocktailsWalk-Ins", "Book your party today!",
                  "There's a long table in the courtyard that sets up to 12", "Good for groups"]:
        assert party(quote) is None, quote


def test_diet_quote_must_name_the_diet_and_not_be_a_legend():
    from agent.evidence import diet
    assert diet("diet_vegan", "Plenty of vegetarian dishes, made with local cheese")      # vegetarian is not vegan
    assert diet("diet_vegetarian", "Grilled Sweet Potato")                                  # Loló
    assert diet("diet_halal", "Nepalese, Gluten-free, Cocktail bars, Vegetarian options")  # Dancing Yak
    assert diet("diet_gluten_free", "g=gluten free") and diet("diet_vegan", "v = vegan vg=vegetarian g=gluten free")
    assert diet("diet_gluten_free", "gf - gluten-free")                                     # Prubechu's menu key
    assert diet("diet_vegan", "Our entire menu is 100% plant-based.") is None
    assert diet("diet_vegan", "Vegans will also find plenty to love.") is None
    assert diet("diet_vegan", "Cha-Ya – Vegan Japanese") is None                            # a name, not a legend
    assert diet("diet_gluten_free", "Health Note: Tacos are a Gluten-Free Option") is None


def test_budget_quote_must_carry_a_price_within_budget():
    from agent.evidence import budget
    assert budget("$ $ $$", "$$")[0]                         # a rating widget, not one level
    assert budget("Price Range: $$", "$")[0]                  # above budget
    assert budget("$10–$20 per person", "$")[0]               # up to $20 is above $
    assert budget("Hi Hat Burger", "$$")[0]                   # no price at all
    assert budget("Средний чек $ 500", "$$")[0]               # not a main-course price
    assert budget("Price range $1-15", "$$") == (None, None)  # a budget is a ceiling
    assert budget("Carne Asada (dinner meal)\n\n14.95", "$$") == (None, None)
    assert budget("Price Range: $$", "$$") == (None, None)
    assert budget("affordable Mediterranean counter-serve", "$") == (None, 60)  # words only: capped


def test_open_quote_must_show_the_hours_that_cover_the_time():
    page = normalize("Weekend Lunch 12:00PM - 2:30PM. Dinner Nightly 5:00PM - 8:45PM")
    lunch = {**judgment("match", "Saturday & Sunday Weekend Lunch 12:00PM - 2:30PM"),
             "hours_on_day": ["12:00-14:30", "17:00-20:45"], "day_closed": None}
    assert validate(lunch, "open", page, None, "19:00", "2026-12-12")[0]["status"] == "unknown"  # Cha-Ya
    dinner = {**lunch, "evidence": "Dinner Nightly 5:00PM - 8:45PM"}
    assert validate(dinner, "open", page, None, "19:00", "2026-12-12")[0]["status"] == "match"


def test_holiday_match_needs_hours_not_just_the_date():
    page = normalize("Friday December 25th Happy Holidays to all of our fans! 11:00 AM - 11:00 PM")
    date_only = {**judgment("match", "Friday December 25th"), "hours_on_day": [], "day_closed": None}
    assert validate(date_only, "open", page, "Christmas Day", "19:00", "2026-12-25")[0]["status"] == "unknown"
    full = {**judgment("match", "Friday December 25th Happy Holidays to all of our fans! 11:00 AM - 11:00 PM"),
            "hours_on_day": ["11:00-23:00"], "day_closed": None}
    assert validate(full, "open", page, "Christmas Day", "19:00", "2026-12-25")[0]["status"] == "match"


def test_validate_turns_an_off_topic_match_into_unknown():
    page = normalize("Catering Have our delicious food catered at your next event!")
    out, why = validate(judgment("match", "Catering Have our delicious food catered at your next event!"), "party", page, None)
    assert out["status"] == "unknown" and why


# Judge run 20261211-141604: 18 of 22 reports failed "faithful" on words no fact backs.
def test_report_may_not_claim_a_feel_or_verdict():
    from agent.agents.writer import problems
    ranked, excluded = [{"name": "Prubechu"}], []
    vibe = _report(paragraphs=["Prubechu is the safest bet, with a cozy vibe."])
    assert problems(vibe, ranked, excluded)
    assert problems(vibe, ranked, excluded, style_asked=True) == []      # the group asked for a style
    assert problems(_report(paragraphs=["Prubechu fits. Feel free to call ahead."]), ranked, excluded) == []


# Eval run 20261211-140729: 25 of 25 site lookups failed with HTTP 432 (credits used up).
def test_web_search_pauses_after_the_key_is_refused(monkeypatch):
    import io
    import urllib.error
    from agent import web
    monkeypatch.setenv("TAVILY_KEY", "test")
    monkeypatch.setattr(web, "_paused_until", 0.0)
    calls = []

    def refuse(*a, **k):
        calls.append(1)
        raise urllib.error.HTTPError("https://api.tavily.com/search", 432, "", {}, io.BytesIO())
    monkeypatch.setattr(web.urllib.request, "urlopen", refuse)
    import pytest
    with pytest.raises(urllib.error.HTTPError):
        web.search("x", {"calls": []})
    assert not web.available() and "432" in web.unavailable_reason()
    with pytest.raises(web.MissingKey):
        web.search("y", {"calls": []})
    assert len(calls) == 1                                       # the second search never reached Tavily


# Eval run 20261211-144940: two good reports fell back to the template over the word "cleanest".
def test_verdict_words_are_softened_not_rejected():
    from agent.agents.writer import problems, soften
    r, swapped = soften(_report(headline="Cleanest pick: Prubechu", paragraphs=["Prubechu is the safest bet and a solid fit."]))
    assert swapped == ["cleanest", "safest", "solid"]
    assert r.headline == "Best pick: Prubechu" and r.paragraphs == ["Prubechu is the best bet and a good fit."]
    assert problems(r, [{"name": "Prubechu"}], []) == []


# Judge run 20261211-152217: "a lower listed price" backup next to a first pick with no listed price.
def test_price_comparison_needs_a_listed_price_on_both_sides():
    from agent.agents.writer import problems
    ranked = [{"name": "Cha-Ya Vegetarian", "price": None}, {"name": "Los Yaquis", "price": "$$"}]
    bad = _report(top_pick="Cha-Ya Vegetarian", headline="Go with Cha-Ya Vegetarian",
                  paragraphs=["Cha-Ya Vegetarian fits. For a lower listed price, try Los Yaquis."])
    assert problems(bad, ranked, [])
    priced = [{"name": "Cha-Ya Vegetarian", "price": "$$$"}, {"name": "Los Yaquis", "price": "$$"}]
    assert problems(bad, priced, []) == []
    plain = _report(top_pick="Cha-Ya Vegetarian", headline="Go with Cha-Ya Vegetarian",
                    paragraphs=["Cha-Ya Vegetarian fits. Los Yaquis is listed at $$."])
    assert problems(plain, ranked, []) == []
    from agent.agents.writer import drop_price_comparisons
    fixed = drop_price_comparisons(bad)
    assert fixed.paragraphs == ["Cha-Ya Vegetarian fits."] and problems(fixed, ranked, []) == []
