#!/usr/bin/env python3
"""
findstocked.py - Find recently stocked trout near a location (NH + VT)

Usage:
    python3 findstocked.py <location> [radius_miles] [--days N]

Examples:
    python3 findstocked.py Hanover,NH 50
    python3 findstocked.py Hanover,NH 25 --days 30
    python3 findstocked.py "White River Junction,VT" 40

Requires:
    pip install requests beautifulsoup4
"""

import sys
import math
import time
import json
import argparse
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from bs4 import BeautifulSoup

# ---------------------------------------------------------------------------
# Data sources
# ---------------------------------------------------------------------------

# NH: ArcGIS FishData table (denormalized stocking events with dates + species)
NH_FISHDATA_URL = (
    "https://services8.arcgis.com/hg1B9Egwk1I5p300/arcgis/rest/services"
    "/FishStocking_view/FeatureServer/5/query"
)

# VT: ANR WebForms stocking search
VT_STOCKING_URL = "https://anrweb.vt.gov/FWD/FW/FishStockingSearch.aspx"

# Nominatim geocoder (free, no key, 1 req/sec limit)
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"

# Persistent geocode cache file so repeated runs don't re-hit Nominatim
GEO_CACHE_FILE = Path(__file__).parent / ".geo_cache.json"

DEFAULT_RADIUS = 50
DEFAULT_DAYS = 60
PAGE_SIZE = 2000

SPECIES_CODES = {
    # NH codes
    "RT":  "Rainbow Trout",
    "BT":  "Brook Trout",
    "EBT": "Eastern Brook Trout",
    "LLS": "Landlocked Atlantic Salmon",
    "LT":  "Lake Trout",
    "SMB": "Smallmouth Bass",
    "WE":  "Walleye",
    # VT codes
    "BKT": "Brook Trout",
    "BNT": "Brown Trout",
    "RBT": "Rainbow Trout",
    "LAT": "Lake Trout",
    "LAS": "Landlocked Atlantic Salmon",
    "STT": "Steelhead Rainbow Trout",
    "ATS": "Atlantic Salmon",
}

# ---------------------------------------------------------------------------
# Geocoding
# ---------------------------------------------------------------------------

def _load_geo_cache() -> dict:
    if GEO_CACHE_FILE.exists():
        try:
            return json.loads(GEO_CACHE_FILE.read_text())
        except Exception:
            pass
    return {}

def _save_geo_cache(cache: dict) -> None:
    try:
        GEO_CACHE_FILE.write_text(json.dumps(cache, indent=2))
    except Exception:
        pass

_geo_cache: dict = _load_geo_cache()

def geocode(query: str) -> tuple | None:
    """Return (lat, lon) for a US location string, or None. Persists cache."""
    if query in _geo_cache:
        val = _geo_cache[query]
        return tuple(val) if val else None

    params = {"q": query, "format": "json", "limit": 1, "countrycodes": "us"}
    headers = {"User-Agent": "findstocked/1.0 (open-source trout stocking finder)"}
    try:
        r = requests.get(NOMINATIM_URL, params=params, headers=headers, timeout=10)
        r.raise_for_status()
        results = r.json()
        if results:
            coords = [float(results[0]["lat"]), float(results[0]["lon"])]
            _geo_cache[query] = coords
            _save_geo_cache(_geo_cache)
            time.sleep(1.1)  # Nominatim rate limit: 1 req/sec
            return tuple(coords)
    except Exception:
        pass

    _geo_cache[query] = None
    _save_geo_cache(_geo_cache)
    return None

# ---------------------------------------------------------------------------
# Distance
# ---------------------------------------------------------------------------

