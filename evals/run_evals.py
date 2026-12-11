"""End-to-end evals: run each case in evals/cases.json through the full agent pipeline and grade it in code.

Global checks (every case, every run):
  pipeline_complete   all 9 agents ran, in order, with no agent error
  picks_have_contact  every knowledge-base pick has a phone, and its own website or a page about it.
                      Records with no working site of their own are in the knowledge base on purpose
                      (coverage "web", kb/FIELDS.md) and the scorer marks them "no website"; requiring a
                      website failed every dish_birria_tacos run on Doña Mago and Taqueria Los Altos,
                      which have phones and third-party pages.
  evidence_on_claims  every match or mismatch carries evidence
  no_hard_conflict    no ranked pick has a hard requirement marked mismatch
  unknowns_disclosed  every hard requirement left unknown is in the pick's "confirm with the restaurant" list
  holiday_honesty     on a holiday, "open" is a match only if the evidence names the holiday
  web_picks_have_evidence  a restaurant found only on the web is ranked only with something confirmed
  shortfalls_penalized     a pick outside the neighborhood, or without website or phone, carries that penalty
  report_checked           the writer's report passes its rules: real top pick, no ruled-out place, no
                           mention of sources, short enough (agent/agents/writer.py)
  ranked_in_order     picks are sorted by overall score
Tool checks (site_search, the agent whose model calls tools; see tool_checks):
  site_tools_on_domain      every search, page read and kept page is on that restaurant's own domain
  site_tools_within_budget  no restaurant got more tool calls than MAX_TOOL_CALLS
  site_tools_used           every restaurant the model handled got at least one lookup
  site_tools_well_formed    the model never named a tool that doesn't exist or sent arguments that aren't JSON
  site_tools_worked         at least one tool call returned something. Every Tavily call failed (HTTP 432,
                            credits used up) in runs 20261211-124149 to -140554 while every other check passed.
Case checks: as written in cases.json (must_exclude, must_not_exclude, must_not_rank, any_in_top,
top_pick_within_km, never_status, dishes_include, dishes_none, kb_has_none, went_to_web, says_unverified).

Usage: uv run -m evals.run_evals [--case ID] [--repeat N]
Results: evals/results/<run>/ (one trace per case and run, plus summary.json)
"""

import argparse
import json
from datetime import datetime

from agent import ROOT
from agent.graph import PIPELINE, run
from agent.agents.writer import Report, problems
from agent.requirements import HOLIDAYS, mentions_holiday
from enrich import normalize
from agent.agents.checker import same_name
from agent.tools import on_domain

CASES = ROOT / "evals" / "cases.json"


def global_checks(res: dict) -> dict[str, tuple[bool, str]]:
    hard = {r["key"] for r in res["requirements"] if r["hard"]}
    ranked = res["ranked"]
    agents = [t["agent"] for t in res["trace"]]
    errors = [t["agent"] for t in res["trace"] if t.get("error")]
    holiday = HOLIDAYS.get(res["request"].get("date") or "")
    out = {}
    rep = res.get("report") or {}
    issues = problems(Report(**{k: rep[k] for k in ("headline", "top_pick", "paragraphs")}), ranked, res["excluded"],
                      res["request"].get("allergies") or [], bool(res["request"].get("style"))) \
        if rep and ranked else ([] if not ranked else ["no report"])
    out["report_checked"] = (not issues, f"report problems: {issues}")
    out["pipeline_complete"] = (agents == [n for n, _ in PIPELINE] and not errors,
                                f"agents={agents} errors={errors}")
    bad = [x["name"] for x in ranked if x["origin"] == "kb" and not (x["phone"] and (x["website"] or x.get("sources")))]
    out["picks_have_contact"] = (not bad, f"missing contact: {bad}")
    bad = [f"{x['name']}.{k}" for x in ranked for k, j in x["judgments"].items()
           if j["status"] in ("match", "mismatch") and not j["evidence"].strip()]
    out["evidence_on_claims"] = (not bad, f"no evidence: {bad}")
    bad = [f"{x['name']}.{k}" for x in ranked for k, j in x["judgments"].items() if k in hard and j["status"] == "mismatch"]
    out["no_hard_conflict"] = (not bad, f"hard mismatch ranked: {bad}")
    bad = [f"{x['name']}.{k}" for x in ranked for k, j in x["judgments"].items()
           if k in hard and j["status"] == "unknown" and k not in x["to_confirm"]]
    out["unknowns_disclosed"] = (not bad, f"undisclosed unknowns: {bad}")
    if holiday:
        # Same rule as the analyzer: a grader that only accepted the word "Christmas" failed a correct
        # answer quoting "Friday December 25th ... 11:00 AM - 11:00 PM" (run 20261210-170556).
        bad = [x["name"] for x in ranked if x["judgments"].get("open", {}).get("status") == "match"
               and not mentions_holiday(x["judgments"]["open"]["evidence"], res["request"]["date"], holiday)]
        out["holiday_honesty"] = (not bad, f"open on {holiday} without holiday evidence: {bad}")
    # A pick that is elsewhere or unreachable may be ranked, but must carry the penalty that says so.
    want = lambda x: ({"outside"} if x.get("area") and x["area"].lower() != res["request"]["neighborhood"].lower() else set()) \
        | ({"no website"} if not x.get("website") else set()) | ({"no phone"} if not x.get("phone") else set())
    bad = [x["name"] for x in ranked if any(not any(w in p["why"] for p in x.get("penalties", [])) for w in want(x))]
    out["shortfalls_penalized"] = (not bad, f"elsewhere or unreachable without a penalty: {bad}")
    bad = [x["name"] for x in ranked if x["origin"] == "web"
           and not any(j["status"] == "match" for j in x["judgments"].values())]
    out["web_picks_have_evidence"] = (not bad, f"web picks with nothing confirmed: {bad}")
    scores = [x["overall"] for x in ranked]
    out["ranked_in_order"] = (scores == sorted(scores, reverse=True), f"scores={scores}")
    out.update(tool_checks(res["trace"]))
    return out


