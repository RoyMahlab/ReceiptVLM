#!/usr/bin/env python
"""Give branches map coordinates, using OpenStreetMap's Nominatim geocoder.

Only public branch addresses are sent. Nominatim's usage policy allows at most
1 request per second, so a first full run takes ~30 minutes; every query is
cached, so later runs only look up new or changed branches.

Usage:
  uv run python -m server.geocode
  uv run python -m server.geocode --limit 20    # quick test
"""

import argparse
import difflib
import math
import re
import time

import httpx

from .db import connect

NOMINATIM = "https://nominatim.openstreetmap.org/search"
HEADERS = {"User-Agent": "grocery-compare-dev/0.1"}
ONLINE = re.compile(r"https?://|www\.|משלוחים|אינטרנט|אונליין|online", re.I)
JUNK = {"", "unknown", "none", "null", "0", "-"}

_last = 0.0


MAX_FROM_CITY_KM = 15  # an address result farther than this from its city centre is rejected


def km(a, b):
    p = math.pi / 180
    h = (math.sin((b[0] - a[0]) * p / 2) ** 2
         + math.cos(a[0] * p) * math.cos(b[0] * p) * math.sin((b[1] - a[1]) * p / 2) ** 2)
    return 12742 * math.asin(math.sqrt(h))


def nominatim(con, query, **structured):
    """Cached lookup; returns (lat, lon) or None. Sleeps to respect 1 req/s.

    `query` is free text; with keyword args (e.g. city=..., featuretype=...) a
    structured query is sent instead and `query` is only the cache key.
    """
    global _last
    row = con.execute("SELECT lat, lon FROM geocache WHERE query = ?", (query,)).fetchone()
    if row:
        return (row["lat"], row["lon"]) if row["lat"] is not None else None
    time.sleep(max(0.0, 1.1 - (time.time() - _last)))
    _last = time.time()
    try:
        r = httpx.get(NOMINATIM, headers=HEADERS, timeout=30,
                      params={**(structured or {"q": query}), "countrycodes": "il,ps",  # ps: settlements in the West Bank
                              "format": "jsonv2", "limit": 1})
        r.raise_for_status()
        res = r.json()
    except httpx.HTTPError as e:
        print(f"  geocoder error for {query!r}: {e}")
        return None  # not cached: retry next run
    latlon = (float(res[0]["lat"]), float(res[0]["lon"])) if res else None
    con.execute("INSERT OR REPLACE INTO geocache VALUES (?, ?, ?)", (query, *(latlon or (None, None))))
    con.commit()
    return latlon


def clean_address(address):
    a = (address or "").strip()
    a = re.sub(r",?\s*ישראל\s*$", "", a)
    a = re.sub(r"\s+", " ", a.replace(" ,", ","))
    return None if a.lower() in JUNK or ONLINE.search(a) else a


_locality_names = None


def normalize_city(con, city):
    """Fix misspelled city names (e.g. 'תל אבית יפה') against the official localities list."""
    global _locality_names
    city = (city or "").strip()
    if not city or city.lower() in JUNK:
        return None
    if _locality_names is None:
        _locality_names = [r["name"] for r in con.execute("SELECT name FROM localities")]
    if city in _locality_names:
        return city
    squash = lambda x: re.sub(r"[\s\-־–]", "", x)
    by_squash = {squash(n): n for n in _locality_names}
    if squash(city) in by_squash:
        return by_squash[squash(city)]
    close = difflib.get_close_matches(squash(city), list(by_squash), n=1, cutoff=0.75)
    return by_squash[close[0]] if close else city


def city_centre(con, city):
    # settlement-only structured search: avoids matching a street or shop named like the city
    return nominatim(con, f"city:{city}", city=city, featuretype="settlement")


def street_part(addr):
    """'ז'בוטינסקי 45 מתחם סטאר סנטר' -> 'ז'בוטינסקי 45' (cut after the house number)."""
    m = re.match(r"^\D*?\d+[א-ת]?\b", addr)
    part = m.group(0).strip(" ,") if m else ""
    return part if re.search(r"[א-תA-Za-z]", part) else None  # need a street name, not just a number


def geocode_store(con, st):
    if ONLINE.search(f"{st['name']} {st['address']}"):
        return None, None  # online-only branch, no location
    addr, city = clean_address(st["address"]), normalize_city(con, st["city"])
    centre = city_centre(con, city) if city else None
    queries = []
    if addr:
        short = street_part(addr)
        for a in dict.fromkeys(x for x in (addr, short) if x):
            queries.append(f"{a}, {city}" if city and city not in a else a)
    for q in queries:
        hit = nominatim(con, q)
        if hit and (centre is None or km(hit, centre) <= MAX_FROM_CITY_KM):
            return hit, "address"
    if centre:
        return centre, "city"  # fall back to the city centre
    return None, None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--limit", type=int, help="Geocode at most N branches")
    args = ap.parse_args()
    con = connect()
    todo = con.execute("SELECT * FROM stores WHERE geo_quality IS NULL ORDER BY chain, store_id").fetchall()
    if args.limit:
        todo = todo[:args.limit]
    print(f"geocoding {len(todo)} branch(es) (~{len(todo) * 1.2 / 60:.0f} min at most)")
    stats = {"address": 0, "city": 0, None: 0}
    for i, st in enumerate(todo, 1):
        latlon, quality = geocode_store(con, st)
        con.execute("UPDATE stores SET lat = ?, lon = ?, geo_quality = ? WHERE id = ?",
                    (*(latlon or (None, None)), quality or "none", st["id"]))
        con.commit()
        stats[quality] += 1
        if i % 50 == 0 or i == len(todo):
            print(f"  {i}/{len(todo)}: {stats['address']} by address, {stats['city']} city only, "
                  f"{stats[None]} not found")


if __name__ == "__main__":
    main()
