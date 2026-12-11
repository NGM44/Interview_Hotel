"""Tests for tool use: the loop in agent/llm.py, the site tools in agent/tools.py, the site_search agent,
and the eval's tool checks. No network and no model: model turns are scripted, tools are faked."""

import json
from types import SimpleNamespace

import agent  # noqa: F401  (makes kb/ importable)
from agent import llm, tools, web
from agent.agents import site_search as ss
from evals.run_evals import tool_checks


def call(name, args, i=0):
    return SimpleNamespace(type="function_call", name=name, arguments=json.dumps(args) if isinstance(args, dict)
                           else args, call_id=f"c{i}")


def turn(*calls, text=""):
    return SimpleNamespace(output=list(calls), output_text=text)


def scripted(*turns):
    """A fake model that plays the given turns in order, then keeps answering in text."""
    seen = []

    def respond(model, instructions, convo, schemas, entry):
        seen.append([dict(x) if isinstance(x, dict) else x for x in convo])
        return turns[len(seen) - 1] if len(seen) <= len(turns) else turn(text="done")
    respond.seen = seen
    return respond


def counting_tool(name="search_site"):
    ran = []
    return tools.Tool(name, "test", {"query": {"type": "string"}}, lambda a: ran.append(a) or "result"), ran


def test_model_that_answers_runs_no_tools():
    t, ran = counting_tool()
    answer, used = llm.call_with_tools("site_search", {"calls": []}, "", "hi", [t], 4,
                                       respond=scripted(turn(text="nothing to check")))
    assert (answer, used, ran) == ("nothing to check", 0, [])


def test_tool_result_goes_back_to_the_model():
    t, ran = counting_tool()
    respond = scripted(turn(call("search_site", {"query": "halal"})), turn(text="halal: yes"))
    answer, used = llm.call_with_tools("site_search", {"calls": []}, "", "hi", [t], 4, respond=respond)
    assert answer == "halal: yes" and used == 1 and ran == [{"query": "halal"}]
    second_turn = respond.seen[1]
    assert {"type": "function_call_output", "call_id": "c0", "output": "result"} in second_turn


def test_budget_stops_a_model_that_never_stops():
    t, ran = counting_tool()
    respond = scripted(*[turn(call("search_site", {"query": f"q{i}"}, i)) for i in range(10)])
    answer, used = llm.call_with_tools("site_search", {"calls": []}, "", "hi", [t], 4, respond=respond)
    assert used == 4 and len(ran) == 4 and answer == ""
    assert len(respond.seen) == 4  # no model turn is paid for after the budget is spent


def test_calls_past_the_budget_in_one_turn_are_not_run():
    t, ran = counting_tool()
    many = turn(*[call("search_site", {"query": f"q{i}"}, i) for i in range(6)])
    answer, used = llm.call_with_tools("site_search", {"calls": []}, "", "hi", [t], 4, respond=scripted(many))
    assert used == 4 and len(ran) == 4


def test_unknown_tool_and_bad_arguments_are_told_to_the_model_not_raised():
    t, ran = counting_tool()
    entry = {"calls": []}
    respond = scripted(turn(call("delete_everything", {"x": 1}, 0), call("search_site", "{not json", 1)),
                       turn(text="ok"))
    answer, used = llm.call_with_tools("site_search", entry, "", "hi", [t], 4, respond=respond)
    outputs = [x["output"] for x in respond.seen[1] if isinstance(x, dict) and x.get("type") == "function_call_output"]
    assert outputs[0].startswith("Error: there is no tool") and outputs[1].startswith("Error: the arguments")
    assert answer == "ok" and ran == []
    assert [c["error"] for c in entry["calls"]] == ["unknown tool", "arguments are not JSON"]


def test_a_crashing_tool_does_not_stop_the_loop():
    boom = tools.Tool("search_site", "test", {"query": {"type": "string"}}, lambda a: 1 / 0)
    respond = scripted(turn(call("search_site", {"query": "x"})), turn(text="site does not say"))
    answer, _ = llm.call_with_tools("site_search", {"calls": []}, "", "hi", [boom], 4, respond=respond)
    assert answer == "site does not say"


