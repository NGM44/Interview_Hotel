"""Step 2 of the knowledge base: choose which restaurants to enrich.

Rules, in order:
1. Keep restaurants that have a name, a cuisine and a website. Without a website we can
   neither verify a restaurant nor enrich it (the brief asks for website + phone).
2. Check each website once. Only "ok" and "blocks_bots" sites are eligible:
     ok            2xx/3xx
     blocks_bots   401/403/429, the site exists but refuses scripts
     broken_link   404/410, OSM's link is stale; the restaurant may still be open
     server_error  5xx, try again later
     unreachable   timeout or TLS error, try again later
     domain_gone   DNS lookup fails, the strongest sign the restaurant has closed
     redirected_offsite  the site sends us to a different domain. Kept out of automatic
                   enrichment: in Mission 2 of 5 such sites were expired domains now
                   serving gambling spam (e.g. La Taqueria's old domain). Review by hand.
3. Rank by how well each record is already tagged (phone, hours, recent OSM check date)
   and take the best, at most MAX_PER_CUISINE per cuisine so one cuisine can't dominate.

Outputs, in kb/data/seeds/:
  <neighborhood>.json               the restaurants selected for enrichment
  <neighborhood>_not_selected.json  every other restaurant, with the reason (kept for later,
                                    e.g. finding missing websites with web search)

Usage: uv run kb/scripts/select_seeds.py mission [--target 30]
"""

import argparse
import json
import socket
import ssl
import urllib.error
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

import certifi

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())
USER_AGENT = "sf-restaurant-planner-kb/0.1"
MAX_PER_CUISINE = 4
ELIGIBLE = {"ok", "blocks_bots"}


def first(tags: dict, *keys: str):
    return next((tags[k] for k in keys if tags.get(k)), None)


def to_seed(element: dict, neighborhood: str) -> dict:
    """Flatten an OSM element into the fields we care about. Anything absent stays None."""
    t = element["tags"]
    point = element.get("center") or element
    street = " ".join(x for x in [t.get("addr:housenumber"), t.get("addr:street")] if x)
    return {
        "id": f"osm-{element['type']}-{element['id']}",
        "name": t.get("name"),
        "neighborhood": neighborhood,
        "address": f"{street}, San Francisco, CA {t.get('addr:postcode', '')}".strip() if street else None,
        "lat": point["lat"],
        "lon": point["lon"],
        "website": first(t, "website", "contact:website"),
        "phone": first(t, "phone", "contact:phone"),
        "cuisines": [c.strip() for c in t["cuisine"].split(";")] if t.get("cuisine") else [],
        "opening_hours_osm": t.get("opening_hours"),
        "diet_osm": {k.removeprefix("diet:"): v for k, v in t.items() if k.startswith("diet:")},
        "osm_check_date": first(t, "check_date", "survey:date"),
    }


def host(url: str) -> str:
    return (urlparse(url).hostname or "").removeprefix("www.")


def check_website(url: str) -> dict:
    """One GET per site. Returns a status class (see module docstring) and where it ended up."""
    if not url.startswith("http"):
        url = "https://" + url
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=15, context=SSL_CONTEXT) as resp:
            status = "ok" if host(resp.url) == host(url) else "redirected_offsite"
            return {"status": status, "http": resp.status, "final_url": resp.url}
    except urllib.error.HTTPError as e:
        status = ("blocks_bots" if e.code in (401, 403, 429) else
                  "broken_link" if e.code in (404, 410) else
                  "server_error" if e.code >= 500 else "broken_link")
        return {"status": status, "http": e.code, "final_url": url}
    except urllib.error.URLError as e:
        status = "domain_gone" if isinstance(e.reason, socket.gaierror) else "unreachable"
        return {"status": status, "http": None, "final_url": url, "error": str(e.reason)[:100]}
    except Exception as e:  # read timeout, connection reset
        return {"status": "unreachable", "http": None, "final_url": url, "error": f"{type(e).__name__}: {e}"[:100]}


def score(seed: dict) -> tuple:
    """Higher is better: already has phone, has hours, checked recently in OSM."""
    return (seed["phone"] is not None, seed["opening_hours_osm"] is not None, seed["osm_check_date"] or "")


def run(slug: str, target: int = 30) -> tuple[Path, Path]:
    raw = json.loads((DATA_DIR / "raw" / f"osm_{slug}.json").read_text())
    seeds = [to_seed(e, raw["neighborhood"]) for e in raw["elements"]]
    not_selected = []

    candidates = []
    for s in seeds:
        missing = [f for f in ("name", "website") if not s[f]] + ([] if s["cuisines"] else ["cuisine"])
        if missing:
            not_selected.append({**s, "reason": "missing_" + "_".join(missing)})
        else:
            candidates.append(s)
    print(f"{len(seeds)} restaurants, {len(candidates)} have name + cuisine + website")

    print(f"Checking {len(candidates)} websites...")
    with ThreadPoolExecutor(max_workers=8) as pool:
        checks = list(pool.map(lambda s: check_website(s["website"]), candidates))
    eligible = []
    for s, check in zip(candidates, checks):
        s["website_check"] = check
        if check["status"] in ELIGIBLE:
            eligible.append(s)
        else:
            not_selected.append({**s, "reason": "website_" + check["status"]})
    print("  " + ", ".join(f"{k}: {v}" for k, v in Counter(c["status"] for c in checks).most_common()))

    eligible.sort(key=score, reverse=True)
    selected, per_cuisine = [], Counter()
    for s in eligible:
        cuisine = s["cuisines"][0]
        if per_cuisine[cuisine] < MAX_PER_CUISINE and len(selected) < target:
            selected.append(s)
            per_cuisine[cuisine] += 1
        else:
            not_selected.append({**s, "reason": "not_picked_yet"})

    out_dir = DATA_DIR / "seeds"
    out_dir.mkdir(exist_ok=True)
    meta = {"neighborhood": raw["neighborhood"], "osm_fetched_at": raw["fetched_at"], "license": raw["license"]}
    selected_file = out_dir / f"{slug}.json"
    selected_file.write_text(json.dumps({**meta, "selection_rule": __doc__.split("Outputs")[0].strip(),
                                         "restaurants": selected}, indent=2, ensure_ascii=False))
    rest_file = out_dir / f"{slug}_not_selected.json"
    rest_file.write_text(json.dumps({**meta, "restaurants": not_selected}, indent=2, ensure_ascii=False))

    print(f"\nSelected {len(selected)} -> {selected_file.relative_to(DATA_DIR.parent.parent)}")
    for s in selected:
        note = " (blocks bots)" if s["website_check"]["status"] == "blocks_bots" else ""
        print(f"  {s['name']:<32} {','.join(s['cuisines'])}{note}")
    print(f"\nNot selected {len(not_selected)} -> {rest_file.relative_to(DATA_DIR.parent.parent)}")
    for reason, n in Counter(r["reason"] for r in not_selected).most_common():
        print(f"  {reason:<34} {n}")
    return selected_file, rest_file


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("neighborhood", help="slug used by fetch_osm.py, e.g. mission")
    parser.add_argument("--target", type=int, default=30)
    args = parser.parse_args()
    run(args.neighborhood, args.target)
