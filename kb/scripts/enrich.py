"""Step 3 of the knowledge base: enrich selected restaurants from their own websites.

For each restaurant in kb/data/seeds/<slug>.json:
1. Respect robots.txt. If the site disallows us or blocks bots (401/403/429), skip it and keep
   the OSM data only. We do not disguise the scraper to get around a block.
2. Fetch the homepage and up to MAX_MENU_PAGES pages that look like menus. Keep any schema.org
   JSON-LD (structured price/hours/cuisine many restaurant sites embed). PDF menus are noted
   but not read yet.
3. Ask an LLM to fill a fixed schema from that text only. Anything not stated is "unknown",
   and price and dietary claims must quote the page as evidence. The menu is copied as listed
   (section, dish, price); code drops any dish whose name is not on the page.
4. Cache page text in kb/data/pages/ (gitignored) so extraction can be re-run after a prompt
   change without fetching every site again (use --use-cache).

Output: kb/data/enriched/<slug>.json

Usage: uv run kb/scripts/enrich.py mission [--use-cache] [--only "La Taqueria"]
Needs OPEN_API_KEY in .env. Model: EXTRACT_MODEL in .env, default below.
"""

import argparse
import json
import os
import re
import ssl
import urllib.error
import urllib.request
import urllib.robotparser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal
from urllib.parse import urljoin, urlparse

import certifi
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from openai import OpenAI
from pydantic import BaseModel, Field

import evidence_rules  # kb/scripts/evidence_rules.py

ROOT = Path(__file__).resolve().parent.parent.parent
DATA_DIR = ROOT / "kb" / "data"
load_dotenv(ROOT / ".env")

SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())
USER_AGENT = "sf-restaurant-planner-kb/0.1"
DEFAULT_MODEL = "gpt-5.4-mini"
MAX_MENU_PAGES = 2
MAX_MENU_ITEMS = 120
MAX_CHARS_PER_PAGE = 12_000
MENU_WORDS = re.compile(r"menu|food|dinner|lunch|brunch|eat|carta", re.I)
# A closure claim must say it is for good: a bare "Closed" is usually one day in the opening hours.
CLOSED_FOR_GOOD = re.compile(r"permanent|for good|closed (its|their|our) doors|ha(s|ve) (now )?closed|shut(tered| down| its)|"
                             r"out of business|no longer open|closing (its|our) doors|stängd", re.I)
MENU_HOSTS = ("toasttab.com", "square.site", "squareup.com", "popmenu.com", "clover.com", "chownow.com")

# ---------------------------------------------------------------- schema the LLM fills

Tri = Literal["yes", "no", "unknown"]
DietLevel = Literal["dedicated", "many_options", "some_options", "none", "unknown"]
QUOTE = "Short verbatim quote copied from the text that supports the value. Null if the value is unknown."


class Style(BaseModel):
    value: Literal["counter_service", "casual_sit_down", "upscale_sit_down", "unknown"]
    evidence: str | None = Field(description=QUOTE)


class YesNo(BaseModel):
    value: Tri
    evidence: str | None = Field(description=QUOTE)


class Diet(BaseModel):
    level: DietLevel = Field(description="dedicated = whole menu (e.g. a vegan restaurant); many/some = labeled dishes; "
                                         "none = the page explicitly says it is not offered; unknown = not stated.")
    evidence: str | None = Field(description=QUOTE + " E.g. a dish labeled '(GF)'.")


class MenuItem(BaseModel):
    section: str | None = Field(description="Menu section exactly as written, e.g. 'Burritos'. Null if none.")
    name: str = Field(description="Dish name exactly as written on the menu.")
    price: float | None = Field(description="Price in dollars as listed. Null if not listed, a range or market price.")
    description: str | None = Field(description="The menu's own short description of the dish, if any. Null otherwise.")


