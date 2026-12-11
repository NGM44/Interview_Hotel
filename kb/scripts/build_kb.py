"""Step 4 of the knowledge base: merge everything into the final records and the search database.

Inputs:  kb/data/seeds/<slug>.json and kb/data/enriched/<slug>.json for every neighborhood enriched so far,
         kb/data/web/<slug>.json (the web step: restaurants with no or a broken website), if present
Outputs: kb/data/restaurants.jsonl   one record per restaurant (the knowledge-base sample)
         kb/data/excluded.json       restaurants left out, with the reason (hijacked site, closed)
         kb/data/seen.json           every other restaurant on the map, with why it is not in yet
         kb/data/kb.sqlite           the same records, with filter columns and full-text search

Field meanings, and why each is kept, are in kb/FIELDS.md.

Usage: uv run kb/scripts/build_kb.py
"""

import copy
import json
import re
import sqlite3
from pathlib import Path

import enrich  # kb/scripts/enrich.py: rule_downgrades

ROOT = Path(__file__).resolve().parent.parent.parent
DATA_DIR = ROOT / "kb" / "data"
PRICE_RANK = {"$": 1, "$$": 2, "$$$": 3, "$$$$": 4}
DIETS = ("vegetarian", "vegan", "gluten_free", "halal")


def normalize_phone(raw: str | None) -> str | None:
    """US numbers to +1 415-555-0100; anything else is kept as written."""
    if not raw:
        return None
    digits = re.sub(r"\D", "", raw)
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) == 10:
        return f"+1 {digits[:3]}-{digits[3:6]}-{digits[6:]}"
    return raw.strip()


def osm_url(seed_id: str) -> str:
    _, kind, num = seed_id.split("-")
    return f"https://www.openstreetmap.org/{kind}/{num}"


def build_record(seed: dict, enriched: dict | None, osm_fetched_at: str) -> dict:
    x = (enriched or {}).get("extraction")
    if x:
        # The evidence rules once more, on what is stored, so no group or diet claim that breaks them reaches
        # the knowledge base, even from an extraction made before a rule changed (recheck_claims.py
        # re-asks the model; this only downgrades to unknown).
        x = copy.deepcopy(x)
        enrich.rule_downgrades(x)
    fetched = (enriched or {}).get("fetched_at")
    unknown = {"value": "unknown", "evidence": None}

    kind = (enriched or {}).get("source_kind", "restaurant_website")
    sources = [{"kind": "openstreetmap", "url": osm_url(seed["id"]), "fetched_at": osm_fetched_at}]
    if x:
        sources += [{"kind": kind, "url": u, "fetched_at": fetched} for u in enriched["source_urls"]]
    menu_urls = (enriched or {}).get("menu_urls", (enriched or {}).get("source_urls", [])[1:])

    return {
        "id": seed["id"],
        "name": seed["name"],
        "neighborhood": seed["neighborhood"],
        "address": seed["address"],
        "lat": seed["lat"],
        "lon": seed["lon"],
        "website": seed["website_check"]["final_url"],
        "phone": normalize_phone(seed["phone"] or (x or {}).get("phone_on_site")),
        "cuisines": seed["cuisines"],
        "description": x["description"] if x else None,
        "price_level": x["price_level"] if x else {"value": "unknown", "basis": None},
        "service_style": x["service_style"] if x else unknown,
        "good_for_groups": x["good_for_groups"] if x else unknown,
        "takes_reservations": x["takes_reservations"] if x else unknown,
        "dietary": {d: (x[d] if x else {"level": "unknown", "evidence": None}) for d in DIETS},
        "allergen_notes": x["allergen_notes"] if x else None,
        "menu_highlights": x["menu_highlights"] if x else [],
        # The menu as listed on the pages read; every dish name was found on the page. Prices drift.
        "menu": {
            "items": x.get("menu", []) if x else [],
            "pages": menu_urls if x else [],
            "pdf_links": (enriched or {}).get("pdf_menus", []),
            "checked": fetched[:10] if x and fetched else None,
        },
        "hours": {
            "osm": seed["opening_hours_osm"],
            "osm_checked": seed["osm_check_date"],
            "website_text": x["hours_text"] if x else None,
            "website_checked": fetched[:10] if x and fetched else None,
        },
        # How much we know: "website" = enriched from the restaurant's own site (maybe found by web search);
        # "web" = from other web pages about it (no working site of its own);
        # "osm_only" = site blocked us or is JavaScript-only, so only OpenStreetMap data.
        "coverage": ((enriched or {}).get("coverage") or "website") if x else "osm_only",
        "coverage_note": (enriched or {}).get("coverage_note") or (None if x else (enriched or {}).get("site_status")),
        "sources": sources,
        "last_checked": (fetched or osm_fetched_at)[:10],
    }


def exclusion_reason(enriched: dict | None) -> str | None:
    x = (enriched or {}).get("extraction")
    on_web = (enriched or {}).get("coverage") == "web"
    if x and not x["is_restaurant_site"]:
        return ("the web pages found are not about this restaurant" if on_web
                else "website is not this restaurant (hijacked or parked domain)")
    if x and x["appears_closed"]:
        return f"{'a web page' if on_web else 'website'} says closed: {x['closed_evidence']}"
    return None


NOT_IN_REASON = {
    "not_picked_yet": "has a working website, waiting its turn to be read",
    "missing_name": "no name on the map", "missing_cuisine": "no cuisine on the map",
    "missing_name_website": "no name or website on the map", "missing_name_cuisine": "no name or cuisine on the map",
    "missing_name_website_cuisine": "no name, website or cuisine on the map",
    "website_blocks_bots": "its website blocks scripts",
}
WEB_OUTCOME = {"nothing_found": "the web search found nothing usable", "search_failed": "the web search failed",
               "website_found": "a website was found but could not be read"}


