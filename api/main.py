"""The backend: takes the form's answers, runs the agent pipeline, streams the trace back.

  uv run uvicorn api.main:app --reload --port 8000

POST /api/plan answers with newline-delimited JSON, one line per event, so the screen can show each
agent's step as soon as it finishes instead of waiting 20-30 seconds for the whole run:
  {"type": "start",  "agents": [...], "requirements": [...]}
  {"type": "step",   "entry": <trace entry>}            once per agent
  {"type": "result", "ranked": [...], "excluded": [...], "notes": [...], "trace_file": "..."}
  {"type": "error",  "message": "..."}                   if the run fails
GET /api/kb shows the knowledge base (with menus), every other restaurant on the map and why it is not in
yet, and any changes waiting for review; POST /api/kb/refresh looks
for changes (streams progress as NDJSON) and POST /api/kb/review approves or rejects them
(kb/scripts/review_kb.py). Nothing changes in the knowledge base without an approval.
/api/evals/* runs and reads the eval suite, the regression tests and the LLM judge (api/evals_api.py).
GET /api/oe lists the runs tagged OE (newest first); GET /api/oe/<run id> returns one whole trace.
Both grade each run with today's code checks ("oe"); the grade it got when it ran is "oe_at_run".
POST /api/oe/review chats with a model about the selected OE runs (agent/oe_review.py).
If frontend/dist exists (after `npm run build`), the React app is served at /.
"""

import json
import os
import queue
import sqlite3
import threading
from collections import Counter

from fastapi import FastAPI, HTTPException
from typing import Literal

from pydantic import BaseModel, Field
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from agent import ROOT, oe, oe_review
from agent.graph import PIPELINE, build_graph
from agent.requirements import DIET_LABEL, HOLIDAYS, PlanRequest, build_requirements
from agent.run import save_trace
import review_kb  # kb/scripts, on sys.path via agent/__init__.py

KB = ROOT / "kb" / "data" / "kb.sqlite"

# Starting points for distance. Coordinates from OpenStreetMap.
STARTS = {
    "Mission": [
        {"label": "16th St Mission BART", "lat": 37.7650, "lon": -122.4194},
        {"label": "24th St Mission BART", "lat": 37.7524, "lon": -122.4184},
        {"label": "Mission Dolores Park", "lat": 37.7596, "lon": -122.4269},
    ],
}

app = FastAPI(title="SF restaurant planner")

# On a public deployment (PUBLIC_DEMO=1) anyone with the link can plan a meal and read every page, but
# not start the long, costly batch jobs (eval suite, judge) or change the knowledge base or the labels.
ADMIN_ONLY = {"/api/kb/refresh", "/api/kb/review", "/api/evals/suite/run", "/api/evals/judge/run",
              "/api/evals/judge/labels"}


class PublicDemoGuard:
    """Plain ASGI middleware, so the streamed (NDJSON) answers pass through untouched."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (scope["type"] == "http" and os.environ.get("PUBLIC_DEMO") == "1"
                and scope["method"] == "POST" and scope["path"] in ADMIN_ONLY):
            resp = JSONResponse({"detail": "Turned off on the public demo. Run it locally to use this (see README)."},
                                status_code=403)
            return await resp(scope, receive, send)
        return await self.app(scope, receive, send)


app.add_middleware(PublicDemoGuard)


@app.get("/api/health")
def health() -> dict:
    """For the host's health check: the knowledge base is there and readable."""
    with sqlite3.connect(KB) as db:
        (n,) = db.execute("SELECT COUNT(*) FROM restaurants").fetchone()
    return {"ok": True, "restaurants": n, "public_demo": os.environ.get("PUBLIC_DEMO") == "1"}


@app.get("/api/options")
def options() -> dict:
    """What the form offers, read from the knowledge base so it never offers what we don't hold."""
    with sqlite3.connect(KB) as db:
        rows = db.execute("SELECT neighborhood, record FROM restaurants").fetchall()
    hoods = Counter(n for n, _ in rows)
    # Each restaurant's main cuisine only: OpenStreetMap's extra tags ("noodle", "grill") clutter the form.
    # Search still matches every tag.
    cuisines = Counter(json.loads(rec)["cuisines"][0] for _, rec in rows if json.loads(rec)["cuisines"])
    return {
        "neighborhoods": [{"name": n, "restaurants": k, "starts": STARTS.get(n, [])} for n, k in hoods.items()],
        "cuisines": [{"name": c, "restaurants": k} for c, k in sorted(cuisines.items(), key=lambda x: (-x[1], x[0]))],
        "diets": [{"key": k, "label": v} for k, v in DIET_LABEL.items()],
        "budgets": [{"key": "$", "label": "$ · mains under $15"}, {"key": "$$", "label": "$$ · $15–30"},
                    {"key": "$$$", "label": "$$$ · $30–50"}, {"key": "$$$$", "label": "$$$$ · over $50"}],
        "styles": ["casual", "lively", "quiet", "romantic", "family-friendly", "upscale"],
        "holidays": HOLIDAYS,
        "agents": [name for name, _ in PIPELINE],
    }


