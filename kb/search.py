"""Search the knowledge base. This is the tool the retriever agent calls.

Rule: exclude a restaurant only when the data rules it out (an evidenced "none" for a required
diet, "not good for groups" for a large party, a known price above budget). Anything unknown is
kept and listed under `unverified`, so the fallback rule can decide what to check on the web.
Every exclusion is returned with its reason, for the trace.

Records with coverage "web" come from other people's pages about a restaurant (some are generated
listing sites), not its own site. Their diet and group claims never exclude a restaurant and never
count as verified: they are listed under `unverified`, so the agent checks them live.

Dishes (`dishes`) rank, they never filter. BM25 keyword search (stemmed) over the menu, highlights
and description finds the restaurants with every word of the dish; code then keeps a match only if
the words sit in one dish, and returns that text. Matches come first, best BM25 first. A restaurant
with no menu stored lists the dish under `unverified`: it may well serve it.

Usage (for testing):
  uv run kb/search.py --cuisine indian --diet halal --diet gluten_free --party 8
  uv run kb/search.py --text "vegan sushi" --max-price '$$'
  uv run kb/search.py --neighborhood Mission --dish "birria tacos" --dish dumplings
"""

import argparse
import json
import re
import sqlite3
from datetime import date, timedelta
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / "data" / "kb.sqlite"
PRICE_RANK = {"$": 1, "$$": 2, "$$$": 3, "$$$$": 4}
MEETS_DIET = {"dedicated", "many_options", "some_options"}
LARGE_PARTY = 5        # from this size up, "good_for_groups = no" excludes a restaurant
HOURS_FRESH_DAYS = 30  # hours checked longer ago than this count as unverified


def fts_query(text: str) -> str | None:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return " OR ".join(f'"{w}"' for w in words) or None


def words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.lower())


def dish_query(dish: str) -> str | None:
    """'Birria tacos' -> every word, in the menu, highlights or description columns."""
    w = words(dish)
    return "{menu menu_highlights description} : (" + " AND ".join(f'"{x}"' for x in w) + ")" if w else None


def stem(word: str) -> str:
    return word[:-2] if word.endswith("es") and len(word) > 4 else word[:-1] if word.endswith("s") and len(word) > 3 else word


def has_word(want: str, text_words: set[str]) -> bool:
    """Plural-insensitive; a word of 5+ letters also counts inside a longer one ('birria' in 'quesabirria')."""
    return any(want == w or (len(want) >= 5 and want in w) for w in text_words)


def dish_in(text: str, dish: str) -> bool:
    """Does this one piece of text (a menu item, a quote) have every word of the dish?"""
    tw = {stem(w) for w in words(text)}
    return bool(words(dish)) and all(has_word(stem(w), tw) for w in words(dish))


def where_dish(record: dict, dish: str, cap: int = 3) -> list[str]:
    """The menu items, highlights or description that have every word of the dish together, as text the
    analyzer can quote. Keyword search matches words anywhere in a column ('birria' in one dish, 'taco' in
    another, as at Loló); this checks they belong to one dish."""
    texts = ([f"{m['name']}: {m['description']}" if m.get("description") else m["name"] for m in record["menu"]["items"]]
             + record["menu_highlights"] + [record["description"] or ""])
    found = []
    for t in texts:
        if t not in found and dish_in(t, dish):
            found.append(t)
    return found[:cap]


def dish_ranks(db: sqlite3.Connection, dishes: list[str]) -> dict[str, dict[str, float]]:
    """dish -> {restaurant id: bm25 rank (lower is better)} for the restaurants that have it."""
    out = {}
    for dish in dishes:
        q = dish_query(dish)
        out[dish] = dict(db.execute("SELECT id, bm25(restaurants_fts) FROM restaurants_fts WHERE restaurants_fts MATCH ?",
                                    (q,)).fetchall()) if q else {}
    return out


def hours_fresh(hours: dict, today: date) -> bool:
    checked = [d for d in (hours["website_checked"], hours["osm_checked"]) if d]
    has_hours = hours["website_text"] or hours["osm"]
    return bool(has_hours and checked and date.fromisoformat(max(checked)) >= today - timedelta(days=HOURS_FRESH_DAYS))