def seen_entry(r: dict, web: dict | None) -> dict:
    """A restaurant on the map that is not in the knowledge base, and why."""
    import web_enrich  # kb/scripts; imported here so build_kb runs without the web step's settings
    reason = r["reason"]
    why = web_enrich.WEB_REASONS.get(reason) or NOT_IN_REASON.get(reason) or reason.replace("_", " ")
    if reason in web_enrich.WEB_REASONS:
        why += f"; {WEB_OUTCOME.get(web['outcome'], web['outcome'])} ({web['searched_at'][:10]})" if web else "; not searched on the web yet"
    return {"id": r["id"], "name": r["name"], "neighborhood": r["neighborhood"], "cuisines": r["cuisines"],
            "address": r["address"], "phone": normalize_phone(r["phone"]), "website": r["website"],
            "hours": r["opening_hours_osm"], "reason": reason, "why": why}


def load_records() -> tuple[list[dict], list[dict], list[dict]]:
    records, excluded, seen = [], [], []

    def add(seed, e, fetched_at):
        reason = exclusion_reason(e)
        if reason:
            excluded.append({"id": seed["id"], "name": seed["name"], "website": seed.get("osm_website", seed["website"]),
                             "reason": reason})
        else:
            records.append(build_record(seed, e, fetched_at))

    for enriched_file in sorted((DATA_DIR / "enriched").glob("*.json")):
        slug = enriched_file.stem
        seeds = json.loads((DATA_DIR / "seeds" / f"{slug}.json").read_text())
        enriched = {r["seed"]["id"]: r for r in json.loads(enriched_file.read_text())["restaurants"]}
        selected = {s["id"] for s in seeds["restaurants"]}
        for seed in seeds["restaurants"]:
            add(seed, enriched.get(seed["id"]), seeds["osm_fetched_at"])

        # The web step: restaurants with no or a broken website that the web gave us something for.
        web_file = DATA_DIR / "web" / f"{slug}.json"
        web = json.loads(web_file.read_text())["restaurants"] if web_file.exists() else {}
        for rid, w in web.items():
            if rid not in selected and w.get("extraction"):
                add(w["seed"], w, seeds["osm_fetched_at"])

        done = selected | {rid for rid, w in web.items() if w.get("extraction")}
        rest_file = DATA_DIR / "seeds" / f"{slug}_not_selected.json"
        rest = json.loads(rest_file.read_text())["restaurants"] if rest_file.exists() else []
        seen += [seen_entry(r, web.get(r["id"])) for r in rest if r["id"] not in done]
    return records, excluded, seen


def build_sqlite(records: list[dict], path: Path) -> None:
    path.unlink(missing_ok=True)
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE restaurants (
            id TEXT PRIMARY KEY, name TEXT, neighborhood TEXT, cuisines TEXT,
            price_level TEXT, price_rank INTEGER,          -- NULL when unknown
            service_style TEXT, good_for_groups TEXT, takes_reservations TEXT,
            vegetarian TEXT, vegan TEXT, gluten_free TEXT, halal TEXT,
            coverage TEXT, last_checked TEXT,
            record TEXT                                     -- the full JSON record
        );
        CREATE VIRTUAL TABLE restaurants_fts USING fts5(
            id UNINDEXED, name, cuisines, description, menu_highlights, neighborhood, menu,
            tokenize = 'porter unicode61 remove_diacritics 2'
        );
    """)
    for r in records:
        price = r["price_level"]["value"]
        db.execute("INSERT INTO restaurants VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            r["id"], r["name"], r["neighborhood"], " ".join(r["cuisines"]),
            price, PRICE_RANK.get(price),
            r["service_style"]["value"], r["good_for_groups"]["value"], r["takes_reservations"]["value"],
            *(r["dietary"][d]["level"] for d in DIETS),
            r["coverage"], r["last_checked"], json.dumps(r, ensure_ascii=False),
        ))
        db.execute("INSERT INTO restaurants_fts VALUES (?,?,?,?,?,?,?)", (
            r["id"], r["name"], " ".join(c.replace("_", " ") for c in r["cuisines"]),
            r["description"] or "", "; ".join(r["menu_highlights"]), r["neighborhood"],
            "; ".join(f"{m['name']} {m.get('description') or ''}" for m in r["menu"]["items"]),
        ))
    db.commit()
    db.close()


def main() -> None:
    records, excluded, seen = load_records()
    (DATA_DIR / "seen.json").write_text(json.dumps(seen, indent=2, ensure_ascii=False))
    (DATA_DIR / "restaurants.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records))
    (DATA_DIR / "excluded.json").write_text(json.dumps(excluded, indent=2, ensure_ascii=False))
    build_sqlite(records, DATA_DIR / "kb.sqlite")

    print(f"{len(records)} restaurants -> kb/data/restaurants.jsonl and kb/data/kb.sqlite")
    print("  coverage: " + ", ".join(f"{sum(r['coverage'] == c for r in records)} {c}" for c in ("website", "web", "osm_only")))
    print(f"  with a menu: {sum(bool(r['menu']['items']) for r in records)}, "
          f"menu as PDF link only: {sum(not r['menu']['items'] and bool(r['menu']['pdf_links']) for r in records)}")
    print(f"  {len(seen)} more on the map, not in yet -> kb/data/seen.json")
    print(f"  have website + phone: {sum(bool(r['website'] and r['phone']) for r in records)}/{len(records)}")
    for e in excluded:
        print(f"  excluded {e['name']}: {e['reason']}")


if __name__ == "__main__":
    main()
