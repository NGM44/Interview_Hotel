"""OE (Operation Excellence) log: every saved run is tagged "OE" and graded as soon as it finishes.

save_trace (agent/run.py) calls grade() and stores the result in the trace under "oe", then log()
prints one "[OE]" line. The grade uses the same code checks as the eval suite (evals/run_evals.py),
so a live run and an eval run are judged by one set of rules. It also counts where the picks came
from: the knowledge base ("kb") or the open web ("web").

The Operation Excellence and Evals pages read these tagged traces through /api/oe (api/main.py).
"""

import logging

TAG = "OE"
log_ = logging.getLogger("planner.oe")
if not log_.handlers:  # uvicorn and the CLI configure logging differently; always print OE lines
    h = logging.StreamHandler()
    h.setFormatter(logging.Formatter("%(message)s"))
    log_.addHandler(h)
    log_.setLevel(logging.INFO)
    log_.propagate = False


def prompt_text(request: dict) -> str:
    """The group's request in one line, as they asked it."""
    r = request
    parts = [f"{r['party_size']} people", r.get("neighborhood") or "anywhere"]
    parts += r.get("cuisines") or []
    parts += [d.replace("_", "-") for d in r.get("diets") or []]
    if r.get("allergies"):
        parts.append("allergies: " + ", ".join(r["allergies"]))
    parts += [v for v in (r.get("budget"), r.get("style")) if v]
    if r.get("date"):
        parts.append(f"{r['date']} {r.get('time') or ''}".strip())
    if r.get("near_label"):
        parts.append(f"near {r['near_label']}")
    return " · ".join(parts)


def grade(result: dict) -> dict:
    from evals.run_evals import global_checks  # imported here: evals imports the pipeline

    try:
        checks = {k: {"pass": ok, "detail": why} for k, (ok, why) in global_checks(result).items()}
    except Exception as e:  # an old or partial trace must not break saving
        checks = {"grading": {"pass": False, "detail": f"could not grade: {type(e).__name__}: {e}"}}
    ranked = result.get("ranked") or []
    trace = result.get("trace") or []
    model_calls = [c for t in trace for c in t.get("calls", []) if c.get("type") == "model"]
    return {
        "checks": checks,
        "passed": sum(c["pass"] for c in checks.values()),
        "total": len(checks),
        "picks": len(ranked),
        "from_kb": sum(x.get("origin") == "kb" for x in ranked),
        "from_web": sum(x.get("origin") == "web" for x in ranked),
        "origins": [x.get("origin") for x in ranked],  # in rank order
        "seconds": round(sum(t.get("ms", 0) for t in trace) / 1000, 1),
        "model_calls": len(model_calls),
        "tokens": sum((c.get("input_tokens") or 0) + (c.get("output_tokens") or 0) for c in model_calls),
    }


def log(run_id: str, request: dict, oe: dict) -> None:
    failed = [k for k, c in oe["checks"].items() if not c["pass"]]
    log_.info(f"[{TAG}] {run_id} · {prompt_text(request)} · {oe['picks']} picks "
              f"({oe['from_kb']} KB, {oe['from_web']} web) · checks {oe['passed']}/{oe['total']}"
              + (f" · failed: {', '.join(failed)}" if failed else "") + f" · {oe['seconds']}s")
