"""Agent 3, restaurant-site search: a model with tools checks each candidate's own website.

This fills the knowledge base's unknowns (holiday hours, halal, group bookings) from the restaurant
itself, which is the most trustworthy source after our own data. For each candidate the model gets two
tools (agent/tools.py), search_site and read_page, and decides what to look up, in what order, and when
to stop. Code keeps the rules: both tools reach only that restaurant's domain, robots.txt is respected,
and there are at most MAX_TOOL_CALLS per restaurant. The pages the tools returned are what the analyzer
reads, and it still checks every quote against them.

If every model fails for a restaurant, one fixed search (the query writer's site_terms) is run instead,
as before tools. Skipped, and said so, without a TAVILY_KEY; one restaurant failing does not stop the others.
"""

from concurrent.futures import ThreadPoolExecutor

from select_seeds import host  # kb/scripts/select_seeds.py

from agent import llm, web
from agent.state import PlannerState
from agent.tools import site_tools
from agent.trace import traced

MAX_TOOL_CALLS = 4

INSTRUCTIONS = f"""You check one restaurant's own website for facts a dinner group needs, using two tools:
search_site (search that website) and read_page (read one page of it).
- Start with what our records could not confirm ("Still to check"), hard requirements first.
- Each search targets one or two facts, in words the site would use: "Christmas hours", "halal",
  "private dining large party", "menu". One fact per search finds more than a long list.
- On a holiday, regular weekly hours do not answer whether it is open: look for that holiday.
- Read a page only when a result looks like it holds the answer but its snippet stops short.
- You have at most {MAX_TOOL_CALLS} tool calls. Stop as soon as you have what you need, or when the site
  clearly does not say. Do not repeat a search that found nothing.
- Finish with one short line: what the site says, and what it does not. Never guess."""


def brief(rec: dict, unverified: list[str], requirements: list[dict]) -> str:
    reqs = "\n".join(f"- {'[hard] ' if r['hard'] else ''}{r['text']}" for r in requirements)
    todo = ", ".join(unverified) if unverified else "nothing flagged; confirm the hard requirements"
    return (f"Restaurant: {rec['name']}\nWebsite: {host(rec['website'])}\n\nThe group needs:\n{reqs}\n\n"
            f"Still to check: {todo}")


def site_search(state: PlannerState) -> dict:
    candidates = state.get("kb_candidates", [])
    terms = state["plan"]["site_terms"]
    requirements = state.get("requirements", [])
    with traced("site_search", {"restaurants": [c["record"]["name"] for c in candidates], "terms": terms,
                                "max_tool_calls": MAX_TOOL_CALLS}) as entry:
        if not web.available():
            why = web.unavailable_reason()
            entry["decisions"].append({"skipped": why})
            entry["output"] = {}
            return {"site_sources": {}, "notes": [f"Restaurant websites were not searched live ({why}), "
                                                  "so unknowns stay unknown."], "trace": [entry]}

        def one(c):
            rec, domain = c["record"], host(c["record"]["website"])
            sub, pages = {"calls": []}, []   # each restaurant records into its own list (threads)
            decision = {"restaurant": rec["name"], "id": rec["id"], "domain": domain}
            try:
                answer, used = llm.call_with_tools("site_search", sub, INSTRUCTIONS,
                                                   brief(rec, c["unverified"], requirements),
                                                   site_tools(domain, sub, pages), MAX_TOOL_CALLS)
                decision.update(how="tools", tool_calls=used, answer=answer or "(stopped: tool budget used up)")
            except RuntimeError:
                decision["how"] = "fixed search (every model failed)"
                try:
                    pages = web.search(f"{rec['name']} {terms}", sub, max_results=3, include_domains=[domain])
                except Exception as e:
                    decision["error"] = str(e)[:150]
            for call in sub["calls"]:
                call["restaurant"] = rec["id"]
            return rec["id"], pages, sub["calls"], decision

        with_site = [c for c in candidates if c["record"]["website"]]  # web-step records may have none
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(one, with_site))
        site_sources = {}
        for rid, pages, calls, decision in results:
            site_sources[rid] = pages
            entry["calls"] += calls
            entry["decisions"].append(decision)
        entry["output"] = {k: [s["url"] for s in v] for k, v in site_sources.items()}
    return {"site_sources": site_sources, "trace": [entry]}
