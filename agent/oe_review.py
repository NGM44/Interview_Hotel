"""OE review: chat with a model about the OE runs selected on the Evals page (Operation Excellence section).

The model gets a compact digest of every selected run. Each digest holds what is needed to spot a
model's mistakes: the request, the requirements and queries the query writer produced, every model
call (prompt trimmed, answer whole: the analyzer's answers hold every judgment and quote),
each ranked pick's final status, the exclusions
and their reasons, the rule-based decisions, the written report, and the failed OE checks. It leaves
out the bulky search results. The full traces are still in traces/ and on the Operation Excellence page.

"Optimize" sends OPTIMIZE_PROMPT: find the irregularities, faults and mistakes the models made, and
say how to fix each one. The user can also type their own question. The model only suggests fixes;
it changes nothing. Every chat turn is logged with the OE tag.
"""

import json
import time

from agent import ROOT, llm
from agent.oe import TAG, log_, prompt_text

TRACES = ROOT / "traces"
MAX_CHARS = 600_000        # about 150k tokens of run data; the oldest selected runs are left out past this
PROMPT_CHARS = 2500        # each model prompt is trimmed to this; the answer is kept whole

SYSTEM = """You audit an AI restaurant planner for San Francisco. A pipeline of agents handles each search:
query_writer (a model) turns the group's request into requirements and search queries; kb_search
and web_search find candidates; site_search (a model with tools: search_site, read_page, at most 4 calls
per restaurant, locked to its own domain) checks each knowledge-base candidate's website; analyzer (a model) judges every requirement for every
candidate as match, mismatch or unknown with a quoted piece of evidence; link_checker, checker and
scorer apply rules in code; writer (a model) writes a short report from the confirmed facts only.

You are given the saved data of one or more runs as JSON, one object per run. Answer the user's
questions about these runs. Be specific: always name the run_id, the agent, the restaurant and the
requirement, and quote the evidence you are talking about. Separate what the data shows from what you
infer. If the data does not show something, say so instead of guessing. Each model prompt is cut to
its first 2,500 characters, so a quote missing from a prompt may sit in the part that was cut: say
"not visible in the saved prompt", not "invented". (The analyzer's quotes were already checked in code
against the full source text when the run happened.) Use short Markdown: headings,
bullet points, **bold** for the key finding. No tables."""

OPTIMIZE_PROMPT = """Review every selected run and find the irregularities, faults and mistakes the models made.
Look in particular for:
1. analyzer: a match or mismatch that its evidence quote does not support, a quote that does not say
   what is claimed, a status that contradicts the quote, or a score that is too high for weak evidence.
2. query_writer: requirements or queries that miss, add or change something the group asked for.
3. writer: a report that states something not in the confirmed facts, names a place that was not
   ranked, contradicts a pick's facts, or skips an important caveat (holiday hours, allergy, unconfirmed must).
4. The same restaurant judged differently across runs for the same requirement.
5. Ranking that looks wrong for the request (a weak pick above a strong one), and failed OE checks.
6. Model errors, fallbacks and rewrites, and anything else irregular.

Answer in this shape:
## Summary
Two or three sentences: how many runs, how many problems, the worst one.
## Problems
For each problem, most serious first: **severity (high/medium/low) · agent · run_id**, then what is
wrong, the quote that shows it, and why it matters to the group.
## Fixes
For each problem or group of problems: the concrete change (which agent, which prompt or rule, what
to add or check in code) that would stop it happening again.
If you find no problems in a category, skip it."""


def _trim(v, n=400):
    if isinstance(v, str):
        return v if len(v) <= n else v[:n] + "…"
    if isinstance(v, dict):
        return {k: _trim(x, n) for k, x in v.items()}
    if isinstance(v, list):
        return [_trim(x, n) for x in v]
    return v


