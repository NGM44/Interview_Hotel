"""Agent 4, general web search: the open-web lane, for restaurants the knowledge base doesn't have.

Runs every query the query writer wrote and keeps each page once. Skipped, and said so, without a
TAVILY_KEY.
"""

from agent import web
from agent.state import PlannerState
from agent.trace import traced

RESULTS_PER_QUERY = 5


def web_search(state: PlannerState) -> dict:
    queries = state["plan"]["web_queries"]
    with traced("web_search", {"queries": queries}) as entry:
        if not web.available():
            why = web.unavailable_reason()
            entry["decisions"].append({"skipped": why})
            entry["output"] = []
            return {"web_sources": [], "notes": [f"The open web was not searched ({why}), so only "
                                                 "knowledge-base restaurants are considered."], "trace": [entry]}
        sources, seen = [], set()
        for q in queries:
            try:
                for r in web.search(q, entry, max_results=RESULTS_PER_QUERY):
                    if r["url"] not in seen:
                        seen.add(r["url"])
                        sources.append({**r, "query": q})
            except Exception as e:
                entry["decisions"].append({"failed_query": q, "error": str(e)[:150]})
        entry["output"] = [s["url"] for s in sources]
    return {"web_sources": sources, "trace": [entry]}