def haversine(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in miles."""
    R = 3958.8
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))

# ---------------------------------------------------------------------------
# NH data: ArcGIS FishStocking_view FeatureServer table 5 (FishData)
# card_BOW_TOWN is "WATERBODY NAME_TOWN" (rsplit on last underscore)
# ---------------------------------------------------------------------------

def fetch_nh_stockings(days: int) -> list[dict]:
    cutoff_dt = datetime.now(timezone.utc) - timedelta(days=days)
    # ArcGIS requires TIMESTAMP 'YYYY-MM-DD HH:MM:SS' syntax, not raw epoch ms
    cutoff_ts = cutoff_dt.strftime("%Y-%m-%d %H:%M:%S")
    records: list[dict] = []
    offset = 0

    while True:
        params = {
            "where": f"card_STOCK_DATE >= TIMESTAMP '{cutoff_ts}'",
            "outFields": (
                "SPECIES,FISH_NUMBER,FISH_POUNDS,AGE_CLASS,"
                "card_BOW_TOWN,card_STOCK_DATE,card_HATCHERY"
            ),
            "orderByFields": "card_STOCK_DATE DESC",
            "resultOffset": offset,
            "resultRecordCount": PAGE_SIZE,
            "f": "json",
        }
        try:
            r = requests.get(
                NH_FISHDATA_URL, params=params,
                headers={"User-Agent": "findstocked/1.0"}, timeout=20,
            )
            r.raise_for_status()
            data = r.json()
        except Exception as e:
            print(f"  [NH] Fetch error: {e}", file=sys.stderr)
            break

        for feat in data.get("features", []):
            a = feat["attributes"]
            bow_town = (a.get("card_BOW_TOWN") or "").strip()

            # "SPOFFORD LAKE_CHESTERFIELD" → waterbody / town
            if "_" in bow_town:
                wb_raw, town_raw = bow_town.rsplit("_", 1)
            else:
                wb_raw, town_raw = bow_town, ""

            stock_ms = a.get("card_STOCK_DATE")
            date_str = (
                datetime.utcfromtimestamp(stock_ms / 1000).strftime("%Y-%m-%d")
                if stock_ms else "Unknown"
            )
            sp_code = (a.get("SPECIES") or "").strip()
            records.append({
                "state":     "NH",
                "waterbody": wb_raw.title(),
                "town":      town_raw.title(),
                "species":   SPECIES_CODES.get(sp_code, sp_code),
                "count":     a.get("FISH_NUMBER") or "",
                "pounds":    a.get("FISH_POUNDS") or "",
                "age_class": (a.get("AGE_CLASS") or "").strip(),
                "date":      date_str,
                "hatchery":  (a.get("card_HATCHERY") or "").title(),
            })

        if not data.get("exceededTransferLimit"):
            break
        offset += PAGE_SIZE

    return records

# ---------------------------------------------------------------------------
# VT data: ANR WebForms stocking search (ASP.NET POST with VIEWSTATE)
# ---------------------------------------------------------------------------

def fetch_vt_stockings() -> list[dict]:
    session = requests.Session()
    session.headers["User-Agent"] = "findstocked/1.0 (open-source trout stocking finder)"

    # GET: collect VIEWSTATE, EVENTVALIDATION, and current dropdown values
    try:
        r = session.get(VT_STOCKING_URL, timeout=15)
        r.raise_for_status()
    except Exception as e:
        print(f"  [VT] Could not load search page: {e}", file=sys.stderr)
        return []

    soup = BeautifulSoup(r.text, "html.parser")
    form = soup.find("form")
    if not form:
        print("  [VT] No form found on search page", file=sys.stderr)
        return []

    post_data: dict = {}

    # Pull hidden inputs only (VIEWSTATE, EVENTVALIDATION, etc.)
    # Do NOT include submit buttons here — including Reset alongside Search
    # causes the server to reset the form and return no data.
    for inp in form.find_all("input", type="hidden"):
        name = inp.get("name") or ""
        if name:
            post_data[name] = inp.get("value") or ""

    # Configure dropdowns: current year + completed stockings
    current_year = str(datetime.now().year)
    for sel in form.find_all("select"):
        name   = sel.get("name") or ""
        sel_id = (sel.get("id") or "").lower()
        opts   = sel.find_all("option")
        if not name or not opts:
            continue

        # Default: first option
        post_data[name] = opts[0].get("value", "")

        if "year" in sel_id:
            for opt in opts:
                if opt.get("value") == current_year or opt.get_text(strip=True) == current_year:
                    post_data[name] = opt["value"]
                    break
        elif any(k in sel_id for k in ("sched", "status", "complet")):
            for opt in opts:
                if "complet" in opt.get_text().lower():
                    post_data[name] = opt.get("value", "")
                    break

    # Explicitly add only the search button (not Reset)
    post_data["ctl00$body$btnSearch"] = "Search"

    # POST the form
    try:
        r2 = session.post(VT_STOCKING_URL, data=post_data, timeout=25)
        r2.raise_for_status()
    except Exception as e:
        print(f"  [VT] Search submission failed: {e}", file=sys.stderr)
        return []

    soup2 = BeautifulSoup(r2.text, "html.parser")

    # Find the results grid — first table whose headers mention key fields
    table = None
    for t in soup2.find_all("table"):
        ths = {th.get_text(strip=True).lower() for th in t.find_all("th")}
        if ths & {"species", "waterbody", "town", "date stocked", "date"}:
            table = t
            break

    if not table:
        print("  [VT] Could not find results table in response", file=sys.stderr)
        return []

    col_names = [th.get_text(strip=True).lower() for th in table.find_all("th")]
    records: list[dict] = []

    for row in table.find_all("tr")[1:]:
        cells = [td.get_text(strip=True) for td in row.find_all("td")]
        if not cells:
            continue
        rd = dict(zip(col_names, cells))

        # VT columns: year | water | town | location | species |
        #   planned number stocked | actual number stocked | age | length | date stocked | county
        waterbody = rd.get("water") or rd.get("waterbody") or rd.get("water body") or ""
        town      = rd.get("town") or ""
        species   = rd.get("species") or ""
        date      = rd.get("date stocked") or rd.get("date") or rd.get("stocking date") or ""
        count = (
            rd.get("actual number stocked") or rd.get("number") or
            rd.get("# fish") or rd.get("number of fish") or ""
        )

        if not (waterbody or town):
            continue

        records.append({
            "state":     "VT",
            "waterbody": waterbody,
            "town":      town,
            "county":    rd.get("county") or "",
            "species":   SPECIES_CODES.get(species, species),
            "count":     count,
            "date":      date,
            "hatchery":  rd.get("hatchery") or "",
        })

    return records

# ---------------------------------------------------------------------------
# Distance filtering
# ---------------------------------------------------------------------------

def filter_by_distance(
    records: list[dict],
    ref_lat: float,
    ref_lon: float,
    radius: float,
    verbose: bool = True,
) -> list[dict]:
    """Geocode each record's town, compute distance, return those within radius."""
    results: list[dict] = []
    town_coords: dict = {}
    geocoded = 0
    skipped = 0

    for rec in records:
        town  = rec.get("town", "").strip()
        state = rec.get("state", "")
        if not town:
            skipped += 1
            continue

        geo_key = f"{town}, {state}"
        if geo_key not in town_coords:
            coords = geocode(geo_key)
            town_coords[geo_key] = coords
            if coords:
                geocoded += 1

        coords = town_coords[geo_key]
        if not coords:
            skipped += 1
            continue

        dist = haversine(ref_lat, ref_lon, coords[0], coords[1])
        if dist <= radius:
            results.append({**rec, "distance": dist})

    if verbose:
        cached = sum(1 for v in town_coords.values() if v)
        print(f"  → geocoded {geocoded} new town(s), "
              f"{cached - geocoded} from cache, {skipped} skipped")

    return results

# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

def print_results(results: list[dict], location: str, radius: float) -> None:
    # Deduplicate on (state, waterbody, town, species, date)
    seen: set = set()
    deduped: list[dict] = []
    for r in results:
        key = (r["state"], r["waterbody"], r["town"], r["species"], r["date"])
        if key not in seen:
            seen.add(key)
            deduped.append(r)

    deduped.sort(key=lambda r: (round(r["distance"]), r.get("date", ""), r["waterbody"]))

    print(f"\n{'='*65}")
    print(f"  {len(deduped)} stocking event(s) within {radius:.0f} mi of {location}")
    print(f"{'='*65}")

    if not deduped:
        print("\n  No recent stocking events found nearby.\n")
        return

    for r in deduped:
        dist   = r["distance"]
        header = f"  [{r['state']}]  {r['waterbody']}  —  {r['town']}, {r['state']}  ({dist:.1f} mi)"
        print(f"\n{header}")
        print(f"       Species:  {r['species']}")
        print(f"       Date:     {r['date']}")

        cnt = r.get("count")
        if cnt:
            fmt = f"{cnt:,}" if isinstance(cnt, int) else str(cnt)
            print(f"       Stocked:  {fmt} fish")

        if r.get("hatchery"):
            print(f"       Hatchery: {r['hatchery']}")

    print()

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Find recently stocked trout within a radius (NH + VT)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "Examples:\n"
            "  python3 findstocked.py Hanover,NH 50\n"
            "  python3 findstocked.py Hanover,NH 25 --days 30\n"
            '  python3 findstocked.py "White River Junction,VT" 40\n'
        ),
    )
    p.add_argument("location", help="Center location (e.g. Hanover,NH)")
    p.add_argument(
        "radius", nargs="?", type=float, default=DEFAULT_RADIUS,
        help=f"Search radius in miles (default: {DEFAULT_RADIUS})",
    )
    p.add_argument(
        "--days", type=int, default=DEFAULT_DAYS,
        help=f"Lookback window in days (default: {DEFAULT_DAYS})",
    )
    p.add_argument(
        "--nh-only", action="store_true", help="Skip VT data"
    )
    p.add_argument(
        "--vt-only", action="store_true", help="Skip NH data"
    )
    return p.parse_args()


