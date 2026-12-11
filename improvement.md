# Improvements from the evals and OE results

2026-12-11. I read every stored result: 12 eval runs (`evals/results/`), 5 LLM-judge runs
(`evals/judge/results/`), 25 OE-tagged live traces (`traces/`) and the 66 regression tests. Then I fixed
the places where the system kept failing. This note covers what the results showed, what changed and why,
what it measured afterwards, and what is still open.

## TL;DR

| | Before | After |
|---|---|---|
| Analyzer claims the judge rejects or calls weak (new runs) | 25 of 119 recent claims (21%); party alone 13 of 26 | 2 of 36 (6%); party 0 of 5 |
| Model-written reports passing the report judge, **same briefs** | 2/20 | 14/20 (16–18 of 22 on two replays, ±2 noise) |
| Model-written reports passing the report judge, live eval runs | 2/20 | 12/16 (4/5 on the final code) |
| Eval suite (code checks) | `picks_have_contact` failed every birria run | 8/9 runs pass; the 1 failure is Tavily out of credits (honest) |
| Tavily calls made after the key is refused | 25 per run, all failing | 1–5, then the web lanes stop and the notes say why |
| Regression tests | 66 | 78, all passing |
| Knowledge-base group / diet claims that fail the evidence rules (round 2) | 38 of 60 / 25 of 132 | 0 of 36 / 0 of 114, no other field changed |
| Eval suite with the web lanes on (round 2) | | **20/20 runs, 320/320 checks**; judge supports 71 of 74 claims |

The main finding: **code checks passed, but the judge kept failing the same things.** The OE grade of
the latest live traces was 9/10 to 10/10 while the judge failed 18 of 22 reports and rejected half the party
claims. The judge only reported these problems; nothing in the pipeline stopped them. Most of the fix
moves what the judge keeps finding into code that runs on every request.

## What the results showed

### 1. Evidence that is on the page, but not about the requirement (analyzer)

`quote_found` proves a quote appears in the source. Nothing checked that it says what the match claims.
Judge run `20261211-141604`, 585 distinct claims:

