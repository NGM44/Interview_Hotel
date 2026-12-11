"""The state passed from agent to agent through the LangGraph pipeline.

Each agent reads what earlier agents wrote and adds its own keys. `excluded`, `notes` and `trace`
are append-only: every agent adds to them, none overwrites them.
"""

import operator
from typing import Annotated, TypedDict


class PlannerState(TypedDict, total=False):
    request: dict                                   # the form answers (see requirements.PlanRequest)
    requirements: list[dict]                        # {key, text, hard}; written by query_writer
    plan: dict                                      # {summary, web_queries, site_terms}; query_writer
    kb_candidates: list[dict]                       # {record, unverified}; kb_search
    site_sources: dict                              # restaurant id -> [{url, title, content}]; site_search
    web_sources: list[dict]                         # [{url, title, content, query}]; web_search
    candidates: list[dict]                          # restaurants with judged requirements; analyzer onward
    ranked: list[dict]                              # final order with scores; scorer
    report: dict                                    # {headline, top_pick, paragraphs, words}; writer
    excluded: Annotated[list[dict], operator.add]   # {name, stage, reasons}
    notes: Annotated[list[str], operator.add]       # what the pipeline could not do, said plainly
    trace: Annotated[list[dict], operator.add]      # one entry per agent, with every model and tool call
