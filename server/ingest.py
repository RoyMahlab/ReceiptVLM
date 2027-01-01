#!/usr/bin/env python
"""Download supermarket branches and shelf prices into the local database.

Uses the public price-transparency files (via `israeli-prices`). Chains are
downloaded in parallel (they are on different portals), branches within a chain
one after another, to be polite to each portal.

Usage:
  uv run python -m server.ingest                      # all supermarket chains
  uv run python -m server.ingest --chains osher-ad rami-levy
  uv run python -m server.ingest --max-stores 5       # quick test
Then geocode new branches:  uv run python -m server.geocode
"""

import argparse
import datetime as dt
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

import httpx
import israeli_prices as ilp

from .db import connect

LOCALITIES_URL = ("https://data.gov.il/api/3/action/datastore_search"
                  "?resource_id=5c78e9fa-c2e2-4771-93ff-7f400a12f7ba&limit=5000")

_write_lock = threading.Lock()   # one writer at a time
_code_ids = {}                   # product code -> products.id, shared by all threads


def load_localities(con):
    """CBS locality codes (e.g. 5000) -> Hebrew names (e.g. תל אביב - יפו)."""
    if con.execute("SELECT COUNT(*) FROM localities").fetchone()[0]:
        return
    recs = httpx.get(LOCALITIES_URL, timeout=60).json()["result"]["records"]
    con.executemany("INSERT OR REPLACE INTO localities VALUES (?, ?)",
                    [(str(int(r["סמל_ישוב"])), r["שם_ישוב"].strip()) for r in recs])
    con.commit()
    print(f"loaded {len(recs)} localities")


def resolve_city(con, raw):
    """Chains publish either a CBS code ('5000') or a name ('גן יבנה')."""
    raw = (raw or "").strip()
    if not raw or raw in ("0", "None", "unknown"):
        return None, None
    if raw.isdigit():
        row = con.execute("SELECT name FROM localities WHERE code = ?", (str(int(raw)),)).fetchone()
        return raw, (row["name"] if row else None)
    return None, raw


def product_ids(con, items):
    """Return [products.id] for PriceItems, inserting unseen products. Caller holds the lock."""
    new = [it for it in {it.item_code: it for it in items}.values() if it.item_code not in _code_ids]
    if new:
        con.executemany(
            "INSERT OR IGNORE INTO products (code, name, manufacturer, unit_qty, is_weighted) "
            "VALUES (?, ?, ?, ?, ?)",
            [(it.item_code, (it.name or "").strip(), (it.manufacturer or "").strip() or None,
              it.unit_qty, int(bool(it.is_weighted))) for it in new])
        for code in [it.item_code for it in new]:
            _code_ids[code] = con.execute("SELECT id FROM products WHERE code = ?", (code,)).fetchone()[0]
    return [_code_ids[it.item_code] for it in items]