| Requirement | Not supported or weak | Typical quote accepted as a match |
|---|---|---|
| party | 35 of 65 | "Catering Have our delicious food catered at your next event!" (Taqueria La Cumbre, **in a top pick 21 times**); "Perfect for meetings, parties, and campus events." (12 times); "Family Fiesta (serves 6 persons)"; "We encourage eating family style" |
| diet | 30 of 200 | "g=gluten free", "V - vegan" (a menu's label key, not a dish); "vegetarian options" for vegan; an address or a price as diet evidence |
| budget | 27 of 84 | "$ $ $$" (a rating widget); "Price Range: $$" for a $ budget; "$10–$20 per person" for $; "Hi Hat Burger" |
| open | 13 of 89 | "Weekend Lunch 12:00PM - 2:30PM" for 19:00 (the dinner hours came from elsewhere); "Friday December 25th" with no hours |

The judge settled the catering case in `evals/judge_cases.json` days earlier, but the analyzer kept
making the same match. The judge itself had nothing to fix here: it was right all along.

### 2. The writer invents feel and verdict claims

The report judge failed 18 of 22 reports on **faithful**, and they share one pattern: "a slightly
different vibe", "the safest bet", "the cleanest pick", "a more casual backup", "no-drama choice",
"Pancho Villa is cheaper" (no price was in the brief). The prompt invited this with *"compare: when
would they pick the second (closer, cheaper, stronger on a diet)?"* while giving the model no prices. The
code check (`problems()`) covered only structure (real top pick, no ruled-out names, no source talk,
length), so `report_checked` passed every one of them.

### 3. A stale eval check

`picks_have_contact` required every knowledge-base pick to have a website **and** a phone. Since the
2026-12-11 decision to keep restaurants whose only coverage is third-party pages (`coverage: "web"`), Doña Mago and
Taqueria Los Altos have phones but no website of their own. The scorer already marks them "no website".
The check failed every `dish_birria_tacos` run (5 of the last 6 eval failures) on a state the KB allows by design.

### 4. A used-up Tavily key fails one call at a time

Runs `20261211-140554` and `-140729` made 32, 12 and 25 Tavily calls that all returned HTTP 432
(credits used up). Each one cost a timeout slot and a trace entry, and the notes never said "web search
is down". The key is **still** out of credits today (see "Limits of this round").

### 5. Things that were fine

Pipeline completeness, budget-for-KB (computed from menus), holiday honesty, closed-day logic, dish
grounding, link checking, ranking order, tool-budget enforcement and domain locking all held in every
recent run. The judge self-check passed 14/14. I didn't touch any of these.

## What changed

### A. Evidence rules in code: `agent/evidence.py` (new), wired into `agent/agents/analyzer.py`

Every model **match** must now pass a rule for its requirement type, or it becomes `unknown`. For a hard
requirement, that moves it to "confirm with the restaurant" instead of stating it as fact:

- **party**: the quote must talk about seating or booking a group: large party, parties of N, private
  dining, seats N, good for groups, group friendly, book your party, communal tables… Catering, trays,
  "serves 6", events and "family style" don't count.
- **diet**: the quote must name the diet (vegan / plant-based; vegetarian / veggie / (V) / VEG;
  gluten / GF / celiac; halal / zabiha). A menu legend on its own ("v = vegan") is not a dish.
- **budget** (web finds; KB budgets were already computed from menus): a dollar amount is compared with
  the band ceiling; one $-level is compared with the budget; "$ $ $$" can't be read; price words with no
  number ("affordable") keep the match but cap the score at 60; no price at all → unknown.
- **open**: the quote must itself show the opening range that covers the requested time. On a holiday,
  naming the holiday is no longer enough for a match: the holiday's hours must cover the time too.

The analyzer prompt now asks for the right kind of quote (the dinner line for a dinner, seating rather
than catering), so the model gets it right first more often. The code rule is the guarantee.

**Measured before wiring them in**, by replaying the rules over all 585 claims the judge had graded
(`uv run -m evals.replay gates`, no model call):

| | judge: supports | judge: weak | judge: does not support |
|---|---|---|---|
| party (65) | 28 kept · **2 made unknown** | 8 kept · 7 unknown | 1 kept · **19 unknown** |
| diet (200) | 168 kept · **2 made unknown** | 7 kept · 9 unknown | 2 kept · **12 unknown** |
| budget (84) | 52 kept · 2 capped · **3 unknown** | 1 kept · 8 capped · 5 unknown | 1 capped · **12 unknown** |

So 43 of 47 rejected claims are caught, and 7 of 257 supported ones are lost. I checked each of the 7 by hand.
Each is defensible: "Falafel sandwich" isn't a vegetarian label, "(V/gf)" is ambiguous for vegan, "$ $ $$" is a
widget, "Where to Dine With a Group" is an article title. My first version lost 26 supported claims; going
through them found "vegans", "vegano", "Book your party", "sets up to 12", run-together words such
as "Big GroupsCasual", "Cha-Ya – Vegan" read as a legend, and bare prices ("14.95"), and the rules were fixed.

### B. Writer: `agent/agents/writer.py`

- **Prompt:** compare only on differences the facts show (distance, a lower *listed* price, a diet or dish
  confirmed at one place and not another, fewer things to confirm). No feel/atmosphere words and no
  verdict words. Don't tell them to call about a place that has nothing to confirm.
- **Grounding:** the brief now gives each place's price level (from the KB's menu-computed price), so
  "cheaper" is a fact rather than a guess, and code marks "the closest of these" (the model named the wrong
  place as closest in 3 of 66 replayed reports).
- **Code check:** `problems()` now rejects feel and verdict words (`UNBACKED`: vibe, cozy, casual,
  feels, safest, cleanest, solid, no-drama…) unless the group asked for a style. Re-grading the stored
  runs, this check alone flags 20 of 24 old reports, close to the judge's 18 of 22, so the eval suite and
  the OE grade now catch the writer's main failure without calling a model.
- **Repair before rejecting:** the model kept writing "cleanest" even though the prompt forbids it. In
  eval run `20261211-144940` that one word sent 2 of 18 good reports to the bland template. Code now
  swaps verdict words that the ranking backs ("cleanest/safest" → "best", "solid" → "good"), and a rewrite
  now gets its own draft and is told to change only what broke, not start again. In the final run no ranked
  report needed a rewrite or the template; 3 were repaired by the swap.
