"""LLM-as-judge over stored runs: grades meaning that code checks can't see.

Two narrow judges, aimed at the only agents whose output is a judgment call:
  evidence judge  one verdict per claim the analyzer made: does this quote actually support this
                  requirement? (Code already proves the quote is on the page; not that it means what
                  the analyzer says. Known case: "Catering ... at your next event" taken as seating 8.)
  report judge    one verdict per writer report: faithful to the confirmed facts, honest about what
                  still needs a call, a sound first pick, in the planner's voice.
The other agents are code (kb_search, link_checker, checker, scorer) or checked in code (query_writer),
so they get unit tests and code graders, not a judge.

The judge runs on gpt-5.4, a different model from the gpt-5.4-mini agents it grades. Before its
verdicts count, it must agree with evals/judge_cases.json (claims whose right answer this project has
already settled); and evals/judge/review_sheet.csv lets a person label a sample to measure agreement.

Usage:
  uv run -m evals.judge                      judge every stored run (traces/ and evals/results/)
  uv run -m evals.judge --results DIR        only that eval results folder
  uv run -m evals.judge --calibrate          compare the judge with the human labels in review_sheet.csv
                                             (judges labelled claims again if the rubric changed; writes calibration.json)
Each claim is judged once and cached (evals/judge/claim_cache.json); reruns only pay for new claims.
Results: evals/judge/results/<run>/ (claims.json, reports.json, judge_calls.json, summary.json)
"""

import argparse
import csv
import hashlib
import json
import random
import re
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from agent import ROOT, llm
from agent.agents.writer import brief
from agent.requirements import HOLIDAYS

JUDGE_DIR = ROOT / "evals" / "judge"
CACHE = JUDGE_DIR / "claim_cache.json"
SHEET = JUDGE_DIR / "review_sheet.csv"
CASES = ROOT / "evals" / "judge_cases.json"
BATCH = 20
JUDGE_MODEL_ROUTE = "judge"

Verdict = Literal["supports", "weak", "does_not_support"]


# ---------- the evidence judge

class ClaimVerdict(BaseModel):
    id: str
    verdict: Verdict
    reason: str = Field(description="One sentence: what the quote does or does not say.")


class ClaimBatch(BaseModel):
    verdicts: list[ClaimVerdict]


CLAIM_RULES = """You audit a restaurant planner. Each claim says a restaurant meets (match) or conflicts with
(mismatch) one requirement of a group, with a quote as evidence. Judge whether the quote, on its own words,
supports that status.

- supports: a reader would accept the quote as settling it. For a mismatch: the quote states a real conflict.
- weak: the quote points the right way but leaves real doubt for THIS request ("groups welcome" for a party
  of 15; "we can accommodate most dietary needs" for a gluten-free diner).
- does_not_support: the quote is about something else, contradicts the claim, or needs an assumption a
  careful person would not make.

Settled rules:
- Judge only the quote, not what you know about the restaurant.
- Cuisine or reputation never proves a diet (an Indian restaurant is not therefore halal).
- Catering, takeout or delivery says nothing about seating a group in the restaurant.
- A large-party policy (a gratuity for parties of 6+, private dining, "book your party") does support
  seating a large group.
- Opening: the quoted days must include the requested weekday and the hours must include the time.
  "Nightly", "daily", "every day" and "7 days" include every weekday.
  On a public holiday, regular weekly hours settle nothing; only a quote naming the holiday or its date does.
- Vegetarian is not vegan.
- Dishes typical of a cuisine establish it: tacos and burritos are Mexican food.
- A budget is a ceiling: a cheaper price range is within it ("$1-15" is within $$).
- One clearly labelled dish (vegan, gluten-free, halal) supports "has ... options": how many options there
  are affects the ranking, which is decided elsewhere.
- For opening, the quote must itself show hours covering the requested time; dinner hours elsewhere on the
  page don't count if the quote shows only lunch.
Return one verdict per claim id."""


# A verdict is only as good as the rubric that produced it: cached verdicts from another version of the
# rubric are judged again.
PROMPT_VERSION = 3  # 2: each claim states whether its date is a public holiday
# 3: "nightly"/"daily" cover every weekday. Judge run 20261211-145752 called "Dinner Nightly 5:00PM - 8:45PM"
#    weak for a Saturday ("does not mention Saturday") while its own calibration case says it supports.
RUBRIC = hashlib.sha1(f"{CLAIM_RULES}{PROMPT_VERSION}".encode()).hexdigest()[:8]