def digest(t: dict) -> dict:
    """One run, compact: what a reviewer needs to judge the models, without the search results."""
    calls = []
    for step in t.get("trace") or []:
        for c in step.get("calls", []):
            if c.get("type") == "model":
                calls.append({"agent": step["agent"], "model": c.get("model"), "error": c.get("error"),
                              "prompt": (c.get("input") or "")[:PROMPT_CHARS], "answer": c.get("output")})
    oe = t.get("oe") or {}
    return {
        "run_id": t["run_id"],
        "request": prompt_text(t["request"]),
        "request_fields": t["request"],
        "requirements": [{"key": r["key"], "text": r["text"], "hard": r["hard"]} for r in t.get("requirements") or []],
        "plan": t.get("plan"),
        "model_calls": calls,
        "decisions": [{"agent": s["agent"], "decision": _trim(d, 300)}
                      for s in t.get("trace") or [] for d in s.get("decisions", [])],
        "agent_errors": [{"agent": s["agent"], "error": s["error"]} for s in t.get("trace") or [] if s.get("error")],
        "ranked": [{"rank": x["rank"], "name": x["name"], "origin": x["origin"], "area": x.get("area"),
                    "overall": x["overall"], "to_confirm": x.get("to_confirm"),
                    "penalties": [p["why"] for p in x.get("penalties", [])],
                    # The analyzer's own answers (model_calls) hold every judgment; here only the final
                    # status, which code may have changed (see decisions).
                    "final_status": {k: j["status"] for k, j in (x.get("judgments") or {}).items()}}
                   for x in t.get("ranked") or []],
        "excluded": _trim(t.get("excluded") or [], 300),
        "report": t.get("report"),
        "failed_checks": {k: c["detail"] for k, c in (oe.get("checks") or {}).items() if not c["pass"]},
    }


def load(run_ids: list[str]) -> tuple[str, list[str], list[str]]:
    """The JSON the model reads, the runs it holds, and the runs left out for size (oldest first)."""
    runs, size, sent, skipped = [], 0, [], []
    for rid in sorted(set(run_ids), reverse=True):  # newest first, so the size cap drops the oldest
        f = TRACES / f"{rid}.json"
        if not rid.replace("-", "").isdigit() or not f.exists():
            skipped.append(rid)
            continue
        t = json.loads(f.read_text())
        if t.get("tag") != TAG:
            skipped.append(rid)
            continue
        d = json.dumps(digest(t), ensure_ascii=False)
        if size + len(d) > MAX_CHARS:
            skipped.append(rid)
            continue
        runs.append(d)
        size += len(d)
        sent.append(rid)
    return "[\n" + ",\n".join(runs) + "\n]", sent, skipped


def chat(run_ids: list[str], messages: list[dict]) -> dict:
    """messages: the conversation so far, [{"role": "user"|"assistant", "content": str}], ending with
    the user's newest message. Returns the model's answer and what was sent."""
    data, sent, skipped = load(run_ids)
    if not sent:
        raise ValueError("none of the selected runs could be read")
    head = (f"The data of {len(sent)} selected run(s), newest first:\n\n{data}"
            + (f"\n\nLeft out (too large or unreadable): {', '.join(skipped)}" if skipped else ""))
    # The run data comes first and stays the same for the whole conversation, so the provider can
    # reuse it from its prompt cache on every follow-up.
    convo = [{"role": "user", "content": head}, {"role": "assistant", "content": "I have read the runs. What should I look at?"}]
    convo += [{"role": m["role"], "content": m["content"]} for m in messages if m.get("content")]
    last_error = None
    for model in llm.ROUTES["oe_review"]:
        t0 = time.perf_counter()
        try:
            resp = llm.client().responses.create(model=model, instructions=SYSTEM, input=convo, timeout=240)
        except Exception as e:
            last_error = f"{type(e).__name__}: {str(e)[:200]}"
            continue
        out = {"answer": resp.output_text, "model": model, "runs_sent": sent, "runs_skipped": skipped,
               "data_chars": len(data), "seconds": round(time.perf_counter() - t0, 1),
               "input_tokens": resp.usage.input_tokens, "output_tokens": resp.usage.output_tokens}
        log_.info(f"[{TAG}] review · {len(sent)} runs · {model} · {out['input_tokens']:,} in / "
                  f"{out['output_tokens']:,} out tokens · {out['seconds']}s · "
                  f"\"{messages[-1]['content'][:80]}\"")
        return out
    raise RuntimeError(f"the review model failed: {last_error}")
