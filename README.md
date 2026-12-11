# SF restaurant planner

A form for a group's dinner plans, nine agents in one LangGraph pipeline that search our knowledge base
first and the live web for gaps, and a screen that shows the trace beside the ranked picks.

## Run it

Needs Python 3.12 with [uv](https://docs.astral.sh/uv/), Node 20+, and a `.env` with `OPEN_API_KEY` and `TAVILY_KEY`.

**Development** (two terminals; the React app sends `/api` to the backend):

```
uv run uvicorn api.main:app --reload --reload-dir api --reload-dir agent --reload-dir kb --port 8000
cd frontend && npm install && npm run dev        # open http://localhost:5173
```

**One server** (FastAPI serves the built React app):

```
cd frontend && npm run build && cd ..
uv run uvicorn api.main:app --port 8000          # open http://localhost:8000
```

**In a container** (what the deployment runs: one image, FastAPI serves the API and the built React app).
Needs only Docker Desktop, running:

```
# .env: no spaces around "=" (Docker reads them as part of the name or key)
#   OPEN_API_KEY=sk-...
#   TAVILY_KEY=tvly-...
docker build -t sf-planner .
docker run --rm -p 8000:8000 --env-file .env -v "$PWD/traces:/app/traces" sf-planner
# open http://localhost:8000; Ctrl+C stops it
```

`-v` keeps each run's trace in `traces/` on your machine; without it they go when the container stops.
Add `-e PUBLIC_DEMO=1` to run it as the public demo does. Rebuild after code changes.

The image builds the React app and `kb/data/kb.sqlite` itself. Keys are never baked in; pass them at run
time or in the host's secret settings. `GET /api/health` is the health check. `PUBLIC_DEMO=1` keeps a
public link safe: anyone can plan a meal and read every page (traces, knowledge base, evals), but the
costly batch jobs (eval suite, judge) and the knowledge-base and label edits answer 403 there. Run them
locally. Without keys the planner still answers from the knowledge base, and the trace says what it
could not do.

**Without the screen:** `uv run -m agent.run --party 8 --diet halal --date 2026-12-25 --time 19:00`

## Test it

```
uv run pytest                                    # rule tests, one per failure found
uv run -m evals.run_evals --repeat 2             # eval cases, pass criteria in evals/cases.json
uv run -m evals.judge                            # LLM judge over every stored run (evidence + reports)
uv run -m evals.judge --calibrate                # judge vs your labels in evals/judge/review_sheet.csv
uv run -m evals.replay gates                     # evidence rules vs the judge's verdicts (free, no model call)
uv run -m evals.replay writer                    # current writer on stored briefs, graded by the judge
```

What the evals found and what changed because of them: `improvement.md`.

The judge (`evals/judge.py`, `gpt-5.4`) grades what code can't: whether each quote really supports its
claim, and whether the writer's report is faithful, honest about gaps, a sound pick and in voice. It must
agree with `evals/judge_cases.json` before its verdicts count.

All of this is also in the app's **Evals** tab (`#evals/suite`, `#evals/tests`, `#evals/judge`, `#evals/live`):
run the suite and watch each case arrive, re-grade any past run with today's checks, run the
regression tests, run the judge, and label the review sheet (`api/evals_api.py`).

## Where things are

| Folder | What |
|---|---|
| `kb/` | Knowledge base: scraping and enrichment scripts, data, field notes (`kb/FIELDS.md`) |
| `agent/` | The nine agents, model routing, tracing, the LangGraph pipeline |
| `api/` | FastAPI backend: form options, and `POST /api/plan`, which streams each agent's step |
| `frontend/` | React (Vite) screen: form, picks with evidence, live trace |
| `evals/` | Eval cases, graders, results |
| `tests/` | Regression tests |
| `traces/` | One JSON trace per run |
| `docs/` | Architecture page |

## Background reading used

Of the resources in the brief, the two by Hamel Husain shaped the evals most:

- [Your AI Product Needs Evals](https://hamel.dev/blog/posts/evals/) (article). Its layers became the
  eval layers here: cheap code assertions first (the 78 regression tests and the suite's code checks),
  then a model judge for what code can't see, then human review. Its "look at your data" is why every
  run saves a full trace and the app has its own trace, eval and Operation Excellence pages: reading a
  trace had to be quicker than skipping it.
- [Hamel Husain on evals, error analysis, and better prompts](https://www.youtube.com/watch?v=PgzOBNse2EA)
  (Lenny's Podcast). Error analysis before metrics: read the traces, group what goes wrong, and only then
  write checks for it. That is how catering text passed off as group seating, and the writer's invented
  verdicts ("safest bet"), were found and turned into code rules and regression tests (`improvement.md`).
  Also: a judge's verdicts count only once it agrees with labeled cases (`evals/judge_cases.json`), and
  pass rules are written down before a run, not tuned after it.