- **Tried and reverted:** a prompt line telling the writer not to suggest calling places with no phone
  (one judge failure). On replay it caused 2 new failures: the writer started talking about phones the brief
  didn't mention. Removed.

### C. Evals: `evals/run_evals.py`, `evals/cases.json`, `evals/judge.py`, `evals/replay.py` (new)

- `picks_have_contact` now means: a KB pick has a phone, plus its own website **or** a page about it.
  This matches `kb/FIELDS.md`. The "no website" penalty is still checked by `shortfalls_penalized`.
- `report_checked` passes the request's style to the new writer rule.
- New case **`catering_is_not_seating`** (party of 8, Mexican): Taqueria La Cumbre and Pancho Villa must
  never get a party match from catering or event wording. This criterion was written *after* the fix,
  unlike the original cases, and the case says so. It passes: both are ranked with "confirm they can seat
  8", and the report tells the group to call and ask that question.
- The report judge's "faithful" rule now accepts a place's **price level**, because the brief now includes
  it. This changes the measuring instrument: without it, correct price comparisons would fail.
- **`evals/replay.py`** measures a change on stored runs without searching again: `gates` (free) and
  `writer` (same briefs, old writer vs current writer, graded by the judge). This is how the writer numbers
  above were measured on identical inputs.

### D. Web search circuit breaker: `agent/web.py`, `web_search.py`, `site_search.py`

On HTTP 401/403/432/433, web search pauses for 10 minutes. `available()` returns false, both web lanes skip,
and the run's notes say *"The open web was not searched (web search refused the key (HTTP 432))"*
instead of failing silently. In the new runs: 1–5 failed calls (the parallel site lookups in flight)
instead of 25–32. `site_tools_worked` still fails those runs, which is right, because the web was down.

### E. Tests: `tests/test_agent_rules.py`, 66 → 75

Each new rule has a test built from the real quotes that caused it. The tests cover what must now fail
(catering, legends, "$ $ $$", lunch hours for dinner, "Friday December 25th" with no hours) and what
must still pass ("Large Party & Private Dining", "100% plant-based", "Price range $1-15", the holiday
quote with 11:00 AM - 11:00 PM). Other tests cover the writer's feel/verdict check, the verdict-word swap, and the
web pause (a second search never reaches Tavily).

## Results after the change

Eval runs `20261211-144940` (×2 per case) and `20261211-145350` (final code, ×1), judged in
`evals/judge/results/20261211-145752`:

- **Code checks:** 17/18 and 8/9 runs fully passed. Every failure is `site_tools_worked` (Tavily HTTP 432).
- **Claims:** 34 supported, 2 weak, 0 not supported. Party 5/5 supported.
  - Weak: "Gluten Free Bun +$3.00". The judge also called "Dinner Nightly 5:00PM - 8:45PM" weak, but its own
    calibration set says that exact quote *supports*, so the judge is inconsistent there (see "Open").
- **Reports:** 20/24 passed. Counting only model-written reports (not the "nothing fits" template), 12/16.
  The 4 failures are each different, all one-offs: leading with the second-ranked place, a price stated for
  a place with none in the brief, an invented "one more thing to check", and "lower-commitment".
- **Ranking:** places that used to rank high on catering evidence now rank with "confirm seating". For
  example, in `big_group_vegan` Cha-Ya, Curry Up Now and Los Yaquis lost their party match, and places with
  real group evidence (Señor Sisig, Rosamunde) lead. In `small_group_vegan`, Cha-Ya's lunch-hours quote no
  longer counts as open at 19:00.

## Limits of this round (read these before trusting the numbers)

- **Tavily was out of credits** (resolved in round 2, which re-ran everything with the web on), so the live runs above searched only the knowledge base and its lanes. The web
  lane's analyzer output (where most budget problems and many party/diet problems came from) was tested
  **only offline**, by replaying stored claims. Re-run `uv run -m evals.run_evals --repeat 2` and
  `uv run -m evals.judge --results <that folder>` once the key has credits.
- **Writer numbers carry ±2/22 of model noise.** The same writer scored 16, 18 and 20 of 22 on different
  replays. The gain over the old 2–4/22 is well outside that noise; the difference between my
  intermediate versions is not.
