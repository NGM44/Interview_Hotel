"""Step 3b of the knowledge base: the web step, for restaurants with no website or a broken one.

OpenStreetMap gives many restaurants no website, and some of its links are dead. For each of those
(from kb/data/seeds/<slug>_not_selected.json), search the web (Tavily) and try two things in order:

1. Find the restaurant's own website. A result counts only if its domain carries a distinctive word
   of the restaurant's name, the site loads and stays on its domain, and it is not the dead link we
   already have. It is then read exactly as in enrich.py (robots.txt, menu pages, quotes checked).
   Coverage "website", noted "website found by web search".
2. Otherwise (or if that site blocks scripts), read what other pages say about it: ordering, menu,
   listing and news pages that name the restaurant. The same extraction runs over that text, with
   the same rule that every claim and every dish must be found in the text, checked in code.
   Coverage "web": less trusted than the restaurant's own site.

Sites whose terms forbid keeping their data (Google, Yelp, Tripadvisor) and login-walled social
sites are left out of the search, so nothing from them is stored.

Safe to run again and again. Results are kept in kb/data/web/<slug>.json, keyed by restaurant.
Each run searches the restaurants never searched first, then any searched more than --retry-after
days ago, at most --limit per run. Search results are cached in kb/data/pages/ (gitignored), so
--use-cache re-runs the extraction without searching again.

Usage: uv run kb/scripts/web_enrich.py mission [--limit 25] [--retry-after 30] [--use-cache] [--only "Name"]
Needs TAVILY_KEY and OPEN_API_KEY in .env.
"""

import argparse
import json
import os
import re
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from openai import OpenAI

import enrich
import select_seeds

DATA_DIR = enrich.DATA_DIR
WEB_DIR = DATA_DIR / "web"

# Restaurants this step is for: no website on the map, or a website that failed its check.
WEB_REASONS = {
    "missing_website": "no website on the map",
    "missing_website_cuisine": "no website or cuisine on the map",
    "website_broken_link": "its website link is broken",
    "website_unreachable": "its website could not be reached",
    "website_server_error": "its website returns an error",
    "website_domain_gone": "its website's domain no longer exists",
    "website_redirected_offsite": "its website now sends visitors to a different site",
}
# Not searched: terms forbid keeping their data, or the content is behind a login.
EXCLUDED_DOMAINS = ["google.com", "yelp.com", "tripadvisor.com", "facebook.com", "instagram.com",
                    "tiktok.com", "x.com", "twitter.com", "reddit.com", "tavily.com", "apple.com"]
# Words too common in restaurant names to show a domain belongs to this restaurant.
GENERIC = {"restaurant", "restaurants", "kitchen", "cafe", "caf", "grill", "house", "bistro", "bakery",
           "taqueria", "pizzeria", "pizza", "sushi", "ramen", "noodle", "noodles", "burger", "burgers", "tacos",
           "food", "foods", "eatery", "cantina", "cocina", "bar", "lounge", "mission", "francisco", "street",
           "thai", "indian", "mexican", "chinese", "italian", "japanese", "korean", "vietnamese"}
RESULTS = 8
MAX_PAGES = 4

WEB_INSTRUCTIONS = (
    "You extract facts about one restaurant from web pages other people wrote about it (ordering, menu, "
    "listing or news pages). They are not the restaurant's own website.\n"
    "- is_restaurant_site: true only if the pages are about this exact restaurant (same name, and the same "
    "address or neighborhood in San Francisco). False if they are about another place with a similar name, "
    "another branch, or only mention it in passing.\n"
    "- appears_closed: true only if a page says it has closed permanently.\n" + enrich.RULES)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def compact(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def registered_domain(url: str) -> str:
    """'order.lataqueria.com' -> 'lataqueria'. Subdomains don't count: 'puerto-alegre.hub.biz' is hub.biz's page."""
    labels = select_seeds.host(url).split(".")
    return labels[-2] if len(labels) >= 2 else labels[0]


def excluded(url: str) -> bool:
    h = select_seeds.host(url)
    return any(h == d or h.endswith("." + d) for d in EXCLUDED_DOMAINS)


def domain_matches_name(name: str, url: str) -> bool:
    """True if the registered domain carries the whole name, or its first distinctive word (usually the brand:
    'Murales Wine Bar' needs 'murales', so starwinelist.com does not count)."""
    domain = compact(registered_domain(url))
    words = [compact(w) for w in enrich.normalize(name).split() if len(w) >= 4 and w not in GENERIC]
    whole = compact(name)
    return bool(domain) and ((len(whole) >= 5 and whole in domain) or bool(words and words[0] in domain))


def about_restaurant(seed: dict, page: dict) -> bool:
    """The page names the restaurant and, when we know the address, its street number (text or link)."""
    text = enrich.normalize(page["text"] + " " + page.get("title", ""))
    if not seed["name"] or enrich.normalize(seed["name"]) not in text:
        return False
    number = re.match(r"\d+", seed["address"] or "")
    return not number or bool(re.search(rf"\b{number.group(0)}\b", text + " " + page["url"]))


def query(seed: dict) -> str:
    street = (seed["address"] or "").split(", San Francisco")[0]
    return f"{seed['name']} restaurant {street or seed['neighborhood']} San Francisco"


def tavily(q: str) -> list[dict]:
    body = {"query": q, "max_results": RESULTS, "search_depth": "basic", "include_raw_content": True,
            "exclude_domains": EXCLUDED_DOMAINS}
    req = urllib.request.Request("https://api.tavily.com/search", data=json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"Bearer {os.environ['TAVILY_KEY']}"})
    with urllib.request.urlopen(req, timeout=40, context=enrich.SSL_CONTEXT) as resp:
        data = json.load(resp)
    return [{"url": r["url"], "title": r.get("title") or "",
             "text": ((r.get("raw_content") or r.get("content") or "")[:enrich.MAX_CHARS_PER_PAGE])}
            for r in data.get("results", [])]