def search(neighborhood: str | None = None, cuisines: list[str] | None = None, max_price: str | None = None,
           diets: list[str] | None = None, party_size: int | None = None, text: str | None = None,
           limit: int = 10, db_path: Path = DB_PATH, today: date | None = None,
           dishes: list[str] | None = None) -> dict:
    today = today or date.today()
    diets = diets or []
    dishes = [d for d in (dishes or []) if words(d)]
    db = sqlite3.connect(db_path)
    by_dish = dish_ranks(db, dishes)

    sql, params = "SELECT r.record", []
    match = fts_query(text) if text else None
    if match:
        sql += ", bm25(restaurants_fts) AS rank FROM restaurants r JOIN restaurants_fts f ON f.id = r.id WHERE restaurants_fts MATCH ?"
        params.append(match)
    else:
        sql += ", 0 AS rank FROM restaurants r WHERE 1=1"
    if neighborhood:
        sql += " AND lower(r.neighborhood) = lower(?)"
        params.append(neighborhood)
    if cuisines:
        sql += " AND (" + " OR ".join("r.cuisines LIKE ?" for _ in cuisines) + ")"
        params += [f"%{c.lower()}%" for c in cuisines]
    rows = db.execute(sql + " ORDER BY rank", params).fetchall()
    db.close()

    results, excluded = [], []
    for record_json, rank in rows:
        r = json.loads(record_json)
        trusted = r["coverage"] != "web"
        reasons = []
        for d in diets:
            if trusted and r["dietary"][d]["level"] == "none":
                reasons.append(f"{d}: none ({r['dietary'][d]['evidence']})")
        if trusted and party_size and party_size >= LARGE_PARTY and r["good_for_groups"]["value"] == "no":
            reasons.append(f"not for groups ({r['good_for_groups']['evidence']})")
        price = r["price_level"]["value"]
        if max_price and price in PRICE_RANK and PRICE_RANK[price] > PRICE_RANK[max_price]:
            reasons.append(f"price {price} above {max_price}")
        if reasons:
            excluded.append({"id": r["id"], "name": r["name"], "website": r["website"], "reasons": reasons})
            continue

        unverified = [d for d in diets if not trusted or r["dietary"][d]["level"] not in MEETS_DIET]
        if max_price and price not in PRICE_RANK:
            unverified.append("price")
        if party_size and party_size >= LARGE_PARTY and (not trusted or r["good_for_groups"]["value"] != "yes"):
            unverified.append("group_size")
        if not hours_fresh(r["hours"], today):
            unverified.append("hours")
        dish_hits = {d: found for d in dishes if r["id"] in by_dish[d] and (found := where_dish(r, d))}
        if not r["menu"]["items"]:
            unverified += [f"dish: {d}" for d in dishes if d not in dish_hits]
        results.append({"record": r, "unverified": unverified, "text_rank": rank, "dishes": dish_hits,
                        "dish_rank": sum(by_dish[d][r["id"]] for d in dish_hits)})

    # Text relevance first (bm25: lower is better; 0 for every row when there is no text), then the
    # most requested dishes found (best BM25 among ties), then fewest open questions. Verification is
    # reported per result, not used to bury relevance.
    results.sort(key=lambda x: (x["text_rank"], -len(x["dishes"]), x["dish_rank"], len(x["unverified"])))
    return {
        "query": {"neighborhood": neighborhood, "cuisines": cuisines, "max_price": max_price,
                  "diets": diets, "party_size": party_size, "text": text, "dishes": dishes},
        "matched": len(results),
        "with_dish": sum(1 for x in results if x["dishes"]),
        "fully_verified": sum(1 for x in results if not x["unverified"]),
        "results": results[:limit],
        "excluded": excluded,
    }


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--neighborhood")
    p.add_argument("--cuisine", action="append")
    p.add_argument("--max-price", choices=list(PRICE_RANK))
    p.add_argument("--diet", action="append", choices=["vegetarian", "vegan", "gluten_free", "halal"])
    p.add_argument("--party", type=int)
    p.add_argument("--text")
    p.add_argument("--dish", action="append")
    p.add_argument("--limit", type=int, default=10)
    a = p.parse_args()
    out = search(a.neighborhood, a.cuisine, a.max_price, a.diet, a.party, a.text, a.limit, dishes=a.dish)
    print(f"{out['matched']} matched, {out['fully_verified']} fully verified, {out['with_dish']} with a dish")
    for x in out["results"]:
        r = x["record"]
        hits = "; ".join(f"{d}: {' / '.join(t[:40] for t in found)}" for d, found in x["dishes"].items())
        print(f"  {r['name']:<28} {r['price_level']['value']:<8} {','.join(r['cuisines']):<22} "
              f"unverified: {', '.join(x['unverified']) or '-'}" + (f"  | {hits}" if hits else ""))
    for e in out["excluded"]:
        print(f"  EXCLUDED {e['name']}: {'; '.join(e['reasons'])}")