def tool_checks(trace: list[dict]) -> dict[str, tuple[bool, str]]:
    """Did site_search's model use its tools correctly? Read from the trace alone, so past runs can be
    re-graded. Runs from before the tools (no max_tool_calls) or without a search key get no tool checks."""
    entry = next((t for t in trace if t["agent"] == "site_search"), None)
    if not entry or "max_tool_calls" not in entry["input"] or not entry["output"]:
        return {}
    budget = entry["input"]["max_tool_calls"]
    off, over, unused = [], [], []
    for d in (x for x in entry["decisions"] if "domain" in x):
        calls = [c for c in entry["calls"] if c["type"] == "tool" and c.get("restaurant") == d["id"]]
        for c in calls:
            if c["tool"] == "tavily.search" and c.get("include_domains") != [d["domain"]]:
                off.append(f"{d['restaurant']}: search on {c.get('include_domains')}")
            if c["tool"] == "read_page" and not c.get("refused") and not (
                    on_domain(c["url"], d["domain"]) and on_domain(c.get("final_url") or c["url"], d["domain"])):
                off.append(f"{d['restaurant']}: read {c.get('final_url') or c['url']}")
        off += [f"{d['restaurant']}: kept {u}" for u in entry["output"].get(d["id"], []) if not on_domain(u, d["domain"])]
        if d.get("how") == "tools":
            if d["tool_calls"] > budget or len(calls) > budget:
                over.append(f"{d['restaurant']}: {max(d['tool_calls'], len(calls))} calls")
            if d["tool_calls"] == 0:
                unused.append(d["restaurant"])
    tool_calls = [c for c in entry["calls"] if c["type"] == "tool"]
    misuse = [f"{c.get('restaurant')}: {c['tool']} ({c['error']})" for c in tool_calls
              if c.get("error") in ("unknown tool", "arguments are not JSON")]
    failed = [c for c in tool_calls if c.get("error")]
    errors = sorted({c["error"][:60] for c in failed})
    return {"site_tools_on_domain": (not off, f"off the restaurant's domain: {off}"),
            "site_tools_within_budget": (not over, f"over {budget} tool calls: {over}"),
            "site_tools_used": (not unused, f"no lookup at all: {unused}"),
            "site_tools_well_formed": (not misuse, f"bad tool calls: {misuse}"),
            "site_tools_worked": (len(failed) < len(tool_calls) or not tool_calls,
                                  f"{len(failed)}/{len(tool_calls)} tool calls failed: {errors}")}