def search(seed: dict, use_cache: bool) -> dict:
    cache = DATA_DIR / "pages" / f"web-{seed['id']}.json"
    if use_cache and cache.exists():
        return json.loads(cache.read_text())
    q = query(seed)
    found = {"query": q, "searched_at": now(), "results": tavily(q)}
    cache.parent.mkdir(exist_ok=True)
    cache.write_text(json.dumps(found, ensure_ascii=False))
    return found


def find_website(seed: dict, results: list[dict]) -> tuple[str, dict] | tuple[None, None]:
    dead = select_seeds.host(seed["website"]) if seed.get("website") else None
    tried = set()
    for r in results:
        h = select_seeds.host(r["url"])
        if h in tried or h == dead or excluded(r["url"]) or not domain_matches_name(seed["name"], r["url"]):
            continue
        tried.add(h)
        home = f"https://{h}/"
        check = select_seeds.check_website(home)
        if check["status"] in select_seeds.ELIGIBLE:
            return check["final_url"], check
    return None, None


def enrich_from_web(client: OpenAI, model: str, seed: dict, reason: str, use_cache: bool) -> dict:
    """One restaurant through the web step. Returns a result shaped like enrich.enrich_one's, plus the outcome."""
    found = search(seed, use_cache)
    s = {**seed, "osm_website": seed.get("website"), "website": None,
         "website_check": {"status": reason, "final_url": None}}
    out = {"seed": s, "reason": reason, "query": found["query"], "searched_at": found["searched_at"],
           "found_by": "web_search", "outcome": "nothing_found", "site_status": "nothing_found",
           "fetched_at": found["searched_at"], "source_urls": [], "menu_urls": [], "pdf_menus": [],
           "model": None, "extraction": None, "coverage": None, "coverage_note": None}

    url, check = find_website(seed, found["results"])
    if url:
        s.update(website=url, website_check=check)
        own = enrich.enrich_one(client, model, s, use_cache)
        out.update({k: own[k] for k in ("site_status", "fetched_at", "source_urls", "menu_urls", "pdf_menus",
                                        "model", "extraction")}, downgrades=own.get("downgrades", []),
                   outcome="website_found", coverage="website", coverage_note="website found by web search")
        if own["extraction"] and own["extraction"]["is_restaurant_site"]:
            return out
        if own["extraction"]:  # the site found is someone else's: forget it, read other pages instead
            s.update(website=None, website_check={"status": reason, "final_url": None})
            out.update(outcome="nothing_found", coverage=None, coverage_note=None, extraction=None,
                       rejected_website=url, source_urls=[], menu_urls=[], pdf_menus=[])
            url = None

    site_host = select_seeds.host(url) if url else None
    pages = [{"url": r["url"], "text": r["text"]} for r in found["results"]
             if select_seeds.host(r["url"]) != site_host and not excluded(r["url"]) and about_restaurant(seed, r)][:MAX_PAGES]
    if not pages:
        return out
    site = {"pages": pages, "json_ld": [], "pdf_menus": []}
    try:
        raw = enrich.extract(client, model, s, site, WEB_INSTRUCTIONS)
    except Exception as e:
        out["site_status"] = f"extraction_failed: {type(e).__name__}: {str(e)[:120]}"
        return out
    extraction, downgrades = enrich.validate(raw, " ".join(p["text"] for p in pages))
    out.update(extraction=extraction, downgrades=downgrades, model=model, site_status="ok",
               source_urls=[p["url"] for p in pages], menu_urls=[p["url"] for p in pages], coverage="web",
               fetched_at=found["searched_at"], source_kind="web_page",
               outcome="website_found" if url else "web_pages",
               coverage_note=("website found by web search, but it can't be read, so details are from other pages"
                              if url else "no working website; details are from other web pages"))
    return out


