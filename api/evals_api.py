"""Eval endpoints for the Evals page: the eval suite, the regression tests and the LLM judge.

  GET  /api/evals/suite             cases, and every stored suite run with its totals
  GET  /api/evals/suite/<run id>    one suite run: every case run with each code check and its detail
  POST /api/evals/suite/run         run the suite; streams one line per finished case run (NDJSON)
  GET  /api/evals/tests             the regression tests, each with the failure it came from
  POST /api/evals/tests/run         run them (pytest) and return each test's outcome
  GET  /api/evals/judge             the latest judge results and the human review sheet
  POST /api/evals/judge/run         run the judge over every stored run; streams its log (NDJSON)
  POST /api/evals/judge/labels      save human verdicts in the review sheet; returns judge-human agreement
One suite run and one judge run at a time: they call the models and cost money.
"""

import csv
import json
import queue
import re
import subprocess
import sys
import threading
import time

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from agent import ROOT
from evals import judge, run_evals

router = APIRouter(prefix="/api/evals")
RESULTS = ROOT / "evals" / "results"
RUN_ID = re.compile(r"^\d{8}-\d{6}$")
SUITE_LOCK, JUDGE_LOCK = threading.Lock(), threading.Lock()
VERDICTS = {"supports", "weak", "does_not_support"}


def stream(work) -> StreamingResponse:
    """Run work(emit) in a thread and stream what it emits, one JSON object per line."""
    q: queue.Queue = queue.Queue()

    def target():
        try:
            work(q.put)
        except Exception as e:
            q.put({"type": "error", "message": f"{type(e).__name__}: {e}"[:400]})
        finally:
            q.put(None)

    threading.Thread(target=target, daemon=True).start()

    def lines():
        while (ev := q.get()) is not None:
            yield json.dumps(ev, ensure_ascii=False) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson")


# ---------- eval suite

def case_files(run_dir):
    return sorted((f for f in run_dir.glob("*_*.json") if f.name != "summary.json"),
                  key=lambda f: (f.stem.rsplit("_", 1)[0], int(f.stem.rsplit("_", 1)[1])))


def regrade(d: dict) -> dict:
    """Today's code for the checks this run was graded on (no model calls): shows what a grader fix
    changes. Checks added later are left out, so a run from before the writer existed doesn't fail
    report_checked."""
    res = {**d, "request": d["case"]["request"]}
    graded = {**run_evals.global_checks(res), **run_evals.case_checks(res, d["case"]["expect"])}
    # pipeline_complete compares with today's agent list; an old run can't have run a later agent.
    graded["pipeline_complete"] = (d["checks"]["pipeline_complete"]["pass"], d["checks"]["pipeline_complete"]["detail"])
    return {k: {"pass": ok, "detail": why, "was": d["checks"][k]["pass"]}
            for k, (ok, why) in graded.items() if k in d.get("checks", {})}


def row(f, today: bool = False) -> dict:
    d = json.loads(f.read_text())
    checks = d.get("checks", {})
    if today:
        try:
            checks = regrade(d)
        except Exception as e:  # a run from before a field existed
            checks = {"regrade": {"pass": False, "detail": f"could not re-grade: {type(e).__name__}: {e}"}}
    return {"case": f.stem.rsplit("_", 1)[0], "run": int(f.stem.rsplit("_", 1)[1]),
            "passed": sum(c["pass"] for c in checks.values()), "total": len(checks), "checks": checks,
            "top3": [x["name"] for x in (d.get("ranked") or [])[:3]],
            "headline": (d.get("report") or {}).get("headline"),
            "seconds": round(sum(t.get("ms", 0) for t in d.get("trace", [])) / 1000, 1)}


@router.get("/suite")
def suite_runs() -> dict:
    runs = []
    for d in sorted((p for p in RESULTS.iterdir() if p.is_dir() and RUN_ID.match(p.name)), reverse=True):
        rows = [row(f) for f in case_files(d)]
        runs.append({"id": d.name, "complete": (d / "summary.json").exists(), "runs": len(rows),
                     "runs_passed": sum(r["passed"] == r["total"] for r in rows),
                     "checks_passed": sum(r["passed"] for r in rows), "checks_total": sum(r["total"] for r in rows)})
    cases = json.loads(run_evals.CASES.read_text())["cases"]
    return {"cases": cases, "runs": runs, "running": SUITE_LOCK.locked()}


@router.get("/suite/{run_id}")
def suite_run(run_id: str, today: bool = False) -> dict:
    d = RESULTS / run_id
    if not RUN_ID.match(run_id) or not d.is_dir():
        raise HTTPException(404, "No such eval run")
    return {"id": run_id, "complete": (d / "summary.json").exists(), "graded": "today" if today else "at the time",
            "rows": [row(f, today) for f in case_files(d)]}


class SuiteRequest(BaseModel):
    cases: list[str] | None = None
    repeat: int = Field(1, ge=1, le=3)


