"""Replays: measure a rule or prompt change on runs already stored, without searching again.

  uv run -m evals.replay gates     the evidence rules (agent/evidence.py) against the LLM judge's verdicts
                                   on every claim it has graded. Free: no model call.
  uv run -m evals.replay writer    the current writer on the briefs of every stored report the judge graded,
                                   then the report judge on the new reports. Same inputs, so any change in
                                   the judge's pass rate is the writer's. Costs one writer call (two with a
                                   rewrite) and one judge call per report.

Both read the newest judge results folder (evals/judge/results/<run>/); writer writes reports_replay.json there.
"""

import argparse
import json
import re
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor

from agent import ROOT, evidence
from agent.agents.writer import problems, writer
from agent.agents.writer import Report
from evals.judge import judge_report

JUDGED = ROOT / "evals" / "judge" / "results"
CRITERIA = ("faithful", "honest_gaps", "sound_pick", "voice")


def latest() -> "Path":  # noqa: F821
    return sorted(d for d in JUDGED.iterdir() if (d / "claims.json").exists())[-1]


def gates() -> None:
    folder = latest()
    claims = json.loads((folder / "claims.json").read_text())
    table = defaultdict(Counter)
    for c in claims:
        key = c["requirement_key"]
        if c["status"] != "match" or not (key == "party" or key == "budget" or key.startswith("diet_")):
            continue
        wanted = re.search(r"within (\$+)", c["requirement"])
        why, cap = evidence.check(key, c["evidence"], wanted and wanted.group(1))
        table[key.split("_")[0]][(c["verdict"], "unknown" if why else "capped" if cap else "kept")] += 1
    print(f"Judge verdicts ({folder.relative_to(ROOT)}) vs what the evidence rules now do with each match:\n")
    for req, t in table.items():
        print(f"{req}")
        for verdict in ("supports", "weak", "does_not_support"):
            row = {k: t[(verdict, k)] for k in ("kept", "capped", "unknown") if t[(verdict, k)]}
            print(f"  judge {verdict:<17} {sum(row.values()):>4}  {row}")


def _state(run: dict) -> dict:
    return {"request": run.get("request") or run["case"]["request"], "requirements": run["requirements"],
            "ranked": run["ranked"], "excluded": run.get("excluded") or []}


def replay_writer() -> None:
    folder = latest()
    old = json.loads((folder / "reports.json").read_text())

    def one(row):
        run = json.loads((ROOT / row["run"]).read_text())
        state = _state(run)
        new = writer(state)
        rep = new["report"]
        fell_back = any("fallback" in d for d in new["trace"][0]["decisions"])
        rewrote = any("rewrite" in d for d in new["trace"][0]["decisions"])
        verdict = judge_report({**state, "report": rep}, [])
        code = problems(Report(**{k: rep[k] for k in ("headline", "top_pick", "paragraphs")}), state["ranked"],
                        state["excluded"], state["request"].get("allergies") or [], bool(state["request"].get("style")))
        return {"run": row["run"], "old_passed": row.get("passed", False),
                "old_failed": [k for k in CRITERIA if not row.get(k, {}).get("passed", True)],
                "new_passed": bool(verdict and verdict["passed"]),
                "new_failed": [k for k in CRITERIA if verdict and not verdict[k]["passed"]],
                "worst_issue": verdict and verdict["worst_issue"], "rewrote": rewrote, "template": fell_back,
                "code_problems": code, "report": rep}

    with ThreadPoolExecutor(max_workers=4) as pool:
        rows = list(pool.map(one, old))
    (folder / "reports_replay.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False))
    n = len(rows)
    print(f"Same {n} briefs, old writer vs current writer, graded by the report judge:")
    print(f"  passed        old {sum(r['old_passed'] for r in rows)}/{n}   new {sum(r['new_passed'] for r in rows)}/{n}")
    for k in CRITERIA:
        print(f"  failed {k:<12} old {sum(k in r['old_failed'] for r in rows):>2}   new {sum(k in r['new_failed'] for r in rows):>2}")
    print(f"  rewrites {sum(r['rewrote'] for r in rows)}, template fallbacks {sum(r['template'] for r in rows)}")
    for r in rows:
        if not r["new_passed"]:
            print(f"  FAIL {r['run']}: {r['new_failed']} · {r['worst_issue']}")
    print(f"\nWritten: {(folder / 'reports_replay.json').relative_to(ROOT)}")


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("what", choices=["gates", "writer"])
    a = p.parse_args()
    gates() if a.what == "gates" else replay_writer()


if __name__ == "__main__":
    main()