def claim_key(name: str, requirement: str, status: str, evidence: str) -> str:
    return hashlib.sha1("\x1f".join([name.lower(), requirement, status, evidence]).encode()).hexdigest()[:12]


def stored_runs(results: list[Path] | None) -> list[tuple[Path, dict]]:
    if results:
        files = [f for d in results for f in sorted(d.glob("*.json")) if f.name != "summary.json"]
    else:
        files = sorted((ROOT / "traces").glob("*.json")) + sorted(
            f for f in (ROOT / "evals" / "results").glob("*/*.json") if f.name != "summary.json")
    runs = []
    for f in files:
        d = json.loads(f.read_text())
        if d.get("ranked") is not None and d.get("requirements"):
            runs.append((f, d))
    return runs


def collect_claims(runs: list[tuple[Path, dict]]) -> dict[str, dict]:
    """Every model-made claim on a ranked pick, once, with where it appeared. Budget claims are skipped:
    code computes them from menu prices, so there is no model judgment to grade."""
    claims: dict[str, dict] = {}
    for f, d in runs:
        req = d.get("request") or d.get("case", {}).get("request", {})
        reqs = {r["key"]: r for r in d["requirements"]}
        for x in d["ranked"]:
            for key, j in x["judgments"].items():
                if j["status"] not in ("match", "mismatch") or j.get("basis") == "computed" or key not in reqs:
                    continue
                text = reqs[key]["text"]
                cid = claim_key(x["name"], text, j["status"], j["evidence"])
                c = claims.setdefault(cid, {
                    "id": cid, "restaurant": x["name"], "requirement_key": key, "requirement": text,
                    "party_size": req.get("party_size"), "status": j["status"], "evidence": j["evidence"],
                    "source_url": j.get("source_url"), "basis": j.get("basis"), "seen_in": [], "shown_top": 0})
                c["seen_in"].append(str(f.relative_to(ROOT)))
                c["shown_top"] += x.get("rank", 99) <= 4  # the writer sees the top 4
    return claims


def holiday_line(requirement: str) -> str:
    """Tell the judge, from the project's own holiday list, whether the date is a holiday. Left to guess,
    it called Saturday 2026-12-12 a holiday and rejected 20 correct opening claims (judge run 20261211-100427)."""
    m = re.search(r"\d{4}-\d{2}-\d{2}", requirement)
    if not m:
        return ""
    return f" · public holiday: {HOLIDAYS.get(m.group(), 'no, an ordinary day')}"


def claim_prompt(batch: list[dict]) -> str:
    lines = []
    for c in batch:
        lines.append(f"[{c['id']}] {c['restaurant']} · group of {c['party_size']} · requirement: {c['requirement']}"
                     f"{holiday_line(c['requirement'])} · status: {c['status']}\n    quote: {c['evidence']}")
    return "Claims:\n" + "\n".join(lines)


def judge_claims(claims: list[dict], calls: list) -> dict[str, dict]:
    """Verdicts by claim id. Each batch is one judge call, recorded like any agent call."""
    def one(batch):
        entry = {"agent": "evidence_judge", "calls": [], "claims": [c["id"] for c in batch]}
        try:
            out = llm.call(JUDGE_MODEL_ROUTE, entry, CLAIM_RULES, claim_prompt(batch), ClaimBatch)
            got = {v.id: {"verdict": v.verdict, "reason": v.reason} for v in out.verdicts}
        except RuntimeError as e:
            entry["error"], got = str(e), {}
        calls.append(entry)
        return got

    batches = [claims[i:i + BATCH] for i in range(0, len(claims), BATCH)]
    verdicts: dict[str, dict] = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for got in pool.map(one, batches):
            verdicts.update(got)
    return verdicts


# ---------- the report judge

class Criterion(BaseModel):
    passed: bool
    quote: str = Field(description="The report's own words this verdict rests on; empty if none.")
    reason: str = Field(description="One sentence.")


class ReportVerdict(BaseModel):
    faithful: Criterion
    honest_gaps: Criterion
    sound_pick: Criterion
    voice: Criterion
    worst_issue: str = Field(description="The single most important problem, or 'none'.")