@router.post("/suite/run")
def run_suite(req: SuiteRequest) -> StreamingResponse:
    if not SUITE_LOCK.acquire(blocking=False):
        raise HTTPException(409, "An eval run is already in progress")
    all_cases = [c["id"] for c in json.loads(run_evals.CASES.read_text())["cases"]]
    chosen = [c for c in all_cases if not req.cases or c in req.cases]

    def work(emit):
        try:
            emit({"type": "start", "total": len(chosen) * req.repeat, "cases": chosen, "repeat": req.repeat})
            out_dir, _ = run_evals.suite(chosen, req.repeat,
                                         lambda s: emit({"type": "result", "row": {**s, "checks": None}}))
            emit({"type": "done", "run_id": out_dir.name})
        finally:
            SUITE_LOCK.release()

    return stream(work)


# ---------- regression tests

def test_catalog() -> list[dict]:
    """Each test with the comment block above it, which names the failure it came from."""
    tests = []
    for f in sorted((ROOT / "tests").glob("test_*.py")):
        lines = f.read_text().splitlines()
        for i, line in enumerate(lines):
            m = re.match(r"def (test_\w+)\(", line)
            if not m:
                continue
            why, j = [], i - 1
            while j >= 0 and lines[j].startswith("#"):
                why.insert(0, lines[j].lstrip("# ").rstrip())
                j -= 1
            tests.append({"name": m.group(1), "file": f.name, "why": " ".join(why)})
    return tests


@router.get("/tests")
def tests() -> dict:
    return {"tests": test_catalog()}


@router.post("/tests/run")
def run_tests() -> dict:
    t0 = time.perf_counter()
    proc = subprocess.run([sys.executable, "-m", "pytest", "-q", "-rA", "-p", "no:cacheprovider"],
                          cwd=ROOT, capture_output=True, text=True, timeout=180)
    outcomes = {m.group(2): m.group(1).lower()
                for m in re.finditer(r"^(PASSED|FAILED|ERROR) \S+::(\w+)", proc.stdout, re.M)}
    return {"seconds": round(time.perf_counter() - t0, 1), "outcomes": outcomes,
            "passed": sum(v == "passed" for v in outcomes.values()),
            "failed": sum(v != "passed" for v in outcomes.values()),
            "output": proc.stdout[-4000:] if proc.returncode else ""}


# ---------- LLM judge

def sheet_rows() -> list[dict]:
    if not judge.SHEET.exists():
        return []
    return [{"id": r["id"], "restaurant": r["restaurant"], "requirement": r["requirement"], "status": r["status"],
             "quote": r["quote"], "judge_verdict": r["judge_verdict"], "judge_reason": r["judge_reason"],
             "human_verdict": r["human_verdict"].strip()} for r in judge.read_sheet()]


@router.get("/judge")
def judge_results() -> dict:
    folders = sorted((judge.JUDGE_DIR / "results").glob("*/summary.json")) if (judge.JUDGE_DIR / "results").exists() else []
    out = {"running": JUDGE_LOCK.locked(), "model": judge.llm.ROUTES["judge"][0], "latest": None,
           "sheet": sheet_rows()}
    out["agreement"] = judge.agreement(out["sheet"])
    if folders:
        d = folders[-1].parent
        claims = json.loads((d / "claims.json").read_text())
        out["latest"] = {"id": d.name, "summary": json.loads((d / "summary.json").read_text()),
                         "reports": json.loads((d / "reports.json").read_text()),
                         "flagged": [c for c in claims if c["verdict"] != "supports"][:200]}
    return out


@router.post("/judge/run")
def run_judge() -> StreamingResponse:
    if not JUDGE_LOCK.acquire(blocking=False):
        raise HTTPException(409, "The judge is already running")

    def work(emit):
        try:
            out = judge.run_judge(log=lambda text: emit({"type": "log", "text": str(text)}))
            emit({"type": "done", "id": out.name})
        finally:
            JUDGE_LOCK.release()

    return stream(work)


class Labels(BaseModel):
    labels: dict[str, str]  # claim id -> supports | weak | does_not_support | "" (clear)


@router.post("/judge/labels")
def save_labels(req: Labels) -> dict:
    if not judge.SHEET.exists():
        raise HTTPException(404, "No review sheet yet: run the judge first")
    bad = {v for v in req.labels.values() if v and v not in VERDICTS}
    if bad:
        raise HTTPException(422, f"Unknown verdicts: {sorted(bad)}")
    with judge.SHEET.open() as fh:
        reader = csv.reader(fh)
        header, rows = next(reader), list(reader)
    col = len(header) - 1  # the human verdict is the last column
    for r in rows:
        if r[0] in req.labels:
            r[col] = req.labels[r[0]]
    with judge.SHEET.open("w", newline="") as fh:
        csv.writer(fh).writerows([header, *rows])
    rows = sheet_rows()
    return {"sheet": rows, "agreement": judge.agreement(rows)}