- **Small live sample:** 27 judged reports and 36 new claims. Enough to show the size of the change, not
  to give a precise rate.
- **More unknowns:** stricter evidence means more "call to confirm". That is the honest answer, but some
  places now rank lower than a person reading the page might rank them.

## Round 2: the open items (same day)

The Tavily key has credits again. Every item from the first round's open list is handled below.

### 1. Knowledge base fixed at the source

- **One set of rules.** The rules moved to `kb/scripts/evidence_rules.py`, shared by the KB build and the
  agents (`agent/evidence.py` now re-exports them).
- **Extraction prompt** (`kb/scripts/enrich.py`). It defined `good_for_groups` as "groups, large parties, private
  dining, **family style** or similar", which invited Cha-Ya's "We encourage eating family style". It now says
  what counts (seating or booking a group) and what doesn't (catering, trays, events, "serves 6", family-style
  sharing). For diets it asks for a labeled dish, not the menu's label key.
- **`enrich.validate`** applies the rules to every extraction (own site and web step), and **`build_kb.py`**
  applies them again to whatever is stored. A rule-breaking claim can't reach `restaurants.jsonl`, even from an
  extraction made before a rule changed.
- **New step 3c, `kb/scripts/recheck_claims.py`.** My first attempt re-extracted the 41 affected records in
  full from the cached pages. That fixed the claims but changed unrelated fields, because the model reads a
  page a little differently each time: Pancho Villa's stored menu went from 66 dishes to 15, and Arabian
  Nights lost a valid gluten-free level. I restored the backup. Instead, the new step re-asks **only** the
  group question and the four diet questions over the same cached pages, checks the answers (quote on the
  page, then the rules), and replaces only those five fields.
- **Result** (`restaurants.jsonl`, 162 records, the same set as before):

| | Before | After |
|---|---|---|
| `good_for_groups: yes` | 60, of which 38 failed the rules | 36, 0 fail |
| diet levels set | 132, of which 25 failed | 114, 0 fail |
| any other field changed (menus, prices, hours…) | | none |

  Where the page had real evidence, re-asking found it: Cha-Ya "20% gratuity will be added for parties of 6
  or more" (was "family style"), Punjab Restaurant "Group reservations call 415-282-4011", Curry Up Now
  "private events" (was "weddings, office lunches…"), Prubechu vegetarian "(v)"-labeled dishes. Where it
  didn't (catering-only pages such as Taqueria San Francisco), the claim is now `unknown`. The agent's
  site search then checks it live, and the group is told to confirm. One honest `no` appeared:
  La Espiga De Oro "Good for Groups  No".
- **Bug fixed on the way:** `enrich.py --only NAME` wrote back only that restaurant, wiping the other 39 from
  `data/enriched/mission.json`. It now merges, and `--only` can be repeated.
- **Tests:** `test_kb_claims_must_pass_the_evidence_rules`, `test_build_downgrades_a_stored_claim_that_breaks_the_rules`.

### 2. Tavily restored, suite re-run with the web lanes

Eval run `evals/results/20261211-150938` (10 cases × 2, final code, KB after the fix), judged in
`evals/judge/results/20261211-152217` with the round-2 rubric:

| | Round 1 (no web) | Round 2 (web on) |
|---|---|---|
| Eval runs fully passing | 8/9 (the failure was Tavily) | **20/20, 320/320 checks** |
| Site lookups (tools) that failed | all, until the breaker stopped them | 0 of 208 |
| Analyzer claims the judge supports | 34 of 36 | **71 of 74** (party 12/13, diet 25/25, open 10/10) |
| Reports passing the judge | 20/24 (model-written 12/16) | 16/18 (model-written 12/14) |

Median run time is 37 s. Picks come from the KB 67 times and from the web 6 times. Six web picks across
20 runs is the web lane filling gaps (e.g. BoBop and Matko for gluten-free Korean, where the KB has none),
not replacing the KB.

The 3 claims the judge didn't support: Los Yaquis "Groups and Parties" for a group of 6 (weak: a heading, not
a policy), Pancho Villa "REAL MISSION FLAVOR" as Mexican food (a model match on a tagline; the cuisine
requirement has no evidence rule, as cuisine was 21/22 supported), and Chuy's Fiestas "their incredible birria
tacos are also worth a visit" (a review, weak rather than wrong).