def events(req: PlanRequest):
    request = req.model_dump()
    yield {"type": "start", "agents": [n for n, _ in PIPELINE], "requirements": build_requirements(req)}
    seen, state = 0, None
    try:
        for state in build_graph().stream({"request": request, "excluded": [], "notes": [], "trace": []},
                                          stream_mode="values"):
            for entry in state.get("trace", [])[seen:]:
                yield {"type": "step", "entry": entry}
            seen = len(state.get("trace", []))
    except Exception as e:  # the pipeline already falls back per agent; this is the last resort
        yield {"type": "error", "message": f"{type(e).__name__}: {e}"}
        return
    trace_file = save_trace(state)
    yield {"type": "result", "requirements": state["requirements"], "plan": state.get("plan"),
           "ranked": state["ranked"], "excluded": state["excluded"], "notes": state["notes"],
           "report": state.get("report"),
           "trace_file": str(trace_file.relative_to(ROOT))}


@app.post("/api/plan")
def plan(req: PlanRequest) -> StreamingResponse:
    return StreamingResponse((json.dumps(e, ensure_ascii=False) + "\n" for e in events(req)),
                             media_type="application/x-ndjson")


# ------------------------------------------------------------------ knowledge base page

KB_LOCK = threading.Lock()  # one refresh or review at a time: both rewrite the same files


def _kb_row(r: dict) -> dict:
    """What the knowledge base page shows for one restaurant."""
    return {
        "id": r["id"], "name": r["name"], "neighborhood": r["neighborhood"], "cuisines": r["cuisines"],
        "address": r["address"], "website": r["website"], "phone": r["phone"], "description": r["description"],
        "price": r["price_level"]["value"], "groups": r["good_for_groups"]["value"],
        "reservations": r["takes_reservations"]["value"], "style": r["service_style"]["value"],
        "diets": {d: v["level"] for d, v in r["dietary"].items()}, "coverage": r["coverage"], "coverage_note": r["coverage_note"],
        "hours": r["hours"]["website_text"] or r["hours"]["osm"], "last_checked": r["last_checked"],
        "highlights": r["menu_highlights"][:4], "sources": len(r["sources"]),
        "source_urls": [s["url"] for s in r["sources"] if s["kind"] != "openstreetmap"],
        "menu": r.get("menu") or {"items": [], "pages": [], "pdf_links": [], "checked": None},
    }


def _proposal(p: dict) -> dict:
    out = {k: p.get(k) for k in ("id", "kind", "rid", "name", "cuisines", "address", "reason", "changes", "new_on_map", "problem")}
    if p.get("record"):
        out["record"] = _kb_row(p["record"])
        out["pages"] = p["record"]["sources"][1:]
    return out


@app.get("/api/kb")
def kb_page() -> dict:
    with sqlite3.connect(KB) as db:
        records = [json.loads(rec) for (rec,) in db.execute("SELECT record FROM restaurants")]
    excluded = json.loads((KB.parent / "excluded.json").read_text()) if (KB.parent / "excluded.json").exists() else []
    seen = json.loads((KB.parent / "seen.json").read_text()) if (KB.parent / "seen.json").exists() else []
    seeds = {p.stem: json.loads(p.read_text()) for p in (KB.parent / "seeds").glob("*.json") if not p.stem.endswith("_not_selected")}
    pending = review_kb.load(review_kb.PENDING, {"proposals": []})
    return {
        "restaurants": sorted((_kb_row(r) for r in records), key=lambda r: r["name"].lower()),
        "excluded": excluded,
        "seen": sorted(seen, key=lambda r: (r["name"] or "~").lower()),  # on the map, not in the knowledge base yet
        "neighborhoods": [{"name": s["neighborhood"], "osm_fetched_at": s["osm_fetched_at"],
                           "restaurants": sum(r["neighborhood"] == s["neighborhood"] for r in records)} for s in seeds.values()],
        "pending": {**{k: v for k, v in pending.items() if k != "proposals"},
                    "proposals": [_proposal(p) for p in pending["proposals"]]},
        "history": review_kb.history(),
        "busy": KB_LOCK.locked(),
    }


