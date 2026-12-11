# Knowledge base

Restaurants in San Francisco, built by scripts so the data can be refreshed at any time.

## Refresh

```bash
uv run kb/scripts/refresh_kb.py                          # default: Mission, up to 25 web searches
uv run kb/scripts/refresh_kb.py "Mission" "Hayes Valley"  # names as in sf_neighborhoods.geojson
uv run kb/scripts/refresh_kb.py --web 200                # search the web for every restaurant still to do
uv run kb/scripts/refresh_kb.py --skip-fetch --use-cache # re-extract only (after a prompt change), no fetching
```

Run it as often as you like. The web step (3b) keeps what it found in `data/web/<slug>.json` and each
run searches the restaurants not searched yet, then any searched more than 30 days ago (`--retry-after`).
`--web 0` skips it.

`refresh_kb.py` rebuilds everything at once. To refresh **with review** instead (what the app's
Knowledge Base tab does), use `review_kb.py`. It finds new restaurants (read from their websites),
changed details and closures, and holds them in `data/review/pending.json` until a person approves
or skips each one. Only approved changes are written to the seed and enriched files, followed by a
rebuild. Skipped proposals are remembered in `data/review/rejected.json`, and every decision is
logged in `data/review/history.jsonl`.

```bash
uv run kb/scripts/review_kb.py refresh --add 5   # propose up to 5 new restaurants, plus updates and removals
uv run kb/scripts/review_kb.py pending           # list what is waiting
```

Each step can also run on its own:

```bash
uv run kb/scripts/fetch_osm.py "Mission"      # step 1
uv run kb/scripts/select_seeds.py mission     # step 2
uv run kb/scripts/enrich.py mission           # step 3 (add --use-cache to re-run extraction without refetching)
uv run kb/scripts/web_enrich.py mission       # step 3b: no or broken website -> search the web (--limit, --use-cache)
uv run kb/scripts/recheck_claims.py mission   # step 3c: after a rule change, re-ask only the group and diet claims
uv run kb/scripts/build_kb.py                 # step 4: merge every neighborhood into the final files
```

