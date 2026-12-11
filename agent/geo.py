"""Where is a web-found restaurant? Its address is located with the US Census Bureau geocoder (free,
no key; only the restaurant's street address is sent), then matched to a DataSF neighborhood.

Knowledge-base restaurants already have OpenStreetMap coordinates; this is for the web lane, whose
finds otherwise have no location. (Run 20261211-013644: "The Bite", 996 Mission St, ranked as a
Mission pick, but that address is in South of Market.)
"""

import json
import time
import urllib.parse
import urllib.request
from functools import cache

from fetch_osm import NEIGHBORHOODS_FILE, SSL_CONTEXT, load_neighborhood, outer_rings, point_in_ring  # kb/scripts

CENSUS = "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"
TIMEOUT_S = 15


def geocode(address: str, entry: dict) -> tuple[float, float] | None:
    query = address if "san francisco" in address.lower() else f"{address}, San Francisco, CA"
    url = CENSUS + "?" + urllib.parse.urlencode({"address": query, "benchmark": "Public_AR_Current", "format": "json"})
    call = {"type": "tool", "tool": "census.geocode", "query": query}
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(url, context=SSL_CONTEXT, timeout=TIMEOUT_S) as resp:
            matches = json.load(resp)["result"]["addressMatches"]
        call["results"] = [m["matchedAddress"] for m in matches[:1]]
        return (matches[0]["coordinates"]["y"], matches[0]["coordinates"]["x"]) if matches else None
    except Exception as e:
        call["error"] = f"{type(e).__name__}: {e}"
        return None
    finally:
        call["ms"] = round((time.perf_counter() - t0) * 1000)
        entry["calls"].append(call)


@cache
def _neighborhoods() -> list[tuple[str, list]]:
    if not NEIGHBORHOODS_FILE.exists():
        load_neighborhood("Mission")  # downloads the DataSF file once
    features = json.loads(NEIGHBORHOODS_FILE.read_text())["features"]
    return [(f["properties"]["nhood"], outer_rings(f["geometry"])) for f in features]


def neighborhood_of(lat: float, lon: float) -> str | None:
    """The DataSF analysis neighborhood containing the point; None if outside San Francisco."""
    return next((name for name, rings in _neighborhoods() if any(point_in_ring(lon, lat, r) for r in rings)), None)