class RefreshRequest(BaseModel):
    neighborhood: str = "Mission"
    add: int = 5


@app.post("/api/kb/refresh")
def kb_refresh(req: RefreshRequest) -> StreamingResponse:
    """Looks for changes and streams progress: {"type": "progress", "text"}, then "done" or "error"."""
    if not KB_LOCK.acquire(blocking=False):
        raise HTTPException(409, "A refresh or review is already running")
    q: queue.Queue = queue.Queue()

    def work():
        try:
            pending = review_kb.refresh(req.neighborhood, max(0, min(req.add, 10)), lambda t: q.put({"type": "progress", "text": t}))
            q.put({"type": "done", "proposals": len(pending["proposals"])})
        except Exception as e:  # Overpass down, no API key, ...
            q.put({"type": "error", "message": f"{type(e).__name__}: {e}"[:300]})
        finally:
            KB_LOCK.release()
            q.put(None)

    threading.Thread(target=work, daemon=True).start()

    def stream():
        while (ev := q.get()) is not None:
            yield json.dumps(ev, ensure_ascii=False) + "\n"

    return StreamingResponse(stream(), media_type="application/x-ndjson")


class ReviewRequest(BaseModel):
    decisions: dict[str, str]  # proposal id -> "approve" | "reject"


@app.post("/api/kb/review")
def kb_review(req: ReviewRequest) -> dict:
    if not KB_LOCK.acquire(blocking=False):
        raise HTTPException(409, "A refresh or review is already running")
    try:
        done = review_kb.apply(req.decisions)
    finally:
        KB_LOCK.release()
    return {"done": done, **kb_page()}


TRACES = ROOT / "traces"


def regraded(t: dict) -> dict:
    """A trace keeps the OE grade it got when it ran; a grader fix since then (e.g. the writer's feel and verdict
    check, improvement.md) would not show on old runs. So the pages get today's code checks (no model calls)
    as "oe", and the grade from the time as "oe_at_run"."""
    return {**t, "oe": oe.grade(t), "oe_at_run": t.get("oe")}


def oe_traces():
    for f in sorted(TRACES.glob("*.json"), reverse=True):
        try:
            t = json.loads(f.read_text())
        except (OSError, json.JSONDecodeError):
            continue
        if t.get("tag") == oe.TAG:
            yield regraded(t)


@app.get("/api/oe")
def oe_runs() -> list[dict]:
    """One row per OE-tagged run: enough for the list and the Evals page, without the full trace."""
    return [{"run_id": t["run_id"], "prompt": oe.prompt_text(t["request"]), "oe": t["oe"], "oe_at_run": t["oe_at_run"],
             "picks": [{"rank": x["rank"], "name": x["name"], "origin": x["origin"], "overall": x["overall"]}
                       for x in t.get("ranked") or []]} for t in oe_traces()]


@app.get("/api/oe/{run_id}")
def oe_run(run_id: str) -> dict:
    f = TRACES / f"{run_id}.json"
    if not run_id.replace("-", "").isdigit() or not f.exists():
        raise HTTPException(404, "No such run")
    t = json.loads(f.read_text())
    if t.get("tag") != oe.TAG:
        raise HTTPException(404, "That run has no OE tag")
    return {**regraded(t), "prompt": oe.prompt_text(t["request"])}


from api.evals_api import router as evals_router  # noqa: E402  (registered before the static mount)

app.include_router(evals_router)

class ReviewMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(max_length=20_000)


class ReviewRequest(BaseModel):
    run_ids: list[str] = Field(min_length=1, max_length=500)
    messages: list[ReviewMessage] = Field(min_length=1, max_length=40)


@app.get("/api/oe/review/prompt")
def oe_review_prompt() -> dict:
    """The built-in "Optimize" prompt, so the page can show exactly what it sends."""
    return {"optimize": oe_review.OPTIMIZE_PROMPT}


@app.post("/api/oe/review")
def oe_review_chat(req: ReviewRequest) -> dict:
    messages = [m.model_dump() for m in req.messages]
    if messages[-1]["role"] != "user":
        raise HTTPException(422, "The last message must be the user's")
    try:
        return oe_review.chat(req.run_ids, messages)
    except ValueError as e:
        raise HTTPException(404, str(e))
    except RuntimeError as e:
        raise HTTPException(502, str(e))


DIST = ROOT / "frontend" / "dist"
if DIST.exists():
    app.mount("/", StaticFiles(directory=DIST, html=True), name="frontend")