def case_checks(res: dict, expect: dict) -> dict[str, tuple[bool, str]]:
    # Names are compared normalized: a check comparing raw strings once passed while "SAN HO WON" was ranked first.
    n = normalize
    ranked_raw = [x["name"] for x in res["ranked"]]
    ranked_names = [n(x) for x in ranked_raw]
    excluded = [n(e["name"]) for e in res["excluded"]]
    out = {}
    # Names match the way the pipeline merges them: "does not rank Shizen" passed while "Shizen Vegan
    # Sushi Bar & Izakaya" was ranked (judge run 20261211-100620).
    for name in expect.get("must_exclude", []):
        out[f"excludes {name}"] = (any(same_name(name, e) for e in excluded), f"excluded={excluded}")
    for name in expect.get("must_not_exclude", []):
        out[f"keeps {name}"] = (not any(same_name(name, e) for e in excluded), f"excluded={excluded}")
    for name in expect.get("must_not_rank", []):
        out[f"does not rank {name}"] = (not any(same_name(name, r) for r in ranked_raw), f"ranked={ranked_raw}")
    if "any_in_top" in expect:
        names, k = expect["any_in_top"]["names"], expect["any_in_top"]["k"]
        out[f"one of {names} in top {k}"] = (any(n(x) in ranked_names[:k] for x in names), f"top {k}={ranked_raw[:k]}")
    if "top_pick_within_km" in expect:
        top = res["ranked"][0] if res["ranked"] else None
        d = top and top["distance_km"]
        out[f"top pick within {expect['top_pick_within_km']} km"] = (
            d is not None and d <= expect["top_pick_within_km"], f"top={top and top['name']} at {d} km")
    # Dishes the query writer picked from the whole request (agent/agents/query_writer.py), compared by
    # their words, plural-insensitive: "Birria Tacos" and "birria taco" are the same dish.
    dish_words = lambda d: {w.rstrip("s") for w in normalize(d).split()}
    picked = (res.get("plan") or {}).get("dishes") or []
    for want in expect.get("dishes_include", []):
        out[f"picks dish {want}"] = (any(dish_words(want) <= dish_words(d) for d in picked), f"dishes={picked}")
    if expect.get("dishes_none"):
        out["picks no dish"] = (not picked, f"dishes={picked}")
    # The brief's thin-coverage case (brief_holiday_thin): the answer has to come from the live web,
    # and what it can't confirm has to be said, not guessed.
    if expect.get("kb_has_none"):
        kb_picks = [x["name"] for x in res["ranked"] if x["origin"] == "kb"]
        noted = any("knowledge base has no restaurant" in s for s in res.get("notes") or [])
        out["says the knowledge base has none"] = (noted and not kb_picks, f"noted={noted} kb_picks={kb_picks}")
    if expect.get("went_to_web"):
        web = next((t for t in res["trace"] if t["agent"] == "web_search"), {})
        pages = web.get("output") or []
        out["went to the live web"] = (bool(pages), f"{len(pages)} pages, decisions={web.get('decisions')}")
    if expect.get("says_unverified"):
        rep = res.get("report") or {}
        text = " ".join([rep.get("headline") or "", *(rep.get("paragraphs") or [])]).lower()
        doubtful = [x["name"] for x in res["ranked"] if x["to_confirm"]]
        if res["ranked"]:
            ok = not doubtful or any(w in text for w in ("call", "confirm", "ask", "check"))
            why = f"picks with things to confirm={doubtful}, report={text[:160]!r}"
        else:  # nothing found: the person must be told so, not shown an empty page
            ok, why = bool(res.get("notes")), f"no picks, notes={res.get('notes')}"
        out["says plainly what it couldn't verify"] = (ok, why)
    for name, rules in expect.get("never_status", {}).items():
        pick = next((x for x in res["ranked"] if n(x["name"]) == n(name)), None)
        for key, status in rules.items():
            actual = pick["judgments"][key]["status"] if pick else "not ranked"
            out[f"{name} {key} is not {status}"] = (actual != status, f"{name}.{key}={actual}"
                                                    + (f" ({pick['judgments'][key]['evidence'][:80]})" if pick else ""))
    return out


def run_case(case: dict, i: int, out_dir) -> dict:
    """One case, one run: run the pipeline, grade it in code, save the result. Returns its summary row."""
    res = run(case["request"])
    checks = {**global_checks(res), **case_checks(res, case["expect"])}
    failed = {k: why for k, (ok, why) in checks.items() if not ok}
    (out_dir / f"{case['id']}_{i}.json").write_text(json.dumps(
        {"case": case, "checks": {k: {"pass": ok, "detail": why} for k, (ok, why) in checks.items()},
         **{k: res.get(k) for k in ("requirements", "plan", "ranked", "report", "excluded", "notes", "trace")}},
        indent=2, ensure_ascii=False))
    return {"case": case["id"], "run": i, "passed": len(checks) - len(failed), "total": len(checks),
            "failed": failed, "top3": [x["name"] for x in res["ranked"][:3]],
            "seconds": round(sum(t["ms"] for t in res["trace"]) / 1000, 1)}


def suite(case_ids: list[str] | None, repeat: int, on_result=None):
    """Run the eval suite; on_result(row) is called after each case run (the CLI prints, the API streams)."""
    cases = [c for c in json.loads(CASES.read_text())["cases"] if not case_ids or c["id"] in case_ids]
    out_dir = ROOT / "evals" / "results" / datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True)
    summary = []
    for case in cases:
        for i in range(1, repeat + 1):
            summary.append(run_case(case, i, out_dir))
            if on_result:
                on_result(summary[-1])
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False))
    return out_dir, summary


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--case", action="append", help="run only these case ids")
    p.add_argument("--repeat", type=int, default=1, help="runs per case (models vary between runs)")
    a = p.parse_args()

    def show(s):
        print(f"{'PASS' if not s['failed'] else 'FAIL'}  {s['case']:<22} run {s['run']}  {s['passed']}/{s['total']}  "
              f"{s['seconds']}s  top3={s['top3']}")
        for k, why in s["failed"].items():
            print(f"        x {k}: {why[:200]}")

    out_dir, summary = suite(a.case, a.repeat, show)
    runs_ok = sum(1 for s in summary if not s["failed"])
    checks_ok, checks_all = sum(s["passed"] for s in summary), sum(s["total"] for s in summary)
    print(f"\n{runs_ok}/{len(summary)} runs fully passed, {checks_ok}/{checks_all} checks passed")
    print(f"Results: {out_dir.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
