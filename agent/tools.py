"""Tools a model can call, and the code that runs them (the loop is llm.call_with_tools).

The model only picks a tool and its arguments. Code fixes everything that matters for trust:
- Which website a tool may reach: the restaurant's own domain, set by code from our record, never by
  the model. A page on any other domain is refused, and so is a redirect that leaves the domain.
- robots.txt is respected, as when the knowledge base was built (kb/scripts/enrich.py).
- Every page a tool returns is collected; the analyzer later checks quotes against exactly these pages,
  so a model cannot cite something no tool fetched.
A tool never raises to the model: a refusal or failure comes back as text, so it can try something else.
"""

import json
import time
from dataclasses import dataclass
from typing import Callable

from enrich import http_get, page_text, robots_allows  # kb/scripts/enrich.py
from select_seeds import host  # kb/scripts/select_seeds.py

from agent import web

READ_CHARS = 4000      # a page read is cut to this, for the model and for the analyzer
SEARCH_RESULTS = 3


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict           # JSON-schema properties; every one is required
    fn: Callable[[dict], str]  # runs the tool; returns what the model reads

    @property
    def schema(self) -> dict:
        return {"type": "function", "name": self.name, "description": self.description, "strict": True,
                "parameters": {"type": "object", "properties": self.parameters,
                               "required": list(self.parameters), "additionalProperties": False}}


def on_domain(url: str, domain: str) -> bool:
    """The restaurant's own site: its domain or a subdomain of it (menu.example.com)."""
    h = host(url if url.startswith("http") else "https://" + url)
    return h == domain or h.endswith("." + domain)


def site_tools(domain: str, entry: dict, pages: list[dict]) -> list[Tool]:
    """search_site and read_page, both locked to one restaurant's domain. Pages found go into `pages`."""

    def keep(found: list[dict]):
        seen = {p["url"] for p in pages}
        pages.extend(p for p in found if p["url"] not in seen)

    def search_site(args: dict) -> str:
        results = web.search(args["query"], entry, max_results=SEARCH_RESULTS, include_domains=[domain])
        results = [r for r in results if on_domain(r["url"], domain)]  # the search API is trusted, but checked
        keep(results)
        if not results:
            return f"No results on {domain} for {args['query']!r}."
        return json.dumps(results, ensure_ascii=False)

    def read_page(args: dict) -> str:
        url = args["url"] if args["url"].startswith("http") else "https://" + args["url"]
        rec = {"type": "tool", "tool": "read_page", "url": url}
        entry["calls"].append(rec)
        if not on_domain(url, domain):
            rec["refused"] = f"not on {domain}"
            return f"Refused: {url} is not on {domain}. Only the restaurant's own site can be read."
        if not robots_allows(url):
            rec["refused"] = "robots.txt"
            return f"Refused: {domain}'s robots.txt does not allow reading {url}."
        t0 = time.perf_counter()
        status, final_url, html = http_get(url)
        rec.update(ms=round((time.perf_counter() - t0) * 1000), status=status, final_url=final_url)
        if not on_domain(final_url, domain):
            rec["refused"] = f"redirected off {domain}"
            return f"Refused: {url} redirects to {final_url}, which is not on {domain}."
        if not html:
            rec["error"] = f"no page (status {status})"
            return f"Could not read {url} (status {status})."
        text = page_text(html)[0][:READ_CHARS]
        rec["chars"] = len(text)
        keep([{"url": final_url, "title": "", "content": text}])
        return text

    return [
        Tool("search_site", f"Search the restaurant's own website ({domain}) and get the best matching "
                            "pages with a snippet of each.",
             {"query": {"type": "string", "description": "What to look for, in a few words, e.g. "
                                                         "'Christmas hours' or 'halal' or 'private dining large party'."}},
             search_site),
        Tool("read_page", f"Read the text of one page on {domain}, e.g. a menu or hours page from the search "
                          "results, when its snippet is cut off before the answer.",
             {"url": {"type": "string", "description": f"A full URL on {domain}."}},
             read_page),
    ]