def ingest_chain(chain, max_stores=None):
    con = connect()
    info = next(c for c in ilp.list_chains() if c.slug == chain)
    stores = ilp.get_stores(chain).stores
    if max_stores:
        stores = stores[:max_stores]
    with _write_lock:
        con.execute("INSERT OR REPLACE INTO chains (slug, name, name_he, updated_at) VALUES (?, ?, ?, "
                    "(SELECT updated_at FROM chains WHERE slug = ?))",
                    (chain, info.name, info.name_he, chain))
        for st in stores:
            code, city = resolve_city(con, st.city)
            con.execute(
                "INSERT INTO stores (chain, store_id, name, address, city_code, city) VALUES (?, ?, ?, ?, ?, ?) "
                "ON CONFLICT (chain, store_id) DO UPDATE SET name = excluded.name, "
                "address = excluded.address, city_code = excluded.city_code, city = excluded.city, "
                # re-geocode only if the address changed
                "lat = CASE WHEN stores.address IS excluded.address THEN stores.lat END, "
                "lon = CASE WHEN stores.address IS excluded.address THEN stores.lon END, "
                "geo_quality = CASE WHEN stores.address IS excluded.address THEN stores.geo_quality END",
                (chain, st.store_id, (st.name or "").strip(), (st.address or "").strip(), code, city))
        con.commit()

    ok = failed = n_prices = 0
    for st in stores:
        try:
            pf = ilp.get_prices(chain, st.store_id)
        except Exception as e:  # missing/malformed file for this branch: keep its old prices
            failed += 1
            print(f"  {chain}/{st.store_id}: {type(e).__name__}: {str(e)[:100]}")
            continue
        items = [it for it in pf.items if it.price is not None and it.item_code]
        stamp = max((it.price_update_time for it in items if it.price_update_time), default=None)
        with _write_lock:
            pk = con.execute("SELECT id FROM stores WHERE chain = ? AND store_id = ?",
                             (chain, st.store_id)).fetchone()[0]
            ids = product_ids(con, items)
            con.executemany(
                "INSERT INTO product_names (product_id, name) VALUES (?, ?) "
                "ON CONFLICT (product_id, name) DO UPDATE SET n = n + 1",
                list({(pid, it.name.strip()) for pid, it in zip(ids, items) if it.name and it.name.strip()}))
            con.execute("DELETE FROM prices WHERE store_pk = ?", (pk,))
            con.executemany("INSERT OR REPLACE INTO prices (product_id, store_pk, price) VALUES (?, ?, ?)",
                            [(pid, pk, float(it.price)) for pid, it in zip(ids, items)])
            con.execute("UPDATE stores SET prices_at = ? WHERE id = ?",
                        (stamp.isoformat() if stamp else dt.datetime.now().isoformat(), pk))
            con.commit()
        ok += 1
        n_prices += len(items)
    with _write_lock:
        con.execute("UPDATE chains SET updated_at = ? WHERE slug = ?", (dt.datetime.now().isoformat(), chain))
        con.commit()
    con.close()
    return chain, ok, failed, n_prices


def finish(con):
    """Recompute display names and search ranking counts; rebuild the search index."""
    con.execute("""
        UPDATE products SET
          n_stores = (SELECT COUNT(*) FROM prices p WHERE p.product_id = products.id),
          n_chains = (SELECT COUNT(DISTINCT s.chain) FROM prices p JOIN stores s ON s.id = p.store_pk
                      WHERE p.product_id = products.id)""")
    con.execute("""
        UPDATE products SET name = COALESCE((SELECT name FROM product_names pn
            WHERE pn.product_id = products.id ORDER BY n DESC, length(name) LIMIT 1), name)""")
    con.execute("INSERT INTO names_fts(names_fts) VALUES ('rebuild')")
    con.commit()


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--chains", nargs="+", help="Chain slugs (default: all supermarket chains)")
    ap.add_argument("--max-stores", type=int, help="Only the first N branches per chain (testing)")
    ap.add_argument("--workers", type=int, default=6, help="Chains downloaded in parallel")
    args = ap.parse_args()

    con = connect()
    load_localities(con)
    _code_ids.update({r["code"]: r["id"] for r in con.execute("SELECT code, id FROM products")})
    chains = args.chains or [c.slug for c in ilp.list_chains() if c.implemented and c.sector == "supermarket"]
    print(f"ingesting {len(chains)} chain(s): {', '.join(chains)}")

    t0 = time.time()
    with ThreadPoolExecutor(args.workers) as pool:
        futures = {pool.submit(ingest_chain, ch, args.max_stores): ch for ch in chains}
        for f in as_completed(futures):
            try:
                chain, ok, failed, n = f.result()
                print(f"{chain}: {ok} branches loaded, {failed} failed, {n} prices  [{time.time() - t0:.0f}s]")
            except Exception as e:
                print(f"{futures[f]}: FAILED {type(e).__name__}: {str(e)[:150]}")
    finish(con)
    n_st, n_pr, n_px = (con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in ("stores", "products", "prices"))
    print(f"done in {time.time() - t0:.0f}s: {n_st} branches, {n_pr} products, {n_px} prices")


if __name__ == "__main__":
    main()
