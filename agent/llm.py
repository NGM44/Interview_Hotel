"""Model routing. Each agent that calls a model has a route: a primary model, then fallbacks.

Slow or down: each call has a timeout; the primary gets one retry, then the next model is tried.
Wrong: structured outputs (Pydantic schemas) reject malformed answers, and the agents check the
content in code (e.g. that quoted evidence really appears in the source).
"""

import json
import os
import time

from dotenv import load_dotenv
from openai import OpenAI
from pydantic import BaseModel

from agent import ROOT

load_dotenv(ROOT / ".env")

ROUTES = {
    "query_writer": ["gpt-5.4-mini", "gpt-5.4"],
    "analyzer": ["gpt-5.4-mini", "gpt-5.4"],
    "writer": ["gpt-5.4-mini", "gpt-5.4"],
    "site_search": ["gpt-5.4-mini", "gpt-5.4"],
    # The eval judge grades the agents above, so it runs on a different model and never falls back
    # to the model it is grading (evals/judge.py).
    "judge": ["gpt-5.4"],
    # Reviews OE runs for the models' mistakes (agent/oe_review.py); like the judge, not the graded model.
    "oe_review": ["gpt-5.4"],
}
TIMEOUT_S = 90
_client: OpenAI | None = None


def client() -> OpenAI:
    global _client
    if _client is None:
        if not os.environ.get("OPEN_API_KEY"):
            raise RuntimeError("OPEN_API_KEY missing from .env")
        _client = OpenAI(api_key=os.environ["OPEN_API_KEY"], max_retries=0)
    return _client


def call(agent: str, entry: dict, instructions: str, user: str, schema: type[BaseModel]) -> BaseModel:
    """Run one structured model call along the agent's route, recording every attempt in the trace."""
    route = ROUTES[agent]
    attempts = [route[0], route[0], *route[1:]]  # primary twice, then each fallback once
    for model in attempts:
        t0 = time.perf_counter()
        call_rec = {"type": "model", "model": model, "input_chars": len(user), "input": user[:6000]}
        try:
            resp = client().responses.parse(model=model, instructions=instructions, input=user,
                                            text_format=schema, timeout=TIMEOUT_S)
            call_rec.update(ms=round((time.perf_counter() - t0) * 1000),
                            input_tokens=resp.usage.input_tokens, output_tokens=resp.usage.output_tokens,
                            output=resp.output_parsed.model_dump())
            entry["calls"].append(call_rec)
            return resp.output_parsed
        except Exception as e:
            call_rec.update(ms=round((time.perf_counter() - t0) * 1000), error=f"{type(e).__name__}: {str(e)[:200]}")
            entry["calls"].append(call_rec)
    raise RuntimeError(f"every model on the {agent} route failed")


# ---------------------------------------------------------------- tool use
# Here the model decides which tool to call and with what arguments; code runs the tool (agent/tools.py)
# and enforces the budget. The model never runs anything itself.

BUDGET_SPENT = "Not run: the tool budget is used up. Stop searching and answer."


def run_tool(tools: dict, fc, entry: dict) -> str:
    """Run one tool call the model asked for. Never raises: a bad call comes back to the model as text."""
    tool = tools.get(fc.name)
    if not tool:
        entry["calls"].append({"type": "tool", "tool": fc.name, "error": "unknown tool"})
        return f"Error: there is no tool named {fc.name!r}. Tools: {', '.join(tools)}."
    try:
        args = json.loads(fc.arguments or "{}")
    except json.JSONDecodeError:
        entry["calls"].append({"type": "tool", "tool": fc.name, "error": "arguments are not JSON"})
        return "Error: the arguments were not valid JSON."
    try:
        return tool.fn(args)
    except Exception as e:  # the tool has recorded its own call (one record per call); report, don't raise
        return f"Error: {fc.name} failed ({type(e).__name__}). Try something else or answer."


def _respond(model: str, instructions: str, convo: list, tools: list, entry: dict):
    """One model turn, recorded in the trace: the tool calls it asked for, or its final answer."""
    t0 = time.perf_counter()
    first = convo[0]["content"] if len(convo) == 1 else None
    rec = {"type": "model", "model": model, "input_chars": len(first) if first else None,
           "input": first[:6000] if first else f"(continues with {len(convo) - 1} earlier items and tool results)"}
    try:
        # One tool call per turn: the model sees each result before choosing the next call or stopping.
        # Allowed to call in parallel, it spent the whole budget in its first turn (eval run 20261211-140554).
        resp = client().responses.create(model=model, instructions=instructions, input=convo, tools=tools,
                                         parallel_tool_calls=False, timeout=TIMEOUT_S)
    except Exception as e:
        rec.update(ms=round((time.perf_counter() - t0) * 1000), error=f"{type(e).__name__}: {str(e)[:200]}")
        entry["calls"].append(rec)
        raise
    asked = [{"tool": o.name, "arguments": o.arguments} for o in resp.output if o.type == "function_call"]
    rec.update(ms=round((time.perf_counter() - t0) * 1000), input_tokens=resp.usage.input_tokens,
               output_tokens=resp.usage.output_tokens, output={"tool_calls": asked, "text": resp.output_text})
    entry["calls"].append(rec)
    return resp


def call_with_tools(agent: str, entry: dict, instructions: str, user: str, tools: list, max_tool_calls: int,
                    respond=None) -> tuple[str, int]:
    """Let the model call tools until it answers in text or the budget of tool calls is spent.

    Returns (final answer, tool calls run); the answer is "" when the budget ran out first. A call past the
    budget is not run. If a model fails, the next one on the route starts over; the budget is shared, so a
    retry can never run more tools than the budget allows. Raises RuntimeError if every model fails.
    `respond` is replaceable so tests can script the model's turns.
    """
    respond = respond or _respond
    by_name = {t.name: t for t in tools}
    schemas = [t.schema for t in tools]
    route = ROUTES[agent]
    used = 0
    for model in [route[0], route[0], *route[1:]]:
        convo = [{"role": "user", "content": user}]
        try:
            while True:
                resp = respond(model, instructions, convo, schemas, entry)
                asked = [o for o in resp.output if o.type == "function_call"]
                if not asked:
                    return resp.output_text, used
                convo += resp.output
                for fc in asked:
                    if used >= max_tool_calls:
                        out = BUDGET_SPENT
                    else:
                        used += 1
                        out = run_tool(by_name, fc, entry)
                    convo.append({"type": "function_call_output", "call_id": fc.call_id, "output": out})
                if used >= max_tool_calls:
                    return "", used  # budget spent: stop without paying for another model turn
        except Exception:
            continue  # the failed turn is already in the trace
    raise RuntimeError(f"every model on the {agent} route failed")
