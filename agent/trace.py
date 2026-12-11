"""Trace recording. Every agent opens one trace entry; every model call and tool call inside it is
appended to that entry's `calls`, so a reader can follow why the pipeline did what it did."""

import time
from contextlib import contextmanager
from datetime import datetime, timezone


@contextmanager
def traced(agent: str, input_summary: dict):
    entry = {
        "agent": agent,
        "started_at": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "input": input_summary,
        "calls": [],
        "decisions": [],   # rule-based choices worth reading (downgrades, exclusions, skips)
        "output": None,
    }
    t0 = time.perf_counter()
    try:
        yield entry
    except Exception as e:
        entry["error"] = f"{type(e).__name__}: {e}"
        raise
    finally:
        entry["ms"] = round((time.perf_counter() - t0) * 1000)
