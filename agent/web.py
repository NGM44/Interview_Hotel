"""Live web search through the Tavily API. Needs TAVILY_KEY in .env.

When Tavily refuses the key (401, 403) or the plan's credits are used up (432, 433), every later call
would fail the same way: eval run 20261211-140729 made 25 calls that all failed with HTTP 432. So the
first such refusal pauses web search for PAUSE_S; available() turns false and the agents skip the web
and say so, as they do without a key."""

import json
import os
import ssl
import time
import urllib.error
import urllib.request

import certifi

from agent import llm  # noqa: F401  (loads .env)

SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())
MAX_CONTENT_CHARS = 1500
REFUSED = {401, 403, 432, 433}
PAUSE_S = 600
_paused_until = 0.0
_paused_why = ""


class MissingKey(RuntimeError):
    pass


def available() -> bool:
    return bool(os.environ.get("TAVILY_KEY")) and time.time() >= _paused_until


def unavailable_reason() -> str:
    if not os.environ.get("TAVILY_KEY"):
        return "no web search key"
    return f"web search refused the key ({_paused_why})" if time.time() < _paused_until else ""


def search(query: str, entry: dict, max_results: int = 5, include_domains: list[str] | None = None) -> list[dict]:
    if not available():
        raise MissingKey(unavailable_reason())
    body = {"query": query, "max_results": max_results, "search_depth": "basic"}
    if include_domains:
        body["include_domains"] = include_domains
    req = urllib.request.Request(
        "https://api.tavily.com/search", data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {os.environ['TAVILY_KEY']}"})
    t0 = time.perf_counter()
    call_rec = {"type": "tool", "tool": "tavily.search", "query": query, "include_domains": include_domains}
    try:
        with urllib.request.urlopen(req, timeout=30, context=SSL_CONTEXT) as resp:
            data = json.load(resp)
    except Exception as e:
        global _paused_until, _paused_why
        if isinstance(e, urllib.error.HTTPError) and e.code in REFUSED:
            _paused_until, _paused_why = time.time() + PAUSE_S, f"HTTP {e.code}"
        call_rec.update(ms=round((time.perf_counter() - t0) * 1000), error=f"{type(e).__name__}: {str(e)[:200]}")
        entry["calls"].append(call_rec)
        raise
    results = [{"url": r["url"], "title": r.get("title") or "", "content": (r.get("content") or "")[:MAX_CONTENT_CHARS]}
               for r in data.get("results", [])]
    call_rec.update(ms=round((time.perf_counter() - t0) * 1000), results=[r["url"] for r in results])
    entry["calls"].append(call_rec)
    return results
