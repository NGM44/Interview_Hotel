"""Regression tests for the knowledge base's web step and menu rules. Each case comes from a real Mission run."""

import agent  # noqa: F401  (makes kb/scripts importable)
import build_kb
import enrich
from web_enrich import about_restaurant, domain_matches_name, excluded, registered_domain


# A directory's subdomain was taken for the restaurant's own site.
def test_subdomain_of_a_directory_is_not_the_restaurants_site():
    assert registered_domain("https://puerto-alegre.hub.biz/") == "hub"
    assert not domain_matches_name("Puerto Allegre", "https://puerto-alegre.hub.biz/")


def test_own_domain_with_the_brand_word_matches():
    assert domain_matches_name("Puerto Allegre", "https://www.puertoalegresf.net/")
    assert domain_matches_name("El Toro", "https://sfeltoro.com/")
    assert domain_matches_name("La Playa", "https://laplayataqueriaca.com/")


# "Wine" in starwinelist.com matched "Murales Wine Bar & Tapas".
def test_a_common_word_of_the_name_is_not_enough():
    assert not domain_matches_name("Murales Wine Bar & Tapas", "https://starwinelist.com/")
    assert not domain_matches_name("Taqueria Cancun", "https://lataqueria.com/")


# Tavily's own knowledge pages came back as sources.
def test_excluded_domains_cover_subdomains():
    assert excluded("https://tavily.com/knowledge/company/x")
    assert excluded("https://www.yelp.com/biz/x") and excluded("https://maps.apple.com/place?x")
    assert not excluded("https://www.grubhub.com/restaurant/x")


# "Arepas" alone named many pages about other places.
def test_page_must_name_the_restaurant_and_its_street_number():
    seed = {"name": "Arepas", "address": "3198 16th Street, San Francisco, CA"}
    assert about_restaurant(seed, {"url": "https://www.grubhub.com/restaurant/arepas-3198-16th-st/1", "text": "Arepas menu"})
    assert not about_restaurant(seed, {"url": "https://usmenuguide.com/arepas", "text": "Arepas Latin Cuisine, 1200 Main St"})
    assert not about_restaurant(seed, {"url": "https://x.com/a", "text": "3198 16th Street"})


def test_menu_dish_not_on_the_page_is_dropped():
    page = "Burritos Super Burrito $12.50 Carnitas Taco $4.25"
    x = enrich.Extraction.model_validate({
        "is_restaurant_site": True, "appears_closed": False, "closed_evidence": None, "description": None,
        "main_course_prices": [], "stated_price_range": None,
        "service_style": {"value": "unknown", "evidence": None},
        "good_for_groups": {"value": "unknown", "evidence": None}, "takes_reservations": {"value": "unknown", "evidence": None},
        **{d: {"level": "unknown", "evidence": None} for d in ("vegetarian", "vegan", "gluten_free", "halal")},
        "allergen_notes": None, "menu_highlights": [], "hours_text": None, "phone_on_site": None,
        "menu": [{"section": "Burritos", "name": "Super Burrito", "price": 12.5, "description": None},
                 {"section": "Burritos", "name": "Lobster Burrito", "price": 30, "description": None}],
    })
    out, downgrades = enrich.validate(x, page)
    assert [m["name"] for m in out["menu"]] == ["Super Burrito"]
    assert any("menu" in d for d in downgrades)


def test_web_record_has_no_dead_website_and_web_coverage():
    seed = {"id": "osm-node-1", "name": "Arepas", "neighborhood": "Mission", "address": "3198 16th Street", "lat": 0,
            "lon": 0, "website": None, "osm_website": "http://dead.example", "phone": None, "cuisines": [],
            "opening_hours_osm": None, "osm_check_date": None, "website_check": {"status": "missing_website", "final_url": None}}
    x = {"description": "d", "price_level": {"value": "$$", "basis": "b"}, "service_style": {"value": "unknown", "evidence": None},
         "good_for_groups": {"value": "unknown", "evidence": None}, "takes_reservations": {"value": "unknown", "evidence": None},
         **{d: {"level": "unknown", "evidence": None} for d in build_kb.DIETS}, "allergen_notes": None,
         "menu_highlights": [], "menu": [{"section": None, "name": "Arepa", "price": 9.0, "description": None}],
         "hours_text": None, "phone_on_site": None, "is_restaurant_site": True, "appears_closed": False}
    e = {"extraction": x, "fetched_at": "2026-12-11T00:00:00+00:00", "source_urls": ["https://grubhub.com/a"],
         "menu_urls": ["https://grubhub.com/a"], "pdf_menus": [], "coverage": "web", "source_kind": "web_page",
         "coverage_note": "no working website; details are from other web pages"}
    r = build_kb.build_record(seed, e, "2026-12-11T00:00:00+00:00")
    assert r["website"] is None and r["coverage"] == "web"
    assert r["sources"][1]["kind"] == "web_page" and r["menu"]["items"][0]["name"] == "Arepa"
    assert build_kb.exclusion_reason({**e, "extraction": {**x, "is_restaurant_site": False}}).startswith("the web pages")


# Rosamunde Sausage Grill: catering trays were read as main courses and made it $$$$.
def test_catering_trays_do_not_set_the_price_level():
    assert enrich.price_level([16.0, 17.0, 450.0, 900.0, 130.0]) == "$$"
    assert enrich.price_level([250.0, 295.0]) == "$$$$"
    # Old Jerusalem: a $4.04 side among the mains must not cut the $20+ plates.
    assert enrich.price_level([4.04, 4.63, 5.79] + [9.27] * 5 + [17.39] * 6 + [27.83] * 8) == "$$"


