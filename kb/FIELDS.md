# Knowledge-base fields

One record per restaurant in `kb/data/restaurants.jsonl`. Every claim beyond the basics carries its
evidence (a quote from the restaurant's own site, verified by code to appear there) or is `unknown`.

## Basics (required by the brief)

| Field | Source | Notes |
|---|---|---|
| `name`, `address`, `lat`/`lon`, `neighborhood` | OpenStreetMap; neighborhood from DataSF boundaries | Rarely change. |
| `website` | OpenStreetMap, then checked; if missing or broken, found by web search (step 3b) | Must load **and stay on its own domain**. 3 of the Mission's old domains now serve spam. `null` when no working site was found; a dead link is never stored as the website. |
| `phone` | OpenStreetMap, else the restaurant's site | Normalized to `+1 415-555-0100`. |

## Beyond the basics: why we keep each field, and what it costs

| Field | Why keep it | Cost to keep accurate | Refresh |
|---|---|---|---|
| `cuisines` | Main filter for the cuisine question | Low. Cuisine rarely changes. | OSM, each refresh |
| `price_level` (+ `basis`) | Budget question | Medium. Menu prices drift with inflation, but the $ band rarely moves. Computed from the median main-course price, or the site's own stated range. Known weakness: menus priced per piece (sushi) come out too cheap. | Each refresh |
| `service_style` | Style question (counter vs sit-down vs upscale) | Low once known, but often not stated on the site. | Each refresh |
| `good_for_groups` | The product plans for groups; a "max party of four" rules a place out | Medium. Policies change and are often not online. `no` excludes a restaurant for 5+ people, `unknown` is flagged for checking. `yes` needs a quote about seating or booking a group; catering, events and "family style" are not enough (`scripts/evidence_rules.py`). | Each refresh |
| `takes_reservations` | Large groups usually need a booking | Medium, same as above. | Each refresh |
| `dietary.vegetarian / vegan / gluten_free / halal` | Dietary question; hard rules in the brief's test case | **High.** Menus change, and labels are inconsistent. Only labeled dishes count, and the quote must name the diet: a dish name alone ("pupusas") or the menu's label key ("V = vegan") is not enough. `none` needs a quote, so a missing label never becomes "no". | Each refresh; the agent rechecks on the web when a diet is required and unknown |
| `allergen_notes` | Shows the restaurant's own allergy statement | Low to collect, **but we never treat it as a guarantee**. The agent always tells people to confirm allergies with the restaurant. | Each refresh |
| `hours` (`osm`, `website_text`, each with a check date) | Date and time question | **Highest.** Hours change often and on holidays. Treated as unverified if older than 30 days; holidays always go to the web. | Each refresh, plus live web check by the agent |
| `description`, `menu_highlights` | Keyword search and explaining a pick in plain words | Medium. Dishes rotate; stale highlights mislead little. | Each refresh |
| `menu` (`items` with section, name, price, description; `pages`; `pdf_links`; `checked`) | Lets people see what they would eat and what it costs; dishes feed keyword search | **High.** Dishes and prices change often, and delivery-app prices run high. Every dish name is checked against the page; prices are as listed on the date in `checked`. | Each refresh |
| `coverage` | Tells the agent how much to trust the record: `website` (its own site, possibly found by web search), `web` (other pages about it) or `osm_only`; `coverage_note` says which | Free | Each refresh |
| `sources`, `last_checked` | Anyone can verify a claim; drives the freshness rule | Free, written by the pipeline | Each refresh |

## Deliberately not kept

| Field | Why not |
|---|---|
| Ratings and reviews | Google and Yelp terms forbid storing them; ratings are also a weak signal for group fit. The agent can mention them from live search, with the source. |
| Allergen safety | No website can guarantee it. Stored only as the restaurant's own statement. |
| Photos | Not needed for the decision, and copyrighted. |

## Unknowns

`unknown` means the restaurant's own site does not say. Search never drops a restaurant for an
unknown; it lists the unknowns per result (`unverified`) so the retriever can decide what to check on
the web, or tell the person it could not verify.
