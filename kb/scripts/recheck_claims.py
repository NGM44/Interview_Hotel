"""Step 3c of the knowledge base: re-check the group and diet claims already stored, and nothing else.

When the evidence rules (evidence_rules.py) or the extraction prompt for these claims change, a full
re-extraction (refresh_kb.py --use-cache) re-reads everything, and the model copies menus, prices and
hours a little differently each time: re-extracting Pancho Villa for its group claim cut its stored
menu from 66 dishes to 15. This step re-asks only good_for_groups and the four diets, over the same
cached pages the record was built from, and replaces only those five fields. Every answer is checked as
in enrich.validate: the quote must be on the page and must pass the evidence rules, or it is unknown.

Which records: those with a stored group or diet claim that breaks the rules (the default), or every
record with an extraction (--all).

Usage: uv run kb/scripts/recheck_claims.py mission [--all] [--dry-run]
Then run build_kb.py. Needs OPEN_API_KEY in .env; no web access (cached pages only).
"""

import argparse
import copy
import json
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from openai import OpenAI
from pydantic import BaseModel, Field

import enrich
import web_enrich

DATA_DIR = enrich.DATA_DIR
FIELDS = ("good_for_groups", "vegetarian", "vegan", "gluten_free", "halal")
_desc = lambda f: enrich.Extraction.model_fields[f].description  # noqa: E731  (same wording as the full extraction)


class Claims(BaseModel):
    good_for_groups: enrich.YesNo = Field(description=_desc("good_for_groups"))
    vegetarian: enrich.Diet
    vegan: enrich.Diet
    gluten_free: enrich.Diet
    halal: enrich.Diet


def pages_of(r: dict) -> tuple[list[dict], list]:
    """The cached pages this record was extracted from: its own site's pages, or the web results it used."""
    urls = set(r.get("source_urls") or [])
    pages, json_ld = [], []
    site = DATA_DIR / "pages" / f"{r['seed']['id']}.json"
    if site.exists():
        s = json.loads(site.read_text())
        pages += [p for p in s.get("pages", []) if p["url"] in urls]
        json_ld = s.get("json_ld") or []
    web = DATA_DIR / "pages" / f"web-{r['seed']['id']}.json"
    if web.exists():
        seen = {p["url"] for p in pages}
        pages += [{"url": p["url"], "text": p["text"]} for p in json.loads(web.read_text())["results"]
                  if p["url"] in urls and p["url"] not in seen]
    return pages, json_ld


def needs_recheck(r: dict) -> bool:
    return bool(r.get("extraction")) and bool(enrich.rule_downgrades(copy.deepcopy(r["extraction"])))


def recheck(client: OpenAI, model: str, r: dict) -> tuple[dict, list[str]] | None:
    pages, json_ld = pages_of(r)
    if not pages:
        return None
    instructions = web_enrich.WEB_INSTRUCTIONS if r.get("coverage") == "web" else enrich.INSTRUCTIONS
    parts = [f"Restaurant: {r['seed']['name']} ({r['seed'].get('address') or 'address unknown'})",
             "Answer only these questions: can it seat groups, and its vegetarian, vegan, gluten-free and halal options."]
    if json_ld:
        parts.append("Structured data embedded in the site (schema.org JSON-LD):\n" + json.dumps(json_ld)[:4000])
    parts += [f"--- Page: {p['url']} ---\n{p['text']}" for p in pages]
    got = client.responses.parse(model=model, instructions=instructions, input="\n\n".join(parts),
                                 text_format=Claims).output_parsed.model_dump()
    source = enrich.normalize(" ".join(p["text"] for p in pages) + " " + json.dumps(json_ld))
    notes = []
    for f in FIELDS:
        key = "value" if f == "good_for_groups" else "level"
        if got[f][key] != "unknown" and not enrich.quote_found(got[f]["evidence"], source):
            notes.append(f"{f}={got[f][key]} (evidence {'not found on page' if got[f]['evidence'] else 'missing'})")
            got[f] = {key: "unknown", "evidence": None}
    notes += enrich.rule_downgrades(got)
    return got, notes


def run(slug: str, every: bool = False, dry_run: bool = False) -> None:
    files = {"enriched": DATA_DIR / "enriched" / f"{slug}.json", "web": DATA_DIR / "web" / f"{slug}.json"}
    stores = {k: json.loads(f.read_text()) for k, f in files.items() if f.exists()}
    records = (stores.get("enriched", {}).get("restaurants", [])
               + list(stores.get("web", {}).get("restaurants", {}).values()))
    todo = [r for r in records if r.get("extraction") and (every or needs_recheck(r))]
    print(f"{len(todo)} of {sum(bool(r.get('extraction')) for r in records)} records to re-check"
          + (" (dry run)" if dry_run else ""))
    if dry_run:
        for r in todo:
            print(f"  {r['seed']['name']}: {'; '.join(enrich.rule_downgrades(copy.deepcopy(r['extraction'])))[:150]}")
        return
    if not os.environ.get("OPEN_API_KEY"):
        raise SystemExit("OPEN_API_KEY missing from .env")
    model = os.environ.get("EXTRACT_MODEL", enrich.DEFAULT_MODEL)
    client = OpenAI(api_key=os.environ["OPEN_API_KEY"])

    def one(r):
        try:
            return r, recheck(client, model, r), None
        except Exception as e:
            return r, None, f"{type(e).__name__}: {str(e)[:120]}"

    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with ThreadPoolExecutor(max_workers=6) as pool:
        for r, out, err in pool.map(one, todo):
            x = r["extraction"]
            if out is None:  # no cached pages or the model failed: still apply the rules to what is stored
                notes = enrich.rule_downgrades(x)
                print(f"  {r['seed']['name'][:28]:<28} rules only ({err or 'no cached pages'}) {'; '.join(notes)[:110]}")
            else:
                got, notes = out
                before = {f: x[f].get("value", x[f].get("level")) for f in FIELDS}
                x.update(got)
                after = {f: x[f].get("value", x[f].get("level")) for f in FIELDS}
                changed = ", ".join(f"{f} {before[f]}->{after[f]}" for f in FIELDS if before[f] != after[f]) or "no change"
                print(f"  {r['seed']['name'][:28]:<28} {changed}")
            r["downgrades"] = (r.get("downgrades") or []) + [f"recheck: {n}" for n in notes]
            r["claims_rechecked"] = {"at": stamp, "model": None if out is None else model}
    for k, f in files.items():
        if k in stores:
            f.write_text(json.dumps(stores[k], indent=2, ensure_ascii=False))
    print("Saved; run build_kb.py to rebuild the knowledge base.")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("neighborhood", help="slug, e.g. mission")
    p.add_argument("--all", action="store_true", help="re-check every record, not only those breaking the rules")
    p.add_argument("--dry-run", action="store_true", help="list the records that would be re-checked")
    a = p.parse_args()
    run(a.neighborhood, a.all, a.dry_run)
