"""Agent 1, query writer: turns the form into checkable requirements and writes the search queries.

Requirements come from code (stable keys). The model writes the queries (web phrasings for the
general search, and the words to look for on each restaurant's own site) and picks the dishes the
group wants, reading every answer together: the free-text note, the cuisines, the style. Code keeps
a dish only if its words are in what the group wrote, and adds a soft "has <dish> on the menu"
requirement for each; kb_search ranks restaurants with that dish on their menu first. If the model
fails, a template plan is used (no dishes) and the trace says so.
"""

from pydantic import BaseModel, Field

from agent import llm
from agent.requirements import (PlanRequest, build_requirements, dish_requirements, grounded_dishes,
                                holiday)
from agent.state import PlannerState
from agent.trace import traced


class Plan(BaseModel):
    summary: str = Field(description="One sentence restating what the group needs.")
    web_queries: list[str] = Field(description="2-3 different web search phrasings.")
    site_terms: str = Field(description="A few words to search for on a restaurant's own website to settle the "
                                        "hard requirements, e.g. 'halal gluten-free large party Christmas hours'.")
    dishes: list[str] = Field(description="Specific dishes or menu items the group wants, in their words, as a "
                                          "menu would name them (e.g. 'birria tacos', 'dumplings'). Empty if none.")


INSTRUCTIONS = """You write web search queries for a restaurant planner in San Francisco.
Rules:
- Positive keywords only. Search engines ignore "not", "without" and "no": "no pork" retrieves pork.
- Every web query names the neighborhood and San Francisco.
- Give 2-3 different phrasings, so a restaurant missed by one is found by another: one led by the
  dietary needs and cuisine, one led by group size, and, when the date is a holiday, one about
  opening on that holiday.
- Keep each query under 12 words. Do not invent requirements the group did not ask for.
- Read every answer together, including the free-text note, to pick the dishes: something they want to
  eat, written in the note ("we're craving birria tacos") or typed as a cuisine that is really a dish
  ("ramen", "dim sum"). Use the group's own words. A cuisine is not a dish ("Mexican" gives none), and
  a mood is not a dish ("something warm" gives none). Put any dish in one web query and in site_terms."""


def template_plan(req: PlanRequest) -> Plan:
    diets = " ".join(d.replace("_", "-") for d in req.diets)
    base = f"{req.neighborhood} San Francisco"
    queries = [f"{diets} {' '.join(req.cuisines)} restaurants {base}".strip(),
               f"restaurants for large groups {req.party_size} people {base}"]
    if holiday(req):
        queries.append(f"restaurants open {holiday(req)} {base}")
    return Plan(summary=f"Restaurant for {req.party_size} in {req.neighborhood}.", web_queries=queries,
                site_terms=" ".join(filter(None, [diets, "large party reservations", holiday(req) or "hours"])),
                dishes=[])


def query_writer(state: PlannerState) -> dict:
    req = PlanRequest(**state["request"])
    requirements = build_requirements(req)
    notes = []
    with traced("query_writer", {"request": state["request"]}) as entry:
        entry["decisions"].append({"requirements": requirements})
        user = (f"Form answers: {req.model_dump_json(exclude_none=True)}\n"
                f"Holiday: {holiday(req) or 'none'}\n"
                "Requirements to search for:\n" + "\n".join(f"- {r['text']}" for r in requirements))
        try:
            plan = llm.call("query_writer", entry, INSTRUCTIONS, user, Plan)
        except RuntimeError as e:
            plan = template_plan(req)
            entry["decisions"].append({"fallback": f"template plan used: {e}"})
            notes.append("The query writer's model failed, so template search queries were used.")
        plan.dishes, dropped = grounded_dishes(plan.dishes, req)
        if dropped:
            entry["decisions"].append({"dishes_dropped": dropped, "why": "not in what the group wrote"})
        if plan.dishes:
            requirements = requirements + dish_requirements(plan.dishes)
            entry["decisions"].append({"dish_requirements": dish_requirements(plan.dishes)})
        entry["output"] = plan.model_dump()
    return {"requirements": requirements, "plan": plan.model_dump(), "notes": notes, "trace": [entry]}