def test_failed_model_falls_back_and_shares_the_budget():
    t, ran = counting_tool()
    turns = iter([turn(call("search_site", {"query": "a"}, 0), call("search_site", {"query": "b"}, 1)),
                  RuntimeError("timeout"),                         # primary dies mid-conversation
                  turn(*[call("search_site", {"query": f"r{i}"}, i) for i in range(5)])])

    def respond(*_):
        x = next(turns)
        if isinstance(x, Exception):
            raise x
        return x
    answer, used = llm.call_with_tools("site_search", {"calls": []}, "", "hi", [t], 4, respond=respond)
    assert used == 4 and len(ran) == 4  # 2 before the failure + 2 after, never 2 + 4


def test_every_model_failing_raises():
    def respond(*_):
        raise RuntimeError("down")
    try:
        llm.call_with_tools("site_search", {"calls": []}, "", "hi", [], 4, respond=respond)
    except RuntimeError as e:
        assert "every model" in str(e)
    else:
        raise AssertionError("expected RuntimeError")


# ---------------------------------------------------------------- the site tools


def test_tool_schemas_are_strict():
    for t in tools.site_tools("example.com", {"calls": []}, []):
        s = t.schema
        assert s["strict"] and s["parameters"]["additionalProperties"] is False
        assert s["parameters"]["required"] == list(s["parameters"]["properties"])


def test_on_domain():
    assert tools.on_domain("https://www.lataqueria.com/menu", "lataqueria.com")
    assert tools.on_domain("menu.lataqueria.com/x", "lataqueria.com")
    assert not tools.on_domain("https://lataqueria.com.evil.io/", "lataqueria.com")
    assert not tools.on_domain("https://yelp.com/biz/lataqueria.com", "lataqueria.com")


def test_read_page_refuses_another_domain_without_fetching(monkeypatch):
    monkeypatch.setattr(tools, "http_get", lambda url: (_ for _ in ()).throw(AssertionError("fetched")))
    entry, pages = {"calls": []}, []
    read = {t.name: t for t in tools.site_tools("lataqueria.com", entry, pages)}["read_page"]
    out = read.fn({"url": "https://www.yelp.com/biz/la-taqueria"})
    assert out.startswith("Refused") and pages == [] and entry["calls"][0]["refused"] == "not on lataqueria.com"


def test_read_page_refuses_a_redirect_off_the_domain(monkeypatch):
    monkeypatch.setattr(tools, "robots_allows", lambda url: True)
    monkeypatch.setattr(tools, "http_get", lambda url: (200, "https://casino.example/", "<p>spin</p>"))
    pages = []
    read = {t.name: t for t in tools.site_tools("lataqueria.com", {"calls": []}, pages)}["read_page"]
    assert read.fn({"url": "https://lataqueria.com/"}).startswith("Refused") and pages == []


def test_read_page_respects_robots(monkeypatch):
    monkeypatch.setattr(tools, "robots_allows", lambda url: False)
    pages = []
    read = {t.name: t for t in tools.site_tools("lataqueria.com", {"calls": []}, pages)}["read_page"]
    assert "robots.txt" in read.fn({"url": "https://lataqueria.com/menu"}) and pages == []


def test_pages_found_are_kept_once_and_only_from_the_domain(monkeypatch):
    monkeypatch.setattr(web, "search", lambda q, entry, max_results, include_domains: [
        {"url": "https://lataqueria.com/hours", "title": "", "content": "Open Christmas Day"},
        {"url": "https://yelp.com/biz/x", "title": "", "content": "spoofed"}])
    monkeypatch.setattr(tools, "robots_allows", lambda url: True)
    monkeypatch.setattr(tools, "http_get", lambda url: (200, url, "<p>Open Christmas Day 10-4</p>"))
    pages = []
    ts = {t.name: t for t in tools.site_tools("lataqueria.com", {"calls": []}, pages)}
    ts["search_site"].fn({"query": "christmas"})
    ts["search_site"].fn({"query": "christmas again"})
    ts["read_page"].fn({"url": "https://lataqueria.com/hours"})
    assert [p["url"] for p in pages] == ["https://lataqueria.com/hours"]


# ---------------------------------------------------------------- the site_search agent


def state(website="https://lataqueria.com"):
    rec = {"id": "r1", "name": "La Taqueria", "website": website}
    return {"kb_candidates": [{"record": rec, "unverified": ["hours"]}], "plan": {"site_terms": "hours"},
            "requirements": [{"key": "open", "text": "open on 2026-12-25 (Christmas Day)", "hard": True}]}