# El Tomate and Sushi Easy were excluded on "Closed" (a day in the hours) and on a health-code citation.
def test_closure_needs_words_that_say_for_good():
    assert not enrich.CLOSED_FOR_GOOD.search("Closed")
    assert not enrich.CLOSED_FOR_GOOD.search("the restaurant was cited for multiple health code violations")
    assert enrich.CLOSED_FOR_GOOD.search("This spot is Permanently Closed.")
    assert enrich.CLOSED_FOR_GOOD.search("After 20 years we have closed our doors")


# Aditi's "halal options" came from a generated listing site and passed a halal search as verified.
def test_web_page_diet_claims_are_never_verified_or_excluding(tmp_path):
    import json
    import search
    base = json.loads((build_kb.DATA_DIR / "restaurants.jsonl").read_text().splitlines()[0])
    def rec(rid, coverage, halal):
        return {**base, "id": rid, "name": rid, "coverage": coverage,
                "good_for_groups": {"value": "yes" if coverage == "website" else "no", "evidence": "x"},
                "dietary": {**base["dietary"], "halal": {"level": halal, "evidence": "q"}}}
    db = tmp_path / "kb.sqlite"
    build_kb.build_sqlite([rec("own", "website", "some_options"), rec("webyes", "web", "some_options"),
                           rec("webno", "web", "none")], db)
    out = search.search(diets=["halal"], party_size=8, db_path=db)
    got = {x["record"]["id"]: x["unverified"] for x in out["results"]}
    assert "halal" not in got["own"] and "halal" in got["webyes"] and "group_size" in got["webyes"]
    assert "webno" in got and not any(e["id"] == "webno" for e in out["excluded"])


# Dish search over menus: ranks, never filters, and needs the words in one dish.
def _dish_db(tmp_path):
    import json
    base = json.loads((build_kb.DATA_DIR / "restaurants.jsonl").read_text().splitlines()[0])

    def rec(rid, items, highlights=()):
        return {**base, "id": rid, "name": rid, "neighborhood": "Mission", "cuisines": ["mexican"],
                "description": "A restaurant.", "menu_highlights": list(highlights),
                "menu": {**base["menu"], "items": [{"section": None, "name": n, "price": None, "description": d}
                                                   for n, d in items]}}
    db = tmp_path / "kb.sqlite"
    build_kb.build_sqlite([
        rec("split", [("Beef Birria Quesadillas", "oaxaca cheese"), ("Fish Tacos", "slaw")]),  # Loló
        rec("quesa", [("Quesabirria Tacos (3)", None), ("Birria Mexican Pizza", None), ("Regular Taco", None)]),
        rec("plain", [("Super Burrito", "rice, beans")]),
        rec("nomenu", []),
    ], db)
    return db


def test_dish_ranks_first_and_never_filters(tmp_path):
    import search
    out = search.search(dishes=["birria tacos"], db_path=_dish_db(tmp_path))
    ids = [x["record"]["id"] for x in out["results"]]
    assert ids[0] == "quesa" and set(ids) == {"split", "quesa", "plain", "nomenu"}
    assert out["results"][0]["dishes"] == {"birria tacos": ["Quesabirria Tacos (3)"]}


# Loló has "Birria Quesadillas" and "Fish Tacos": both words are on the menu, but not birria tacos.
def test_dish_words_in_different_dishes_do_not_match(tmp_path):
    import search
    got = {x["record"]["id"]: x for x in search.search(dishes=["birria tacos"], db_path=_dish_db(tmp_path))["results"]}
    assert got["split"]["dishes"] == {}
    assert "dish: birria tacos" not in got["split"]["unverified"]   # its menu is known: just not found
    assert "dish: birria tacos" in got["nomenu"]["unverified"]      # no menu stored: unknown, not no


# The knowledge base applies the same evidence rules as the analyzer (kb/scripts/evidence_rules.py). Before,
# 38 of 60 "good for groups" records rested on catering or event lines and 25 diet levels on unlabeled dishes.
def test_kb_claims_must_pass_the_evidence_rules():
    import enrich
    x = {"good_for_groups": {"value": "yes", "evidence": "Perfect for meetings, parties, and campus events."},
         "vegetarian": {"level": "some_options", "evidence": "pupusas"},
         "vegan": {"level": "many_options", "evidence": "V - vegan"},
         "gluten_free": {"level": "many_options", "evidence": "Gluten-Free Bowl"},
         "halal": {"level": "unknown", "evidence": None}}
    notes = enrich.rule_downgrades(x)
    assert x["good_for_groups"]["value"] == "unknown" and x["vegetarian"]["level"] == "unknown"
    assert x["vegan"]["level"] == "unknown" and x["gluten_free"]["level"] == "many_options" and len(notes) == 3
    kept = {"good_for_groups": {"value": "yes", "evidence": "Group reservations call 415-282-4011"},
            **{d: {"level": "unknown", "evidence": None} for d in ("vegetarian", "vegan", "gluten_free", "halal")}}
    assert enrich.rule_downgrades(kept) == [] and kept["good_for_groups"]["value"] == "yes"


def test_build_downgrades_a_stored_claim_that_breaks_the_rules():
    import build_kb
    import json
    stored = next(r for r in json.loads((build_kb.DATA_DIR / "enriched" / "mission.json").read_text())["restaurants"]
                  if r["extraction"] and "menu" in r["extraction"])
    x = {**stored["extraction"], "good_for_groups": {"value": "yes", "evidence": "Catering for your next event"}}
    rec = build_kb.build_record(stored["seed"], {**stored, "extraction": x}, "2026-12-11")
    assert rec["good_for_groups"]["value"] == "unknown"
    assert x["good_for_groups"]["value"] == "yes"  # the stored extraction itself is left as it was