Both failed reports made the same new mistake: a "lower listed price" backup next to a first pick that **has
no listed price**. That is now a writer rule (section 4).

### 3. The judge's inconsistency

The judge's rubric (`evals/judge.py`, `PROMPT_VERSION` 3) now settles that "nightly", "daily", "every day"
and "7 days" include every weekday. It had accepted "Dinner Nightly 5:00PM - 8:45PM" in its calibration set
but called the same quote weak for a Saturday in a real run. Because the rubric changed, every cached claim
verdict is judged again.

**Human labels (done by hand, 30 rows).** The human column of `evals/judge/review_sheet.csv` is the check on
the judge, so a person filled it in, not a model. `uv run -m evals.judge --calibrate` compares them
(`evals/judge/calibration.json`).

The sheet stores the verdict the judge gave when the sheet was made, under an older rubric, so `--calibrate`
first judges the labelled claims again with today's rubric (they were not in the cache) and reports both:

| | Same verdict | Same side (proven vs not proven) |
|---|---|---|
| Judge when the sheet was made | 25/30 (83%) | 26/30 |
| Judge with today's rubric | 26/30 (87%) | 29/30 (97%) |

The rubric change fixed the two hours and diet cases the old judge was too strict on ("Dinner Nightly" for a
Saturday, one gluten-free bun). Today's disagreements:

- **Señor Sisig, open Saturday 19:00, "Saturday: 9am - 8pm".** Human: supports. Judge: does_not_support,
  with the reason "7:00PM is within 9am-8pm; therefore the quote does support it". The verdict contradicts
  its own reason. It passed on the two self-check runs after, so it looks like a one-off slip, not a rule gap.