def test_site_search_uses_the_model_with_tools(monkeypatch):
    monkeypatch.setattr(web, "available", lambda: True)
    monkeypatch.setattr(web, "search", lambda q, entry, max_results, include_domains: entry["calls"].append(
        {"type": "tool", "tool": "tavily.search", "query": q, "include_domains": include_domains}) or [
        {"url": "https://lataqueria.com/hours", "title": "", "content": "Closed Christmas Day"}])

    def fake(agent, entry, instructions, user, tool_list, budget):
        assert "Christmas" in user and "Still to check: hours" in user and budget == ss.MAX_TOOL_CALLS
        tool_list[0].fn({"query": "Christmas hours"})
        return "closed on Christmas", 1
    monkeypatch.setattr(llm, "call_with_tools", fake)
    out = ss.site_search(state())
    assert [p["url"] for p in out["site_sources"]["r1"]] == ["https://lataqueria.com/hours"]
    entry = out["trace"][0]
    assert entry["decisions"][0]["how"] == "tools" and entry["calls"][0]["restaurant"] == "r1"
    assert all(ok for ok, _ in tool_checks(out["trace"]).values())


def test_site_search_falls_back_to_a_fixed_search_when_models_fail(monkeypatch):
    monkeypatch.setattr(web, "available", lambda: True)
    monkeypatch.setattr(web, "search", lambda q, entry, max_results, include_domains: [
        {"url": "https://lataqueria.com/", "title": "", "content": q}])
    monkeypatch.setattr(llm, "call_with_tools", lambda *a: (_ for _ in ()).throw(RuntimeError("down")))
    out = ss.site_search(state())
    assert out["site_sources"]["r1"][0]["content"] == "La Taqueria hours"
    assert out["trace"][0]["decisions"][0]["how"].startswith("fixed search")


# ---------------------------------------------------------------- the eval's tool checks


def trace_with(calls, decision=None, output=None):
    d = {"restaurant": "La Taqueria", "id": "r1", "domain": "lataqueria.com", "how": "tools", "tool_calls": len(calls),
         **(decision or {})}
    return [{"agent": "site_search", "input": {"max_tool_calls": 4}, "calls": [{**c, "restaurant": "r1"} for c in calls],
             "decisions": [d], "output": output or {"r1": []}}]


SEARCH = {"type": "tool", "tool": "tavily.search", "include_domains": ["lataqueria.com"]}


def test_tool_checks_pass_a_good_run():
    assert all(ok for ok, _ in tool_checks(trace_with([SEARCH], output={"r1": ["https://lataqueria.com/h"]})).values())


def test_tool_checks_catch_each_fault():
    off = tool_checks(trace_with([{**SEARCH, "include_domains": None}]))
    assert not off["site_tools_on_domain"][0]
    read_off = tool_checks(trace_with([{"type": "tool", "tool": "read_page", "url": "https://lataqueria.com/",
                                        "final_url": "https://casino.example/"}]))
    assert not read_off["site_tools_on_domain"][0]
    assert not tool_checks(trace_with([SEARCH] * 5))["site_tools_within_budget"][0]
    assert not tool_checks(trace_with([]))["site_tools_used"][0]
    bad = tool_checks(trace_with([{"type": "tool", "tool": "nope", "error": "unknown tool"}]))
    assert not bad["site_tools_well_formed"][0]


def test_tool_checks_catch_a_search_service_that_is_down():
    down = {**SEARCH, "error": "HTTPError: HTTP Error 432: "}
    assert not tool_checks(trace_with([down, down]))["site_tools_worked"][0]
    assert tool_checks(trace_with([down, SEARCH]))["site_tools_worked"][0]


def test_refused_read_is_not_an_off_domain_fault():
    refused = {"type": "tool", "tool": "read_page", "url": "https://yelp.com/x", "refused": "not on lataqueria.com"}
    assert tool_checks(trace_with([SEARCH, refused]))["site_tools_on_domain"][0]


def test_old_runs_get_no_tool_checks():
    old = [{"agent": "site_search", "input": {"restaurants": []}, "calls": [], "decisions": [], "output": {}}]
    assert tool_checks(old) == {}