class Extraction(BaseModel):
    is_restaurant_site: bool = Field(description="False if the page is parked, for sale, spam, or not this restaurant.")
    appears_closed: bool = Field(description="True only if the page says the restaurant has closed permanently.")
    closed_evidence: str | None = Field(description=QUOTE)
    description: str | None = Field(description="1-2 neutral sentences: what kind of place this is. From the page only.")
    main_course_prices: list[float] = Field(description="Prices of main dishes / entrees exactly as listed, up to 15. "
                                                        "Exclude sides, drinks, desserts, add-ons. Empty if none listed.")
    stated_price_range: YesNo | None = Field(description="Only if the site itself states a price range like '$$' "
                                                         "(e.g. schema.org priceRange). value = 'yes', evidence = the quote.")
    service_style: Style = Field(description="counter_service = order at a counter/window; casual/upscale_sit_down = table service.")
    good_for_groups: YesNo = Field(description="yes only if the page says they seat or book groups: large parties, "
                                               "parties of N, private dining, group reservations, 'good for groups'. "
                                               "Catering, party trays, events, 'serves 6' and family-style sharing "
                                               "are not seating. no if it states a small party limit.")
    takes_reservations: YesNo
    vegetarian: Diet
    vegan: Diet
    gluten_free: Diet
    halal: Diet
    allergen_notes: str | None = Field(description="Verbatim allergy statement from the page, if any.")
    menu_highlights: list[str] = Field(description="Up to 8 signature or representative dishes, as named on the menu.")
    menu: list[MenuItem] = Field(description=f"The menu as listed in the text, in order, up to {MAX_MENU_ITEMS} dishes "
                                             "(drinks included only if listed with the food). Empty if no menu is in the text.")
    hours_text: str | None = Field(description="Opening hours exactly as written on the page.")
    phone_on_site: str | None


RULES = """Rules:
- Use only the text provided. Never use outside knowledge about the restaurant.
- If something is not stated, answer "unknown" (or null / empty). Guessing is worse than unknown.
- "none" / "no" are claims too: use them only when the page explicitly says so, with a quote.
- Every non-unknown value needs evidence: a short quote copied exactly from the text (no paraphrase).
- Dietary levels: only count dishes that are labeled or clearly described (e.g. "(V)", "vegan", "gluten-free").
  A dish being vegetarian by its ingredients alone does not count, except for a fully vegetarian/vegan restaurant.
  Quote a labeled dish ("Veggie Burrito (V)"), not the menu's key to its labels ("V = vegan"): the key alone
  does not show that any dish has the label.
- Halal: only if the page says halal explicitly.
- Menu: copy dishes as written (name, price, section). Never invent, translate or tidy dish names."""
INSTRUCTIONS = "You extract facts about one restaurant from the text of its own website.\n" + RULES

# ---------------------------------------------------------------- code-enforced rules
# The prompt asks for evidence; this code checks it. A claim whose quote is missing or cannot be
# found in the page text is downgraded to unknown, and every downgrade is logged.


def normalize(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9$.]+", " ", text.lower()).split())


def quote_found(quote: str | None, source: str) -> bool:
    if not quote:
        return False
    fragments = [normalize(f) for f in re.split(r"\.\.\.|…", quote)]
    fragments = [f for f in fragments if len(f) >= 3]
    return bool(fragments) and all(f in source for f in fragments)