REPORT_RULES = """You audit the short report a restaurant planner writes for a group. You get the brief the
writer was given (each place's confirmed facts, with quotes, and what is still to confirm) and the report.
Judge four things, each pass or fail, quoting the report's words your verdict rests on.

- faithful: every fact the report states about a place is in that place's "confirmed" list, its
  neighborhood, its distance or its price level. Nothing invented: no dishes, prices, atmosphere or claims the brief lacks.
  A fair paraphrase of a confirmed fact is fine ("gluten-free tacos" for "Tacos are a Gluten-Free Option").
- honest_gaps: anything from "still to confirm" that the report mentions is framed as something to check,
  never as fact. If the date is a holiday and opening is unconfirmed, it tells them to call ahead. If
  allergies are listed, it reminds them to tell the restaurant.
- sound_pick: the first recommendation is a sensible choice given the confirmed facts: usually the first
  place listed, or the report gives a real reason for another.
- voice: warm, direct and plain, talking to the group as "you"; like a helpful local, not an ad. No hype
  or superlatives the facts don't back, no emoji, at most one exclamation mark.
Be strict on faithful and honest_gaps: one invented or overstated fact fails it."""


def report_text(rep: dict) -> str:
    return f"{rep['headline']}\n\n" + "\n\n".join(rep["paragraphs"])


def judge_report(run: dict, calls: list) -> dict | None:
    rep = run.get("report")
    if not rep or not rep.get("paragraphs"):
        return None
    state = {"request": run.get("request") or run["case"]["request"], "requirements": run["requirements"],
             "ranked": run["ranked"]}
    user = f"BRIEF GIVEN TO THE WRITER:\n{brief(state)}\n\nREPORT:\n{report_text(rep)}"
    entry = {"agent": "report_judge", "calls": []}
    try:
        v = llm.call(JUDGE_MODEL_ROUTE, entry, REPORT_RULES, user, ReportVerdict).model_dump()
        v["passed"] = all(v[k]["passed"] for k in ("faithful", "honest_gaps", "sound_pick", "voice"))
    except RuntimeError as e:
        entry["error"], v = str(e), None
    calls.append(entry)
    return v


# ---------- checking the judge itself

def self_check(calls: list) -> dict:
    """The judge must agree with claims whose answer this project already settled."""
    cases = json.loads(CASES.read_text())["claims"]
    for c in cases:
        c["id"] = claim_key(c["restaurant"], c["requirement"], c["status"], c["evidence"])
    verdicts = judge_claims(cases, calls)
    misses = [{"case": c["why"], "expected": c["expected"], "judge": verdicts.get(c["id"], {}).get("verdict"),
               "reason": verdicts.get(c["id"], {}).get("reason")}
              for c in cases if verdicts.get(c["id"], {}).get("verdict") != c["expected"]]
    return {"cases": len(cases), "agreed": len(cases) - len(misses), "misses": misses}


def agreement(rows: list[dict]) -> dict:
    """Judge vs human on the labelled rows of the review sheet."""
    labelled = [r for r in rows if r.get("human_verdict", "").strip()]
    if not labelled:
        return {"labelled": 0}
    same = sum(r["human_verdict"].strip() == r["judge_verdict"] for r in labelled)
    confusion = Counter((r["human_verdict"].strip(), r["judge_verdict"]) for r in labelled)
    return {"labelled": len(labelled), "agree": same, "rate": round(same / len(labelled), 2),
            "disagreements": {f"human {h} / judge {j}": n for (h, j), n in confusion.items() if h != j}}


