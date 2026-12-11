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
