"""Run the planner pipeline from the command line and show the ranked restaurants.

  uv run -m agent.run --party 8 --diet halal --diet gluten_free --date 2026-12-25 --time 19:00 \
      --budget '$$' --near 37.7650,-122.4194 --near-label "16th St Mission BART"

Every run saves its full trace to traces/<run id>.json.
"""

import argparse
import json
from datetime import datetime

from agent import ROOT, oe
from agent.graph import PIPELINE, run
from agent.requirements import PlanRequest

MARK = {"match": "✓", "mismatch": "✗", "unknown": "?"}


def show(result: dict, trace_file) -> None:
    reqs = result["requirements"]
    print("\nRequirements (hard ones must not conflict):")
    for r in reqs:
        print(f"  {r['key']:<16} {r['text']}{'  [hard]' if r['hard'] else ''}")
    print("\nPipeline:")
    print("  " + " -> ".join(f"{t['agent']} {t['ms'] / 1000:.1f}s" for t in result["trace"]))

    print(f"\nRanked restaurants ({len(result['ranked'])}):")
    for x in result["ranked"]:
        dist = f"{x['distance_km']:.1f} km" if x["distance_km"] is not None else "distance ?"
        print(f"\n {x['rank']:>2}. {x['name']}  overall {x['overall']}  (fit {x['fit']}, trust {x['trust']})  "
              f"{dist}  [{x['origin']}]")
        print(f"     {x['website'] or 'no website'} | {x['phone'] or 'no phone'} | {x['address'] or 'no address'}")
        for key, j in x["judgments"].items():
            basis = f" ({j['basis']})" if j.get("basis") == "inferred" else ""
            print(f"     {MARK[j['status']]} {key:<16} {j['score']:>3}  {j['evidence'][:95]}{basis}")
        if x["to_confirm"]:
            print(f"     -> confirm with the restaurant: {', '.join(x['to_confirm'])}")

    if result["excluded"]:
        print("\nExcluded:")
        for e in result["excluded"]:
            print(f"  {e['name']} ({e['stage']}): {'; '.join(e['reasons'])[:160]}")
    if result["request"].get("allergies"):
        print("\nAllergies: always confirm with the restaurant before booking; no listing can guarantee it.")
    if result["notes"]:
        print("\nWhat this run could not do:")
        for n in result["notes"]:
            print(f"  - {n}")
    if result.get("report"):
        r = result["report"]
        print(f"\nReport ({r['words']} words): {r['headline']}")
        for p in r["paragraphs"]:
            print(f"  {p}")
    print(f"\nTrace: {trace_file.relative_to(ROOT)}")


def save_trace(result: dict):
    """Every run, from the CLI or the API, is saved to traces/<run id>.json, tagged OE and graded
    (agent/oe.py), and one [OE] line is logged."""
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S-%f")[:-3]
    trace_file = ROOT / "traces" / f"{run_id}.json"
    trace_file.parent.mkdir(exist_ok=True)
    grade = oe.grade(result)
    trace_file.write_text(json.dumps({"run_id": run_id, "tag": oe.TAG, **{k: result.get(k) for k in (
        "request", "requirements", "plan", "ranked", "report", "excluded", "notes", "trace")}, "oe": grade},
        indent=2, ensure_ascii=False))
    oe.log(run_id, result["request"], grade)
    return trace_file


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--neighborhood", default="Mission")
    p.add_argument("--party", type=int, required=True)
    p.add_argument("--cuisine", action="append", default=[])
    p.add_argument("--diet", action="append", default=[])
    p.add_argument("--allergy", action="append", default=[])
    p.add_argument("--budget")
    p.add_argument("--style")
    p.add_argument("--date")
    p.add_argument("--time")
    p.add_argument("--near", help="lat,lon of the starting point")
    p.add_argument("--near-label")
    a = p.parse_args()
    lat, lon = (float(v) for v in a.near.split(",")) if a.near else (None, None)
    request = PlanRequest(neighborhood=a.neighborhood, party_size=a.party, cuisines=a.cuisine, diets=a.diet,
                          allergies=a.allergy, budget=a.budget, style=a.style, date=a.date, time=a.time,
                          near_lat=lat, near_lon=lon, near_label=a.near_label).model_dump()

    print(f"Running {len(PIPELINE)} agents: " + " -> ".join(n for n, _ in PIPELINE))
    result = run(request)
    show(result, save_trace(result))


if __name__ == "__main__":
    main()
