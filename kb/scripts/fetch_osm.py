"""Step 1 of the knowledge base: pull restaurants for one SF neighborhood from OpenStreetMap.

Sources
- Neighborhood boundaries: DataSF "Analysis Neighborhoods" (official city boundaries).
- Restaurants: OpenStreetMap via the Overpass API. Data (c) OpenStreetMap contributors, ODbL.

Output: kb/data/raw/osm_<neighborhood>.json, the raw OSM elements plus when and where they came from.

Usage: uv run kb/scripts/fetch_osm.py "Mission"
"""

import json
import ssl
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import certifi

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
NEIGHBORHOODS_FILE = DATA_DIR / "sf_neighborhoods.geojson"
NEIGHBORHOODS_URL = "https://data.sf.gov/resource/j2bu-swwd.geojson"

# Public Overpass servers are often busy, so try more than one.
OVERPASS_SERVERS = [
    "https://overpass-api.de/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
]
USER_AGENT = "sf-restaurant-planner-kb/0.1"
SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())


def load_neighborhood(name: str) -> dict:
    if not NEIGHBORHOODS_FILE.exists():
        with urllib.request.urlopen(NEIGHBORHOODS_URL, context=SSL_CONTEXT) as resp:
            NEIGHBORHOODS_FILE.write_bytes(resp.read())
    features = json.loads(NEIGHBORHOODS_FILE.read_text())["features"]
    for f in features:
        if f["properties"]["nhood"].lower() == name.lower():
            return f
    names = sorted(f["properties"]["nhood"] for f in features)
    sys.exit(f"Unknown neighborhood {name!r}. Choose one of: {', '.join(names)}")


def outer_rings(geometry: dict) -> list:
    """Outer rings of a (Multi)Polygon, as lists of [lon, lat]. Holes are ignored."""
    polygons = geometry["coordinates"] if geometry["type"] == "MultiPolygon" else [geometry["coordinates"]]
    return [polygon[0] for polygon in polygons]


def overpass_query(rings: list) -> str:
    """Ask for the bounding box only: exact polygon queries overload the public servers.
    The exact boundary is applied locally in `inside`."""
    lons = [lon for ring in rings for lon, _ in ring]
    lats = [lat for ring in rings for _, lat in ring]
    bbox = f"{min(lats)},{min(lons)},{max(lats)},{max(lons)}"
    # `out center` gives buildings (ways) a single point, like nodes.
    return f'[out:json][timeout:120];nwr["amenity"="restaurant"]({bbox});out center tags;'


def point_in_ring(lon: float, lat: float, ring: list) -> bool:
    """Standard ray-casting test."""
    inside = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def inside(element: dict, rings: list) -> bool:
    point = element.get("center") or element  # ways carry "center", nodes carry lat/lon
    return any(point_in_ring(point["lon"], point["lat"], ring) for ring in rings)


def run_overpass(query: str) -> dict:
    body = urllib.parse.urlencode({"data": query}).encode()
    wait = 5
    for attempt in range(3):
        for server in OVERPASS_SERVERS:
            try:
                req = urllib.request.Request(server, data=body, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(req, timeout=150, context=SSL_CONTEXT) as resp:
                    return {"server": server, "result": json.load(resp)}
            except Exception as e:  # busy server, timeout, bad JSON: try the next one
                print(f"  {server} failed: {e}")
        print(f"  all servers failed, retrying in {wait}s")
        time.sleep(wait)
        wait *= 2
    sys.exit("Overpass unavailable, try again later.")


def summarize(elements: list) -> None:
    def count(pred):
        return sum(1 for e in elements if pred(e.get("tags", {})))

    has = lambda *keys: (lambda t: any(k in t for k in keys))
    n = len(elements)
    print(f"\n{n} restaurants")
    for label, pred in [
        ("named", has("name")),
        ("website", has("website", "contact:website")),
        ("phone", has("phone", "contact:phone")),
        ("website AND phone", lambda t: has("website", "contact:website")(t) and has("phone", "contact:phone")(t)),
        ("cuisine", has("cuisine")),
        ("opening_hours", has("opening_hours")),
        ("any diet:* tag", lambda t: any(k.startswith("diet:") for k in t)),
    ]:
        c = count(pred)
        print(f"  {label:<18} {c:>4}  ({c / n:.0%})" if n else f"  {label}: 0")


def slugify(name: str) -> str:
    return name.lower().replace("/", "-").replace(" ", "-")


def fetch(name: str) -> dict:
    """Fetch one neighborhood's restaurants from OpenStreetMap, without saving anything."""
    feature = load_neighborhood(name)
    print(f"Fetching OSM restaurants in {feature['properties']['nhood']}...")
    rings = outer_rings(feature["geometry"])
    fetched = run_overpass(overpass_query(rings))
    in_box = fetched["result"]["elements"]
    elements = [e for e in in_box if inside(e, rings)]
    print(f"  {len(in_box)} in bounding box, {len(elements)} inside the boundary")
    return {
        "neighborhood": feature["properties"]["nhood"],
        "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source": "OpenStreetMap via Overpass API",
        "server": fetched["server"],
        "license": "ODbL, (c) OpenStreetMap contributors",
        "elements": elements,
    }


def run(name: str) -> Path:
    """Fetch one neighborhood and save the raw file. Returns the file path."""
    raw = fetch(name)
    elements = raw["elements"]
    out = DATA_DIR / "raw" / f"osm_{slugify(name)}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(raw, indent=2))
    print(f"Saved {out.relative_to(DATA_DIR.parent.parent)}")
    summarize(elements)
    return out


if __name__ == "__main__":
    run(sys.argv[1] if len(sys.argv) > 1 else "Mission")