Search it (the retriever agent's tool):

```bash
uv run kb/search.py --party 8 --diet halal --diet gluten_free
uv run kb/search.py --text "vegan sushi" --max-price '$$'
```

Step 3 needs `OPEN_API_KEY` in `.env` at the project root; step 3b also needs `TAVILY_KEY`. `EXTRACT_MODEL` in `.env` overrides the default model (`gpt-5.4-mini`).

## Pipeline

| Step | Script | Output | Source |
|---|---|---|---|
| Boundaries | (downloaded once by `fetch_osm.py`) | `data/sf_neighborhoods.geojson` | DataSF Analysis Neighborhoods |
| 1. Fetch | `fetch_osm.py` | `data/raw/osm_<slug>.json` | OpenStreetMap via Overpass API (ODbL) |
| 2. Select | `select_seeds.py` | `data/seeds/<slug>.json`, `data/seeds/<slug>_not_selected.json` | website checks |
| 3. Enrich | `enrich.py` | `data/enriched/<slug>.json` (page text cached in `data/pages/`, gitignored) | each restaurant's own website, LLM extraction, menu |
| 3b. Web | `web_enrich.py` | `data/web/<slug>.json` (search results cached in `data/pages/web-*.json`) | Tavily web search for restaurants with no or a broken website: their own site if found, else other pages about them |
| 3c. Re-check | `recheck_claims.py` | updates `good_for_groups` and the diets in `data/enriched/` and `data/web/` | the same cached pages; only records whose claim breaks the evidence rules (`--all` for every record) |
| 4. Build | `build_kb.py` | `data/restaurants.jsonl` (the KB), `data/excluded.json`, `data/seen.json` (everyone else on the map, and why), `data/kb.sqlite` (gitignored, rebuilt) | steps 1–3b |

Field meanings, why each is kept and what it costs to keep accurate: [FIELDS.md](FIELDS.md).

## Choices so far

- **OpenStreetMap, not Google Places or Yelp.** OSM's license allows bulk storage with attribution; Google's and Yelp's terms restrict keeping their data.
- **Bounding-box query plus a local boundary check.** Sending the exact neighborhood polygon to Overpass overloaded the public servers. A rectangle query is cheap, and `fetch_osm.py` applies the exact DataSF boundary locally.
- **The restaurant's own website comes first.** It is how we verify and enrich a record. Nothing is thrown away: every other restaurant goes into `*_not_selected.json` with its reason, and `seen.json` lists all of them for the Knowledge Base tab.
- **No or a broken website: search the web (step 3b).** First for the restaurant's own site: a result counts only if its registered domain carries the whole name or its first distinctive word ("Murales Wine Bar" needs `murales`, so `starwinelist.com` doesn't count, nor does `puerto-alegre.hub.biz`). If none is found, or it can't be read, the same extraction runs over other pages about the restaurant (ordering, menu, listing, news). Each page must name the restaurant and its street number, and every claim and dish must still be found in the text. These records get coverage `web`, ranked below a restaurant's own site.
- **Some sites are never searched.** Google, Yelp and Tripadvisor (terms forbid keeping their data), Apple Maps, and login-walled social sites are excluded in the query and again in code (`web_enrich.EXCLUDED_DOMAINS`).
- **Menus are kept.** Each dish is copied as listed (section, name, price, description), and code drops any dish whose name is not on the page. Linked PDF menus are kept as links.
- **Website status is a freshness signal.** `domain_gone` (DNS failure) strongly suggests the restaurant has closed. `broken_link`, `unreachable` and `server_error` only mean "check again", not "closed".
- **A website must stay on its own domain.** Sites that redirect elsewhere are set aside for manual review. In Mission, 2 of 5 were expired domains now serving gambling spam (including La Taqueria's old domain), which a plain "does it load" check would have passed.
- **Respect robots.txt and bot blocks.** Blocked sites keep their OSM data only; we don't disguise the scraper.
- **A quote must be about the claim, not just on the page** (`scripts/evidence_rules.py`, shared with the
  agents' analyzer). "Good for groups: yes" needs a line about seating or booking a group: catering, party
  trays, events and "family style" don't count. A diet level needs a dish or statement that names the diet,
  not just the menu's label key ("V = vegan"). `enrich.validate` applies the rules to every extraction and
  `build_kb.py` applies them again to what is stored. Before these rules, 38 of 60 "yes" group claims
  and 25 of 132 diet levels failed them. `recheck_claims.py` re-asked only those claims over the cached pages,
  which recovered real evidence where the page had it (Cha-Ya: "20% gratuity will be added for parties of 6 or
  more"). Now 36 records have a group "yes" and 114 diet levels are set, all passing; no other field changed.
- **Extraction never guesses.** The LLM answers only from the restaurant's own pages, says "unknown" otherwise, and must quote the page for price and dietary claims. `gpt-5.4-mini` because this is reading and form-filling, not reasoning; the model is a setting so evals can compare models.
- **Search excludes only what the data rules out.** An evidenced "no gluten-free" or "max party of four" removes a restaurant, with the reason returned for the trace. Unknowns are kept and flagged, so the agent can check them on the web.
- **SQLite with SQL filters and FTS5 keyword search, no embeddings yet.** A few hundred records don't need a vector store; embeddings get added only if an eval shows keyword search missing good matches.
- **Keyword search is used for dishes.** The query writer picks dishes from everything the group wrote (the "special requirements" note, a cuisine that is really a dish); BM25 over menus, highlights and descriptions ranks the restaurants that have them first. Code keeps a match only when every word of the dish is in one menu item ("birria" and "tacos" in two different dishes don't count), and a dish never excludes a restaurant: about 45% of records have no menu stored, so for them the dish is `unverified`.
- **At most 4 restaurants per cuisine** in the selection, so Mission's many taquerias don't crowd everything else out.

## Known limits

- OSM tags only say whether a place is open, not whether it suits groups. Group-friendliness has to come from step 3.
- A parked or for-sale domain on the same domain still returns 200, so step 2 can't detect it. Step 3's `is_restaurant_site` check catches it.
- PDF menus and menus rendered only with JavaScript are not read yet; those restaurants get `unknown` for menu fields (PDF menus are linked).
- Page text is capped at 12,000 characters per page, so long menus are cut short.
- Menus and prices from delivery apps (DoorDash, Grubhub, Uber Eats) are usually higher than in the restaurant. Their terms also restrict reuse, so add them to `EXCLUDED_DOMAINS` if that matters for your use.
- `refresh_kb.py` (without `--skip-fetch`) re-runs selection, so restaurants added through the review flow can drop out until they are selected again.