def candidates(slug: str) -> list[tuple[dict, str]]:
    rest = json.loads((DATA_DIR / "seeds" / f"{slug}_not_selected.json").read_text())["restaurants"]
    return [({k: v for k, v in r.items() if k not in ("reason", "website_check")}, r["reason"])
            for r in rest if r.get("name") and r["reason"] in WEB_REASONS]


def due(entry: dict | None, retry_after: int) -> bool:
    if not entry or entry["outcome"] == "search_failed":
        return True
    return datetime.fromisoformat(entry["searched_at"]) < datetime.now(timezone.utc) - timedelta(days=retry_after)


def run(slug: str, limit: int = 25, retry_after: int = 30, use_cache: bool = False, only: list[str] | None = None) -> dict:
    for key in ("TAVILY_KEY", "OPEN_API_KEY"):
        if not os.environ.get(key):
            raise SystemExit(f"{key} missing from .env")
    model = os.environ.get("EXTRACT_MODEL", enrich.DEFAULT_MODEL)
    client = OpenAI(api_key=os.environ["OPEN_API_KEY"])
    out_file = WEB_DIR / f"{slug}.json"
    store = json.loads(out_file.read_text()) if out_file.exists() else {"restaurants": {}}
    done = store["restaurants"]

    pool = [(s, r) for s, r in candidates(slug) if (not only or s["name"] in only)]
    # Never searched first, then the oldest searches. With --use-cache: the cached ones, re-extracted.
    if use_cache:
        todo = [(s, r) for s, r in pool if (DATA_DIR / "pages" / f"web-{s['id']}.json").exists()]
        todo.sort(key=lambda x: done.get(x[0]["id"], {}).get("searched_at", ""))
    else:
        todo = [(s, r) for s, r in pool if only or due(done.get(s["id"]), retry_after)]
        todo.sort(key=lambda x: done.get(x[0]["id"], {}).get("searched_at", ""))
    todo = todo[:limit]
    print(f"{len(pool)} restaurants with no or a broken website; searching the web for {len(todo)} "
          f"({sum(s['id'] in done for s, _ in pool)} searched before)")

    def one(item):
        seed, reason = item
        try:
            return enrich_from_web(client, model, seed, reason, use_cache)
        except Exception as e:  # Tavily down, quota used up: try again next run
            return {"seed": seed, "reason": reason, "outcome": "search_failed", "searched_at": now(),
                    "error": f"{type(e).__name__}: {e}"[:200], "extraction": None}

    with ThreadPoolExecutor(max_workers=4) as ex:
        results = list(ex.map(one, todo))
    for r in results:
        done[r["seed"]["id"]] = r
        x = r["extraction"]
        detail = (f"{r['coverage']:<8} menu {len(x['menu']):<3} price {x['price_level']['value']:<7}"
                  + ("" if x["is_restaurant_site"] else " NOT-THIS-RESTAURANT") + (" CLOSED?" if x["appears_closed"] else "")
                  if x else r.get("error") or r.get("site_status", ""))
        print(f"  {r['seed']['name'][:28]:<28} {r['outcome']:<14} {detail}")

    store.update(neighborhood=json.loads((DATA_DIR / "seeds" / f"{slug}.json").read_text())["neighborhood"],
                 updated_at=now(), excluded_domains=EXCLUDED_DOMAINS)
    WEB_DIR.mkdir(exist_ok=True)
    out_file.write_text(json.dumps(store, indent=2, ensure_ascii=False))
    outcomes = [r["outcome"] for r in done.values()]
    print(f"Saved {out_file.relative_to(enrich.ROOT)}: {len(done)} searched so far, "
          + ", ".join(f"{o} {outcomes.count(o)}" for o in sorted(set(outcomes)))
          + f"; {sum(not due(done.get(s['id']), retry_after) for s, _ in pool)}/{len(pool)} up to date")
    return store


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("neighborhood", help="slug, e.g. mission")
    parser.add_argument("--limit", type=int, default=25, help="at most this many web searches per run")
    parser.add_argument("--retry-after", type=int, default=30, help="search again after this many days")
    parser.add_argument("--use-cache", action="store_true", help="reuse cached search results, re-run extraction only")
    parser.add_argument("--only", action="append", help="only this restaurant, by exact name (repeatable)")
    args = parser.parse_args()
    run(args.neighborhood, args.limit, args.retry_after, args.use_cache, args.only)