def main() -> None:
    args = parse_args()
    # Normalize "Hanover,NH" → "Hanover, NH" for cleaner geocoding
    location = args.location.replace(",", ", ").strip()
    radius   = args.radius
    days     = args.days

    print(f"\nGeocoding '{location}'...")
    ref = geocode(location)
    if not ref:
        sys.exit(
            f"Error: could not geocode '{location}'.\n"
            "Try including the state abbreviation, e.g. 'Hanover, NH'"
        )
    ref_lat, ref_lon = ref
    print(f"  → {ref_lat:.4f}°N, {abs(ref_lon):.4f}°W\n")

    all_records: list[dict] = []

    if not args.vt_only:
        print(f"Fetching NH stocking data (last {days} days)...")
        nh = fetch_nh_stockings(days)
        print(f"  → {len(nh)} event(s) fetched from NH Fish & Game ArcGIS")
        all_records.extend(nh)

    if not args.nh_only:
        print("Fetching VT stocking data...")
        vt = fetch_vt_stockings()
        print(f"  → {len(vt)} event(s) fetched from VT Fish & Wildlife")
        all_records.extend(vt)

    print(f"\nGeocoding towns and filtering within {radius:.0f} miles...")
    nearby = filter_by_distance(all_records, ref_lat, ref_lon, radius)

    print_results(nearby, location, radius)


if __name__ == "__main__":
    main()