- **Loló, main course within $, one $12 burrito.** Human: weak (one dish doesn't settle the typical main).
  Judge: does_not_support, "a $12 main is not within $". It doesn't know $ means mains under $15 in this
  app. A rule gap: the rubric needs the price bands.
- **Two seating claims** ("For every kind of event", "family style, sharing is good"). Human:
  does_not_support. Judge: weak. Both say "not proven", so neither could reach the group as fact.

Both judge errors are now cases in `evals/judge_cases.json` (16 cases). The self-check is **15/16**: the Loló
case fails until the rubric gets the price bands. Limits: one labeller, who also built the system, and half
the sample is claims the judge flagged, chosen on purpose.

### 4. Writer

A remaining judge failure (`sound_pick`) was the report leading with the second-ranked place while the screen
ranked another first. The scorer's order is deterministic and is the decision, so `problems()` now requires
`top_pick` to be the first-ranked place (one rewrite if not), and the prompt says to recommend the first place
listed.

The web-on run showed one pattern twice: comparing prices against a place with no listed price. The brief
now says "price level: not listed" for those places. Code rejects price-comparison words ("cheaper", "lower
listed price", "pricier") when any place the report names has no listed price, and shows the rewrite the
sentence to remove. If the rewrite keeps it, code drops those sentences rather than discarding the report.
(At first it fell back to the template, which turned two good reports into the bland one; dropping the
sentence fixed that.)

Measured with `evals.replay writer` on the same 18 briefs: the run's own writer passed 16/18; the final
writer passed 16, 14 and 15 on three replays. The pass rate is unchanged within the noise, but price-comparison
failures went from 2 in 18 to 0 in 54. The remaining failures are scattered one-offs: suggesting a call about a
place with nothing to confirm, "the closest swap", "book or walk in". The one that comes up most is the
unneeded call (3 times in 54). If it keeps appearing, it gets a rule like the others. Beyond that, the next
step is still structural: code writes the comparison facts and the model only phrases them.

### 5. OE grades are re-graded on load

`GET /api/oe` and `GET /api/oe/<run>` now grade each trace with today's code checks (no model calls) as `oe`,
and keep the stored grade as `oe_at_run`. The OE and Evals pages therefore show the writer problems the
newer checks find. Of the 9 newest live traces, 5 score lower today than when they ran (e.g. 10/10 → 9/10).

### Still open after round 2

1. **Give the judge the price bands** ($ = mains under $15, ...) and settle that one dish's price doesn't set
   the typical main. Its self-check fails on Loló until then (section 3). Changing the rubric re-judges
   every cached claim.
2. **The writer's one-offs** (section 4), with the unneeded "call to ask" first.
3. **Cuisine has no evidence rule.** One tagline ("REAL MISSION FLAVOR") passed as Mexican food. The judge
   supported 21 of 22 cuisine claims, so no rule yet; add one if it recurs.
4. **More neighborhoods.** Everything here is measured on Mission only.

## Round 3: the brief's thin-coverage case, and one set of latest numbers

**New case `brief_holiday_thin`** (`evals/cases.json`): the brief's example exactly. 8 people, one halal
and one gluten-free diner, Christmas Day 19:00, $$, in Bernal Heights, where the knowledge base has no
records. Pass rules written before the run: the global checks plus three new case checks in
`evals/run_evals.py`: `kb_has_none` (the gap is stated and no knowledge-base pick is ranked), `went_to_web`
(the web lane returned pages) and `says_unverified` (anything unconfirmed is framed as something to ask).
Dry-run first on a stored Mission run, where `kb_has_none` correctly fails.

Run `evals/results/20261211-172439`: **2/2 runs, 26/26 checks**. Each run read 14–15 web pages, dropped
places with nothing confirmed, and ranked one place (Komaaj Pila Bazaar; Outer Orbit). Gluten-free was
confirmed with a quote; seating for 8, halal and Christmas hours stayed unknown and were listed to ask.

**Found by reading the traces, not by the checks:** both picks are web finds with no website and no phone,
yet the report says "ask when you call". `picks_have_contact` only checks knowledge-base picks. Not fixed
yet: the next step is to extend that check to web picks and have the link checker look up a phone.

**Latest judge run** `evals/judge/results/20261211-172709` (the final suite run `20261211-150938` plus the
thin case). These replace the round-2 figures above as the current numbers:

| | Latest |
|---|---|
| Judge self-check (`judge_cases.json`) | 15/16 (the miss is the $ price band, still open 1) |
| Claims supported | 74/77 |
| Reports passing | 16/20; the 4 "nothing fits" reports are fixed template text, so **model-written 12/16** (from 2/20 before the fixes) |
| Report failures | all 4 on faithful: three invented price comparisons, one invented "fewest confirmed pieces" |

Reports are judged again on every run (claims are cached), so the round-2 runs' 16/18 became 15/18 here:
small_group_vegan_2 newly failed on a price framing. That is the judge's run-to-run noise.

**UI:** the "verified" badge on a pick now means the record was read from the restaurant's own website
(`coverage == "website"`, 63 of 162), not just "in the knowledge base". The party-size note no longer promises
"only places that can seat 8"; it says what the code does: rules out places that can't, and flags the rest
to check.

## Files

Round 1. New: `agent/evidence.py`, `evals/replay.py`, `improvement.md`. Changed: `agent/agents/analyzer.py`,
`agent/agents/writer.py`, `agent/web.py`, `agent/agents/web_search.py`, `agent/agents/site_search.py`,
`evals/run_evals.py`, `evals/judge.py`, `evals/cases.json`, `tests/test_agent_rules.py`, `README.md`.

Round 2. New: `kb/scripts/evidence_rules.py` (the rules, moved from `agent/evidence.py`, which now
re-exports them), `kb/scripts/recheck_claims.py`. Changed: `kb/scripts/enrich.py`, `kb/scripts/build_kb.py`,
`kb/scripts/refresh_kb.py`, `kb/README.md`, `kb/FIELDS.md`, `kb/data/enriched/mission.json`,
`kb/data/web/mission.json`, `kb/data/restaurants.jsonl` (and `seen.json`, `kb.sqlite`), `agent/agents/writer.py`,
`evals/judge.py`, `api/main.py`, `tests/test_agent_rules.py`, `tests/test_kb_web.py` (78 tests in total).

Results: `evals/results/20261211-144940`, `-145350`, `-145829`, `-150938`; `evals/judge/results/20261211-145752`,
`-152217` (each with a `reports_replay.json` from `evals.replay writer`).
