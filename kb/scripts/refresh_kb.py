"""Rebuild the knowledge base from scratch for one or more neighborhoods.

Runs every step in order, so re-running it later refreshes the data:
  1. fetch_osm.py     restaurants from OpenStreetMap        -> kb/data/raw/
  2. select_seeds.py  website checks + selection             -> kb/data/seeds/
  3. enrich.py        read each restaurant's own website,    -> kb/data/enriched/
                      LLM fills a fixed schema and copies the menu (needs OPEN_API_KEY in .env)
  3b. web_enrich.py   restaurants with no or a broken        -> kb/data/web/
                      website: search the web for their site or other pages about them (needs TAVILY_KEY).
                      Keeps earlier results; each run searches up to --web more (0 skips this step).
  (3c. recheck_claims.py is not run here: steps 3 and 3b re-extract everything and apply the evidence rules.
       Run it on its own after a rule change, to re-ask only the group and diet claims.)
  4. build_kb.py      merge all neighborhoods                -> kb/data/restaurants.jsonl, seen.json, kb.sqlite

Usage:
  uv run kb/scripts/refresh_kb.py                       # default neighborhoods
  uv run kb/scripts/refresh_kb.py "Mission" "Hayes Valley" --target 30 --web 25
  uv run kb/scripts/refresh_kb.py --skip-fetch --use-cache   # re-extract only, from cached pages
"""

import argparse

import build_kb
import enrich
import fetch_osm
import select_seeds
import web_enrich

DEFAULT_NEIGHBORHOODS = ["Mission"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("neighborhoods", nargs="*", default=DEFAULT_NEIGHBORHOODS,
                        help="names as in kb/data/sf_neighborhoods.geojson")
    parser.add_argument("--target", type=int, default=30, help="restaurants to select per neighborhood")
    parser.add_argument("--web", type=int, default=25, help="web searches per neighborhood this run (0 = skip)")
    parser.add_argument("--retry-after", type=int, default=30, help="search a restaurant on the web again after this many days")
    parser.add_argument("--skip-fetch", action="store_true", help="keep the current map data and selection (steps 1-2)")
    parser.add_argument("--use-cache", action="store_true", help="re-read cached pages and searches instead of fetching")
    args = parser.parse_args()

    for name in args.neighborhoods:
        print(f"\n===== {name} =====")
        slug = fetch_osm.slugify(name)
        if not args.skip_fetch:
            fetch_osm.run(name)
            select_seeds.run(slug, args.target)
        enrich.run(slug, args.use_cache)
        if args.web:
            web_enrich.run(slug, args.web, args.retry_after, args.use_cache)
    print("\n===== Build =====")
    build_kb.main()


if __name__ == "__main__":
    main()