def price_level(prices: list[float]) -> str | None:
    """$ < 15 <= $$ < 30 <= $$$ < 50 <= $$$$, by the median main course.
    Prices over 5x the lower quartile are dropped: catering trays ($450, $900 next to $16 sausages at
    Rosamunde) made a sausage grill $$$$. The quartile, not the cheapest price, so one $4 side listed
    among the mains doesn't cut real mains. A tasting-menu-only restaurant keeps its prices."""
    prices = sorted(p for p in prices if 3 <= p <= 500)
    if not prices:
        return None
    prices = [p for p in prices if p <= 5 * prices[len(prices) // 4]]
    median = prices[len(prices) // 2]
    return "$" if median < 15 else "$$" if median < 30 else "$$$" if median < 50 else "$$$$"


def rule_downgrades(out: dict) -> list[str]:
    """The evidence rules (evidence_rules.py, shared with the agents): the quote must be about the claim.
    A group "yes" must speak of seating or booking a group, and a diet level must name the diet with a
    dish, not a legend. Changes `out` in place; returns what it downgraded. (Before this, 38 of 60 "good
    for groups" records rested on catering or event lines, and 25 of 130 diet levels on unlabeled dishes
    such as "pupusas"; the analyzer then quoted them as facts. See improvement.md.)"""
    downgrades = []
    g = out["good_for_groups"]
    if g["value"] == "yes" and (why := evidence_rules.party(g["evidence"] or "")):
        downgrades.append(f"good_for_groups=yes ({why}: {g['evidence']!r})")
        out["good_for_groups"] = {"value": "unknown", "evidence": None}
    for d in ("vegetarian", "vegan", "gluten_free", "halal"):
        item = out[d]
        if item["level"] != "unknown" and (why := evidence_rules.diet(f"diet_{d}", item["evidence"] or "")):
            downgrades.append(f"{d}={item['level']} ({why}: {item['evidence']!r})")
            out[d] = {"level": "unknown", "evidence": None}
    return downgrades


def validate(x: Extraction, source_text: str) -> tuple[dict, list[str]]:
    source = normalize(source_text)
    out, downgrades = x.model_dump(), []

    def check(field: str, key: str, unknown: str = "unknown"):
        item = out[field]
        if item[key] != unknown and not quote_found(item["evidence"], source):
            downgrades.append(f"{field}={item[key]} (evidence {'not found on page' if item['evidence'] else 'missing'})")
            out[field] = {key: unknown, "evidence": None}

    for field in ("service_style", "good_for_groups", "takes_reservations"):
        check(field, "value")
    for field in ("vegetarian", "vegan", "gluten_free", "halal"):
        check(field, "level")
    downgrades += rule_downgrades(out)
    # Menu: a dish whose name is not on the page is dropped (a price on its own cannot be checked).
    menu = [m for m in out["menu"] if quote_found(m["name"], source)][:MAX_MENU_ITEMS]
    if len(menu) < len(out["menu"]):
        downgrades.append(f"menu: {len(out['menu']) - len(menu)} dishes not found on page, dropped")
    out["menu"] = menu
    if out["appears_closed"] and not quote_found(out["closed_evidence"], source):
        downgrades.append("appears_closed (evidence not found)")
        out["appears_closed"], out["closed_evidence"] = False, None
    elif out["appears_closed"] and not CLOSED_FOR_GOOD.search(out["closed_evidence"] or ""):
        downgrades.append(f"appears_closed (evidence does not say closed for good: {out['closed_evidence']!r})")
        out["appears_closed"], out["closed_evidence"] = False, None

    # Price level is computed, not judged: menu prices first, then the site's own stated range.
    level, basis = price_level(out["main_course_prices"]), None
    if level:
        basis = f"median of {len(out['main_course_prices'])} main-course prices on the menu"
    elif out["stated_price_range"] and quote_found(out["stated_price_range"]["evidence"], source):
        found = re.search(r"\${1,4}", out["stated_price_range"]["evidence"])
        level, basis = (found.group(0), "price range stated by the site") if found else (None, None)
    out["price_level"] = {"value": level or "unknown", "basis": basis}
    return out, downgrades

# ---------------------------------------------------------------- fetching


def http_get(url: str, timeout: int = 15) -> tuple[int | None, str, str]:
    """Returns (status, final_url, body). Status None means a network error."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=SSL_CONTEXT) as resp:
            ctype = resp.headers.get("Content-Type", "")
            body = resp.read(3_000_000)
            text = body.decode(resp.headers.get_content_charset() or "utf-8", errors="replace") if "html" in ctype or "text" in ctype else ""
            return resp.status, resp.url, text
    except urllib.error.HTTPError as e:
        return e.code, url, ""
    except Exception:
        return None, url, ""


def robots_allows(url: str) -> bool:
    parsed = urlparse(url)
    status, _, body = http_get(f"{parsed.scheme}://{parsed.netloc}/robots.txt", timeout=10)
    if status != 200:
        return True  # no robots.txt (or unreadable) means no restrictions stated
    rp = urllib.robotparser.RobotFileParser()
    rp.parse(body.splitlines())
    return rp.can_fetch(USER_AGENT, url)


def page_text(html: str) -> tuple[str, list[dict]]:
    soup = BeautifulSoup(html, "html.parser")
    json_ld = []
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            json_ld.append(json.loads(tag.string or ""))
        except json.JSONDecodeError:
            pass
    for tag in soup(["script", "style", "noscript", "svg", "iframe"]):
        tag.decompose()
    text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
    return text[:MAX_CHARS_PER_PAGE], json_ld


def menu_links(html: str, base_url: str) -> tuple[list[str], list[str]]:
    """Links that look like menus: (html pages to fetch, pdf links noted but not read)."""
    soup = BeautifulSoup(html, "html.parser")
    site = urlparse(base_url).netloc.removeprefix("www.")
    pages, pdfs = [], []
    for a in soup.find_all("a", href=True):
        href = urljoin(base_url, a["href"]).split("#")[0]
        host = urlparse(href).netloc.removeprefix("www.")
        if not href.startswith("http") or not MENU_WORDS.search(a.get_text(" ") + " " + href):
            continue
        if host != site and not host.endswith(MENU_HOSTS):
            continue
        target = pdfs if href.lower().endswith(".pdf") else pages
        if href not in target and href.rstrip("/") != base_url.rstrip("/"):
            target.append(href)
    return pages[:MAX_MENU_PAGES], pdfs


def fetch_site(seed: dict) -> dict:
    """Fetch homepage + menu pages. Returns a cache record (also used when nothing could be read)."""
    url = seed["website_check"]["final_url"]
    record = {"id": seed["id"], "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
              "pages": [], "pdf_menus": [], "json_ld": [], "status": "ok"}
    if seed["website_check"]["status"] == "blocks_bots":
        return {**record, "status": "skipped_blocks_bots"}
    if not robots_allows(url):
        return {**record, "status": "skipped_robots_txt"}

    status, final_url, html = http_get(url)
    if not html:
        return {**record, "status": f"homepage_failed_{status}"}
    text, json_ld = page_text(html)
    record["pages"].append({"url": final_url, "text": text})
    record["json_ld"] += json_ld

    pages, record["pdf_menus"] = menu_links(html, final_url)
    for link in pages:
        if not robots_allows(link):
            continue
        status, final, html = http_get(link)
        if html:
            text, json_ld = page_text(html)
            record["pages"].append({"url": final, "text": text})
            record["json_ld"] += json_ld

    if sum(len(p["text"]) for p in record["pages"]) < 300 and not record["json_ld"]:
        record["status"] = "too_little_text"  # usually a site that renders everything with JavaScript
    return record


# ---------------------------------------------------------------- extraction


def extract(client: OpenAI, model: str, seed: dict, site: dict, instructions: str = INSTRUCTIONS) -> Extraction:
    parts = [f"Restaurant: {seed['name']} ({seed['address'] or 'address unknown'})"]
    if site["json_ld"]:
        parts.append("Structured data embedded in the site (schema.org JSON-LD):\n" + json.dumps(site["json_ld"])[:4000])
    for p in site["pages"]:
        parts.append(f"--- Page: {p['url']} ---\n{p['text']}")
    if site["pdf_menus"]:
        parts.append("Note: the site links PDF menus that were not read: " + ", ".join(site["pdf_menus"][:3]))
    response = client.responses.parse(
        model=model,
        instructions=instructions,
        input="\n\n".join(parts),
        text_format=Extraction,
    )
    return response.output_parsed


def enrich_one(client: OpenAI, model: str, seed: dict, use_cache: bool) -> dict:
    cache_file = DATA_DIR / "pages" / f"{seed['id']}.json"
    if use_cache and cache_file.exists():
        site = json.loads(cache_file.read_text())
    else:
        site = fetch_site(seed)
        cache_file.write_text(json.dumps(site, ensure_ascii=False))

    result = {"seed": seed, "site_status": site["status"], "fetched_at": site["fetched_at"],
              "source_urls": [p["url"] for p in site["pages"]], "menu_urls": [p["url"] for p in site["pages"][1:]],
              "pdf_menus": site["pdf_menus"],
              "model": None, "extraction": None}
    if site["status"] == "ok":
        try:
            raw = extract(client, model, seed, site)
            source_text = " ".join(p["text"] for p in site["pages"]) + " " + json.dumps(site["json_ld"])
            result["extraction"], result["downgrades"] = validate(raw, source_text)
            result["model"] = model
        except Exception as e:
            result["site_status"] = f"extraction_failed: {type(e).__name__}: {str(e)[:120]}"
    return result


def run(slug: str, use_cache: bool = False, only: list[str] | None = None) -> Path:
    if not os.environ.get("OPEN_API_KEY"):
        raise SystemExit("OPEN_API_KEY missing from .env")
    model = os.environ.get("EXTRACT_MODEL", DEFAULT_MODEL)
    client = OpenAI(api_key=os.environ["OPEN_API_KEY"])
    seeds = json.loads((DATA_DIR / "seeds" / f"{slug}.json").read_text())
    restaurants = [s for s in seeds["restaurants"] if not only or s["name"] in only]
    (DATA_DIR / "pages").mkdir(exist_ok=True)

    print(f"Enriching {len(restaurants)} restaurants with {model}{' (cached pages)' if use_cache else ''}...")
    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(lambda s: enrich_one(client, model, s, use_cache), restaurants))

    out = DATA_DIR / "enriched" / f"{slug}.json"
    out.parent.mkdir(exist_ok=True)
    shown = results
    if only and out.exists():  # --only re-does some restaurants: keep everyone else's results (it used to drop them)
        redone = {r["seed"]["id"]: r for r in results}
        kept = json.loads(out.read_text())["restaurants"]
        results = [redone.pop(r["seed"]["id"], r) for r in kept] + list(redone.values())
    out.write_text(json.dumps({"neighborhood": seeds["neighborhood"], "model": model,
                               "restaurants": results}, indent=2, ensure_ascii=False))

    for r in shown:
        x = r["extraction"]
        line = (f"price {x['price_level']['value']:<7} {x['service_style']['value']:<16} groups {x['good_for_groups']['value']:<7} "
                f"V {x['vegetarian']['level'][:4]:<4} VG {x['vegan']['level'][:4]:<4} GF {x['gluten_free']['level'][:4]:<4} "
                f"H {x['halal']['level'][:4]:<4} {len(r['source_urls'])}pg menu {len(x['menu'])}"
                + (f" [{len(r['downgrades'])} downgraded]" if r.get("downgrades") else "")
                + (" CLOSED?" if x["appears_closed"] else "") + ("" if x["is_restaurant_site"] else " NOT-A-RESTAURANT-SITE")
                if x else r["site_status"])
        print(f"  {r['seed']['name'][:26]:<26} {line}")
    print(f"Saved {out.relative_to(ROOT)}")
    return out


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("neighborhood", help="slug, e.g. mission")
    parser.add_argument("--use-cache", action="store_true", help="reuse kb/data/pages/ instead of fetching again")
    parser.add_argument("--only", action="append", help="only this restaurant, by exact name (repeatable); "
                                                        "the others keep their stored results")
    args = parser.parse_args()
    run(args.neighborhood, args.use_cache, args.only)
