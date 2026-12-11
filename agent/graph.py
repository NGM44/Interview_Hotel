"""The pipeline: nine dedicated agents in one LangGraph graph, each triggering the next.

  query_writer -> kb_search -> site_search -> web_search -> analyzer -> link_checker -> checker -> scorer
  -> writer

No queues: one graph run handles one request from start to finish. Agents share state
(agent/state.py) and each appends its own trace entry.
"""

from langgraph.graph import END, START, StateGraph

from agent.agents.analyzer import analyzer
from agent.agents.checker import checker
from agent.agents.kb_search import kb_search
from agent.agents.link_checker import link_checker
from agent.agents.query_writer import query_writer
from agent.agents.scorer import scorer
from agent.agents.site_search import site_search
from agent.agents.web_search import web_search
from agent.agents.writer import writer
from agent.state import PlannerState

PIPELINE = [
    ("query_writer", query_writer),   # requirements + search queries
    ("kb_search", kb_search),         # lane 1: our knowledge base
    ("site_search", site_search),     # lane 2: each candidate's own website (model + tools)
    ("web_search", web_search),       # lane 3: the open web
    ("analyzer", analyzer),           # match / mismatch / unknown per requirement, evidence checked
    ("link_checker", link_checker),   # drop web finds whose site is gone or hijacked
    ("checker", checker),             # merge duplicates, enforce hard requirements
    ("scorer", scorer),               # deterministic weighted ranking
    ("writer", writer),               # a short report in the planner's voice, checked in code
]


def build_graph():
    g = StateGraph(PlannerState)
    for name, fn in PIPELINE:
        g.add_node(name, fn)
    g.add_edge(START, PIPELINE[0][0])
    for (a, _), (b, _) in zip(PIPELINE, PIPELINE[1:]):
        g.add_edge(a, b)
    g.add_edge(PIPELINE[-1][0], END)
    return g.compile()


def run(request: dict) -> dict:
    return build_graph().invoke({"request": request, "excluded": [], "notes": [], "trace": []})
