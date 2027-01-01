"""HTTP API for the grocery-compare app.

Run:  uv run uvicorn server.api:app --host 0.0.0.0 --port 8000
Docs: http://<host>:8000/docs
"""

import math

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from .db import connect

# Distance bands (km). Results are ordered by band, then by completeness, then by price.
BANDS = [1, 3, 5, 10, 20]

app = FastAPI(title="Grocery compare")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


def db():
    return connect()


def band_of(km):
    for i, edge in enumerate(BANDS):
        if km < edge:
            return i
    return len(BANDS)


def band_label(i):
    lo = 0 if i == 0 else BANDS[i - 1]
    return f"{lo}–{BANDS[i]} ק\"מ" if i < len(BANDS) else f"מעל {BANDS[-1]} ק\"מ"


def haversine_km(lat1, lon1, lat2, lon2):
    p = math.pi / 180
    a = (math.sin((lat2 - lat1) * p / 2) ** 2
         + math.cos(lat1 * p) * math.cos(lat2 * p) * math.sin((lon2 - lon1) * p / 2) ** 2)
    return 12742 * math.asin(math.sqrt(a))


@app.get("/health")
def health():
    con = db()
    q = lambda sql: con.execute(sql).fetchone()[0]
    return {
        "stores": q("SELECT COUNT(*) FROM stores"),
        "stores_with_location": q("SELECT COUNT(*) FROM stores WHERE lat IS NOT NULL"),
        "products": q("SELECT COUNT(*) FROM products"),
        "prices": q("SELECT COUNT(*) FROM prices"),
        "chains": [dict(r) for r in con.execute("SELECT slug, name_he, updated_at FROM chains ORDER BY slug")],
    }


@app.get("/search")
def search(q: str = Query(..., min_length=1), limit: int = Query(25, le=100)):
    """Find products by name (Hebrew substring) or by barcode. Most widely sold first."""
    con = db()
    q = q.strip()
    if q.isdigit():
        where, params = "p.code = ? OR p.code = ?", [q, "729" + q.zfill(10)]
        base = f"SELECT p.* FROM products p WHERE {where}"
    elif len(q) >= 3:
        phrase = '"' + q.replace('"', '""') + '"'
        base = ("SELECT p.* FROM products p WHERE p.id IN (SELECT pn.product_id FROM names_fts f "
                "JOIN product_names pn ON pn.id = f.rowid WHERE names_fts MATCH ?)")
        params = [phrase]
    else:
        base = ("SELECT p.* FROM products p WHERE p.id IN "
                "(SELECT product_id FROM product_names WHERE name LIKE ?)")
        params = [f"%{q}%"]
    rows = con.execute(
        f"""SELECT x.*, MIN(pr.price) AS min_price, MAX(pr.price) AS max_price
            FROM ({base}) x JOIN prices pr ON pr.product_id = x.id
            GROUP BY x.id ORDER BY x.n_stores DESC, x.name LIMIT ?""", params + [limit]).fetchall()
    return [{"code": r["code"], "name": r["name"], "manufacturer": r["manufacturer"],
             "unit_qty": r["unit_qty"], "is_weighted": bool(r["is_weighted"]),
             "n_chains": r["n_chains"], "n_stores": r["n_stores"],
             "min_price": r["min_price"], "max_price": r["max_price"]} for r in rows]


class BasketItem(BaseModel):
    code: str = Field(..., min_length=1, max_length=20)
    qty: float = Field(1, gt=0)  # units, or kg for weighted items


class BasketRequest(BaseModel):
    items: list[BasketItem] = Field(..., min_length=1, max_length=200)
    lat: float
    lon: float
    radius_km: float = Field(10, gt=0, le=100)
    max_results: int = Field(60, gt=0, le=500)


@app.post("/basket")
def basket(req: BasketRequest):
    """Cost of the list at every branch within radius_km, grouped into distance bands."""
    con = db()
    qty = {}
    for it in req.items:
        qty[it.code] = qty.get(it.code, 0) + it.qty
    products = {r["id"]: r for r in con.execute(
        f"SELECT id, code, name FROM products WHERE code IN ({','.join('?' * len(qty))})", list(qty))}
    if not products:
        raise HTTPException(404, "none of the items are known")

    # bounding box prefilter, then exact distance
    dlat = req.radius_km / 111.0
    dlon = req.radius_km / (111.0 * max(math.cos(math.radians(req.lat)), 0.1))
    stores = con.execute(
        """SELECT s.*, c.name_he AS chain_he FROM stores s JOIN chains c ON c.slug = s.chain
           WHERE s.lat BETWEEN ? AND ? AND s.lon BETWEEN ? AND ?""",
        (req.lat - dlat, req.lat + dlat, req.lon - dlon, req.lon + dlon)).fetchall()
    stores = {s["id"]: (s, haversine_km(req.lat, req.lon, s["lat"], s["lon"])) for s in stores}
    stores = {k: v for k, v in stores.items() if v[1] <= req.radius_km}
    if not stores:
        return {"bands": [band_label(i) for i in range(len(BANDS) + 1)], "results": []}

    lines = {}
    for r in con.execute(
            f"""SELECT product_id, store_pk, price FROM prices
                WHERE product_id IN ({','.join('?' * len(products))})
                  AND store_pk IN ({','.join('?' * len(stores))})""",
            list(products) + list(stores)):
        lines.setdefault(r["store_pk"], {})[r["product_id"]] = r["price"]

    wanted = list(qty)
    results = []
    for pk, found in lines.items():
        s, km = stores[pk]
        items, total = [], 0.0
        for pid, price in found.items():
            code = products[pid]["code"]
            line_total = round(price * qty[code], 2)
            total += line_total
            items.append({"code": code, "name": products[pid]["name"], "price": price,
                          "qty": qty[code], "line_total": line_total})
        found_codes = {i["code"] for i in items}
        b = band_of(km)
        results.append({
            "store_pk": pk, "chain": s["chain"], "chain_he": s["chain_he"], "branch": s["name"],
            "address": ", ".join(x for x in (s["address"], s["city"]) if x),
            "lat": s["lat"], "lon": s["lon"], "geo_quality": s["geo_quality"],
            "distance_km": round(km, 2), "band": b, "band_label": band_label(b),
            "total": round(total, 2), "n_found": len(items), "n_wanted": len(wanted),
            "missing": [c for c in wanted if c not in found_codes],
            "prices_at": s["prices_at"], "items": items,
        })
    # within a band: complete baskets first (a cheaper total that lacks items is not cheaper), then price
    results.sort(key=lambda r: (r["band"], len(r["missing"]), r["total"], r["distance_km"]))
    return {"bands": [band_label(i) for i in range(len(BANDS) + 1)], "results": results[:req.max_results]}