def calibrate(log=print) -> dict:
    """Judge vs the human labels, twice. The sheet keeps the verdict the judge gave when the sheet was made,
    and the rubric has changed since (PROMPT_VERSION), so the labelled claims the current rubric has not
    judged are judged now (cached like any claim) and agreement is reported against both."""
    rows = [r for r in read_sheet() if r["human_verdict"].strip()]
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    claims = collect_claims(stored_runs(None))
    stale = [r["id"] for r in rows if cache.get(r["id"], {}).get("rubric") != RUBRIC]
    missing = [r for r in stale if r not in claims]  # its run was deleted: can't rebuild the claim
    calls: list = []
    stamp = datetime.now().isoformat(timespec="seconds")
    if stale:
        log(f"Judging {len(stale) - len(missing)} labelled claims with the current rubric ({RUBRIC})")
        for cid, v in judge_claims([claims[i] for i in stale if i in claims], calls).items():
            cache[cid] = {**v, "model": llm.ROUTES[JUDGE_MODEL_ROUTE][0], "rubric": RUBRIC, "judged_at": stamp}
        CACHE.write_text(json.dumps(cache, indent=1, ensure_ascii=False))
    now = [{**r, "judge_verdict": cache[r["id"]]["verdict"], "judge_reason": cache[r["id"]]["reason"]}
           for r in rows if cache.get(r["id"], {}).get("rubric") == RUBRIC]
    sheet = {r["id"]: r["judge_verdict"] for r in rows}
    binary = lambda v: v == "supports"  # noqa: E731  proven vs not proven
    out = {
        "calibrated_at": stamp, "rubric": RUBRIC, "judge_model": llm.ROUTES[JUDGE_MODEL_ROUTE][0],
        "at_sheet_time": agreement(rows),
        "current_judge": {**agreement(now), "same_side": sum(binary(r["human_verdict"].strip()) == binary(r["judge_verdict"]) for r in now)},
        "changed_since_sheet": [{"id": r["id"], "restaurant": r["restaurant"], "requirement": r["requirement"],
                                 "sheet": sheet[r["id"]], "now": r["judge_verdict"], "human": r["human_verdict"].strip()}
                                for r in now if r["judge_verdict"] != sheet[r["id"]]],
        "disagree_now": [{"id": r["id"], "restaurant": r["restaurant"], "requirement": r["requirement"],
                          "quote": r["quote"], "human": r["human_verdict"].strip(), "judge": r["judge_verdict"],
                          "judge_reason": r["judge_reason"]}
                         for r in now if r["human_verdict"].strip() != r["judge_verdict"]],
        "not_rejudged": missing,
    }
    (JUDGE_DIR / "calibration.json").write_text(json.dumps(out, indent=1, ensure_ascii=False))
    if calls:
        (JUDGE_DIR / "calibration_calls.json").write_text(json.dumps(calls, indent=1, ensure_ascii=False))
    return out


