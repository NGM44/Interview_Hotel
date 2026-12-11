"""Refresh with review: find what changed, and change the knowledge base only when a person approves.

refresh() never touches the live knowledge base. It writes proposals to kb/data/review/pending.json:
  add     a restaurant not in the knowledge base yet: new on OpenStreetMap since the last fetch first,
          then ones waiting their turn (not_picked_yet). Its website is checked and read the same way
          as in enrich.py, so the reviewer sees the record exactly as it would be stored.
  update  a stored restaurant whose OpenStreetMap details changed (name, address, phone, website,
          hours, cuisine). The reviewer sees old -> new for each field.
  remove  a stored restaurant that left OpenStreetMap, or whose website domain is gone or now sends
          visitors to another site (both are signs it closed or the domain was taken over).

apply() takes the reviewer's decisions:
  approve  writes the change into kb/data/seeds/ and kb/data/enriched/, then rebuilds the knowledge
           base with build_kb.py (restaurants.jsonl and kb.sqlite).
  reject   is remembered in kb/data/review/rejected.json, so the same proposal is not raised again.
Every decision is logged to kb/data/review/history.jsonl.

Usage:
  uv run kb/scripts/review_kb.py refresh [--neighborhood Mission] [--add 5]
  uv run kb/scripts/review_kb.py pending
"""

import argparse
import hashlib
import json
import os
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from typing import Callable

from openai import OpenAI

import build_kb
import enrich
import fetch_osm
import select_seeds

DATA_DIR = fetch_osm.DATA_DIR
REVIEW_DIR = DATA_DIR / "review"
PENDING = REVIEW_DIR / "pending.json"
REJECTED = REVIEW_DIR / "rejected.json"
HISTORY = REVIEW_DIR / "history.jsonl"
WATCHED = ("name", "address", "phone", "website", "opening_hours_osm", "cuisines")
GONE = {"domain_gone": "its website's domain no longer exists",
        "redirected_offsite": "its website now sends visitors to a different site"}

Progress = Callable[[str], None]


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def load(path, default):
    return json.loads(path.read_text()) if path.exists() else default


def save(path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False))


def fingerprint(kind: str, rid: str, payload=None) -> str:
    """Identifies a proposal, so a rejected one is not raised again (an update only if the same change)."""
    extra = json.dumps(payload, sort_keys=True) if payload is not None else ""
    return f"{kind}:{rid}:{hashlib.sha1(extra.encode()).hexdigest()[:10]}"


# ------------------------------------------------------------------------------- refresh


def refresh(neighborhood: str = "Mission", add: int = 5, progress: Progress = print) -> dict:
    slug = fetch_osm.slugify(neighborhood)
    seeds_file = DATA_DIR / "seeds" / f"{slug}.json"
    stored = {s["id"]: s for s in load(seeds_file, {"restaurants": []})["restaurants"]}
    previous_ids = {f"osm-{e['type']}-{e['id']}" for e in load(DATA_DIR / "raw" / f"osm_{slug}.json", {"elements": []})["elements"]}
    rejected = set(load(REJECTED, []))

    progress(f"Fetching the latest restaurants in {neighborhood} from OpenStreetMap")
    raw = fetch_osm.fetch(neighborhood)
    save(REVIEW_DIR / f"osm_{slug}.json", raw)  # staged; the live raw file is replaced on approval
    fresh = {s["id"]: s for s in (select_seeds.to_seed(e, raw["neighborhood"]) for e in raw["elements"])}
    new_ids = [i for i in fresh if i not in previous_ids]
    progress(f"{len(fresh)} restaurants on the map, {len(new_ids)} new since the last fetch")

    proposals = []

    # Updates and removals of what is stored.
    progress(f"Re-checking the websites of the {len(stored)} stored restaurants")
    with ThreadPoolExecutor(max_workers=8) as pool:
        checks = dict(zip(stored, pool.map(lambda s: select_seeds.check_website(s["website"]) if s["website"] else None,
                                           stored.values())))
    for rid, old in stored.items():
        if rid not in fresh:
            reason = "it is no longer on OpenStreetMap (often a sign it closed)"
        elif checks[rid] and checks[rid]["status"] in GONE:
            reason = GONE[checks[rid]["status"]]
        else:
            reason = None
        if reason:
            fp = fingerprint("remove", rid, reason)
            if fp not in rejected:
                proposals.append({"id": fp, "kind": "remove", "rid": rid, "name": old["name"], "reason": reason,
                                  "cuisines": old["cuisines"], "address": old["address"]})
            continue
        new = fresh[rid]
        changes = {f: {"old": old.get(f), "new": new.get(f)} for f in WATCHED if (old.get(f) or None) != (new.get(f) or None)}
        if changes:
            fp = fingerprint("update", rid, changes)
            if fp not in rejected:
                proposals.append({"id": fp, "kind": "update", "rid": rid, "name": new["name"] or old["name"],
                                  "changes": changes, "cuisines": new["cuisines"], "address": new["address"]})

    # Additions: new on the map first, then the ones waiting their turn; cuisines we have least of first.
    have = Counter(c for s in stored.values() for c in s["cuisines"][:1])
    pool_ids = [i for i in fresh if i not in stored]
    candidates = [fresh[i] for i in pool_ids
                  if fresh[i]["name"] and fresh[i]["website"] and fresh[i]["cuisines"]
                  and fingerprint("add", i) not in rejected]
    candidates.sort(key=lambda s: (s["id"] in new_ids, -have[s["cuisines"][0]], select_seeds.score(s)), reverse=True)
    progress(f"{len(candidates)} restaurants could be added; checking the most promising")

    picked, checked = [], 0
    for s in candidates:
        if len(picked) >= add or checked >= add * 4:
            break
        checked += 1
        s["website_check"] = select_seeds.check_website(s["website"])
        if s["website_check"]["status"] in select_seeds.ELIGIBLE:
            picked.append(s)

    if picked:
        if not os.environ.get("OPEN_API_KEY"):
            raise RuntimeError("OPEN_API_KEY missing from .env")
        model = os.environ.get("EXTRACT_MODEL", enrich.DEFAULT_MODEL)
        client = OpenAI(api_key=os.environ["OPEN_API_KEY"])
        (DATA_DIR / "pages").mkdir(exist_ok=True)
        progress(f"Reading the websites of {len(picked)} restaurants: {', '.join(s['name'] for s in picked)}")
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda s: enrich.enrich_one(client, model, s, False), picked))
        for s, e in zip(picked, results):
            record = build_kb.build_record(s, e, raw["fetched_at"])
            proposals.append({"id": fingerprint("add", s["id"]), "kind": "add", "rid": s["id"], "name": s["name"],
                              "cuisines": s["cuisines"], "address": s["address"], "new_on_map": s["id"] in new_ids,
                              "problem": build_kb.exclusion_reason(e), "record": record, "seed": s, "enriched": e})

    pending = {"neighborhood": raw["neighborhood"], "slug": slug, "created_at": now(),
               "osm_fetched_at": raw["fetched_at"], "proposals": proposals}
    save(PENDING, pending)
    kinds = Counter(p["kind"] for p in proposals)
    progress(f"Ready for review: {kinds['add']} to add, {kinds['update']} to update, {kinds['remove']} to remove")
    return pending


# ------------------------------------------------------------------------------- apply


def apply(decisions: dict[str, str]) -> dict:
    """decisions: proposal id -> 'approve' | 'reject'. Returns what was done."""
    pending = load(PENDING, None)
    if not pending:
        return {"approved": 0, "rejected": 0}
    slug = pending["slug"]
    seeds_file, enriched_file = DATA_DIR / "seeds" / f"{slug}.json", DATA_DIR / "enriched" / f"{slug}.json"
    rest_file = DATA_DIR / "seeds" / f"{slug}_not_selected.json"
    seeds, enriched, rest = load(seeds_file, None), load(enriched_file, None), load(rest_file, {"restaurants": []})
    rejected = load(REJECTED, [])
    approved = rejected_n = 0
    log = []

    for p in pending["proposals"]:
        d = decisions.get(p["id"])
        if d not in ("approve", "reject"):
            continue
        log.append({"at": now(), "decision": d, "kind": p["kind"], "name": p["name"], "rid": p["rid"]})
        if d == "reject":
            rejected.append(p["id"])
            rejected_n += 1
            continue
        approved += 1
        if p["kind"] == "add":
            seeds["restaurants"].append(p["seed"])
            enriched["restaurants"].append(p["enriched"])
            rest["restaurants"] = [r for r in rest["restaurants"] if r["id"] != p["rid"]]
        elif p["kind"] == "update":
            for s in [*seeds["restaurants"], *(e["seed"] for e in enriched["restaurants"])]:
                if s["id"] == p["rid"]:
                    s.update({f: c["new"] for f, c in p["changes"].items()})
                    if "website" in p["changes"] and s.get("website_check"):  # build_kb reads the checked URL
                        s["website_check"] = {**s["website_check"], "final_url": p["changes"]["website"]["new"]}
        elif p["kind"] == "remove":
            gone = next((s for s in seeds["restaurants"] if s["id"] == p["rid"]), None)
            seeds["restaurants"] = [s for s in seeds["restaurants"] if s["id"] != p["rid"]]
            enriched["restaurants"] = [e for e in enriched["restaurants"] if e["seed"]["id"] != p["rid"]]
            if gone:
                rest["restaurants"].append({**gone, "reason": f"removed_on_review: {p['reason']}"})

    if approved:
        seeds["osm_fetched_at"] = pending["osm_fetched_at"]
        save(seeds_file, seeds)
        save(enriched_file, enriched)
        save(rest_file, rest)
        staged = REVIEW_DIR / f"osm_{slug}.json"
        if staged.exists():  # the reviewed fetch becomes the baseline for "new since the last fetch"
            (DATA_DIR / "raw" / f"osm_{slug}.json").write_text(staged.read_text())
        build_kb.main()
    save(REJECTED, rejected)
    with HISTORY.open("a") as f:
        f.writelines(json.dumps(x, ensure_ascii=False) + "\n" for x in log)
    pending["proposals"] = [p for p in pending["proposals"] if decisions.get(p["id"]) not in ("approve", "reject")]
    save(PENDING, pending)
    return {"approved": approved, "rejected": rejected_n}


def history(limit: int = 20) -> list[dict]:
    if not HISTORY.exists():
        return []
    return [json.loads(line) for line in HISTORY.read_text().splitlines()[-limit:]][::-1]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["refresh", "pending"])
    parser.add_argument("--neighborhood", default="Mission")
    parser.add_argument("--add", type=int, default=5, help="at most this many new restaurants to propose")
    args = parser.parse_args()
    if args.command == "refresh":
        refresh(args.neighborhood, args.add)
    else:
        for p in load(PENDING, {"proposals": []})["proposals"]:
            print(f"{p['kind']:<7} {p['name']:<32} {p.get('reason') or ', '.join(p.get('changes', {})) or p.get('problem') or ''}")