def write_sheet(claims: dict[str, dict], cache: dict[str, dict], size: int = 30) -> None:
    """A sample for human labelling: every non-supporting claim the writer could see first, then supports."""
    if SHEET.exists():
        return  # never overwrite labels someone may have typed
    judged = [c for c in claims.values() if c["id"] in cache]
    flagged = [c for c in judged if cache[c["id"]]["verdict"] != "supports"]
    fine = [c for c in judged if cache[c["id"]]["verdict"] == "supports"]
    random.Random(7).shuffle(fine)
    sample = (sorted(flagged, key=lambda c: -c["shown_top"])[: size // 2] + fine)[:size]
    with SHEET.open("w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["id", "restaurant", "requirement", "status", "quote", "judge_verdict", "judge_reason",
                    "human_verdict (supports / weak / does_not_support)"])
        for c in sample:
            w.writerow([c["id"], c["restaurant"], c["requirement"], c["status"], c["evidence"],
                        cache[c["id"]]["verdict"], cache[c["id"]]["reason"], ""])


def read_sheet() -> list[dict]:
    with SHEET.open() as fh:
        rows = list(csv.DictReader(fh))
    return [{**r, "human_verdict": r.get("human_verdict (supports / weak / does_not_support)", "")} for r in rows]


# ---------- main

def run_judge(results: list[Path] | None = None, log=print) -> Path:
    """Judge the stored runs and write a results folder; log(text) reports progress (CLI prints, API streams)."""
    JUDGE_DIR.mkdir(parents=True, exist_ok=True)
    calls: list = []
    check = self_check(calls)
    log(f"Judge self-check: {check['agreed']}/{check['cases']} known cases agreed")
    for m in check["misses"]:
        log(f"  x {m['case']}: expected {m['expected']}, judge said {m['judge']} ({m['reason']})")

    runs = stored_runs([d.resolve() for d in results] if results else None)
    claims = collect_claims(runs)
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    cache = {k: v for k, v in cache.items() if v.get("rubric") == RUBRIC}
    new = [c for c in claims.values() if c["id"] not in cache]
    log(f"{len(runs)} stored runs · {len(claims)} distinct claims · {len(new)} not judged before")
    stamp = datetime.now().isoformat(timespec="seconds")
    for cid, v in judge_claims(new, calls).items():
        cache[cid] = {**v, "model": llm.ROUTES[JUDGE_MODEL_ROUTE][0], "rubric": RUBRIC, "judged_at": stamp}
    CACHE.write_text(json.dumps(cache, indent=1, ensure_ascii=False))

    judged = [{**c, **cache[c["id"]]} for c in claims.values() if c["id"] in cache]
    by_req = defaultdict(Counter)
    for c in judged:
        by_req[c["requirement_key"].split("_")[0]][c["verdict"]] += 1

    with_report = [(f, d) for f, d in runs if d.get("report")]
    log(f"Judging {len(with_report)} writer reports")
    with ThreadPoolExecutor(max_workers=4) as pool:
        report_verdicts = list(pool.map(lambda fd: judge_report(fd[1], calls), with_report))
    reports = [{"run": str(f.relative_to(ROOT)), "headline": d["report"]["headline"], **(v or {"error": True})}
               for (f, d), v in zip(with_report, report_verdicts)]

    # Old runs include bugs fixed since; the newest complete eval run is the current pipeline's score.
    complete = sorted(d for d in (ROOT / "evals" / "results").iterdir() if (d / "summary.json").exists())
    latest = str(complete[-1].relative_to(ROOT)) if complete else None
    current = [c for c in judged if latest and any(s.startswith(latest + "/") for s in c["seen_in"])]

    # A claim the judge rejects matters most when the writer could show it to the group as fact.
    shown = [c for c in judged if c["verdict"] != "supports" and c["shown_top"]]
    summary = {
        "judged_at": stamp, "judge_model": llm.ROUTES[JUDGE_MODEL_ROUTE][0], "self_check": check,
        "runs": len(runs), "claims": len(judged), "verdicts": dict(Counter(c["verdict"] for c in judged)),
        "by_requirement": {k: dict(v) for k, v in sorted(by_req.items())},
        "not_supported_in_top_4": len(shown),
        "latest_eval_run": {"folder": latest, "claims": len(current),
                            "verdicts": dict(Counter(c["verdict"] for c in current)),
                            "not_supported": [{"restaurant": c["restaurant"], "requirement": c["requirement"],
                                               "verdict": c["verdict"], "evidence": c["evidence"], "reason": c["reason"]}
                                              for c in current if c["verdict"] != "supports"]},
        "reports": {"judged": len(reports), "passed": sum(r.get("passed", False) for r in reports),
                    "failed_on": dict(Counter(k for r in reports for k in ("faithful", "honest_gaps", "sound_pick", "voice")
                                              if not r.get(k, {}).get("passed", True)))},
    }
    out = JUDGE_DIR / "results" / datetime.now().strftime("%Y%m%d-%H%M%S")
    out.mkdir(parents=True)
    (out / "claims.json").write_text(json.dumps(sorted(judged, key=lambda c: (c["verdict"] == "supports", -c["shown_top"])),
                                                indent=1, ensure_ascii=False))
    (out / "reports.json").write_text(json.dumps(reports, indent=1, ensure_ascii=False))
    (out / "judge_calls.json").write_text(json.dumps(calls, indent=1, ensure_ascii=False))
    (out / "summary.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
    write_sheet(claims, cache)

    log(f"\nClaims: {summary['verdicts']}")
    for k, v in summary["by_requirement"].items():
        log(f"  {k:<10} {dict(v)}")
    cur = summary["latest_eval_run"]
    log(f"Latest complete eval run ({cur['folder']}): {cur['claims']} claims · {cur['verdicts']}")
    log(f"Not supported, yet in a top-4 pick the writer sees (all runs): {len(shown)}")
    for c in sorted(shown, key=lambda c: -c["shown_top"])[:12]:
        log(f"  {c['verdict']:<16} {c['restaurant']} · {c['requirement']}\n"
              f"                   \"{c['evidence'][:90]}\" → {c['reason']}")
    log(f"\nReports: {summary['reports']['passed']}/{summary['reports']['judged']} passed")
    for r in reports:
        bad = [k for k in ("faithful", "honest_gaps", "sound_pick", "voice") if not r.get(k, {}).get("passed", True)]
        log(f"  {'PASS' if r.get('passed') else 'FAIL'} {r['run']}" + (f"  failed: {bad} · {r.get('worst_issue')}" if bad else ""))
    log(f"\nResults: {out.relative_to(ROOT)} · human review sheet: {SHEET.relative_to(ROOT)}")
    return out


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--results", action="append", type=Path, help="eval results folder(s); default: every stored run")
    p.add_argument("--calibrate", action="store_true", help="compare the judge with the human labels")
    a = p.parse_args()
    if a.calibrate:
        print(json.dumps(calibrate(), indent=2, ensure_ascii=False))
        return
    run_judge(a.results)



if __name__ == "__main__":
    main()
