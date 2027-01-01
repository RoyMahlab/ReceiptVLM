#!/usr/bin/env python
"""Fix OCR'd item names using Israel's price-transparency data.

Israeli chains must publish their full price files (PriceFull), which list every
item's code and official name. This module downloads those public files (via the
`israeli-prices` package), caches them for the day, and replaces each OCR'd item
name with the official name for its code. Receipt codes never leave the machine:
whole files are downloaded and the lookup is local.

Lookup order for each item code:
  1. the receipt's own chain (all of its stores merged), detected from store_name;
  2. fallback chains (a few stores each), for items the own chain no longer sells.
Receipts print short codes for some items (e.g. 66264); the price files hold them as
full 13-digit codes (7290000066264), so "729" + the code padded to 10 digits is tried too.

A match from a fallback chain is accepted only if the code is a full 13-digit barcode
or the official name resembles the OCR name, since short internal codes can mean
different products in different chains.

Usage (post-process existing compare_ocr.py output, no re-OCR):
  python barcode_lookup.py ocr_results
  python barcode_lookup.py ocr_results --items-from qwen-json
"""

import argparse
import datetime as dt
import json
from difflib import SequenceMatcher
from pathlib import Path

CACHE_DIR = Path(__file__).parent / ".cache" / "catalogs"
FALLBACK_CHAINS = ("shufersal", "rami-levy")
FALLBACK_STORES = 3  # stores per fallback chain
MIN_SIMILARITY = 0.5  # for fallback-chain matches of short codes


# ---------------------------------------------------------------------------
# Catalogs
# ---------------------------------------------------------------------------

def chain_for_store(store_name):
    """Map a receipt's Hebrew store name (e.g. 'אושר עד') to an israeli-prices slug."""
    import israeli_prices as ilp
    if not store_name:
        return None
    norm = lambda s: (s or "").replace(" ", "").replace("-", "")
    target = norm(store_name)
    best, best_score = None, 0.0
    for c in ilp.list_chains():
        if not c.implemented or not c.name_he:
            continue
        he = norm(c.name_he)
        score = 1.0 if (he in target or target in he) else SequenceMatcher(None, he, target).ratio()
        if score > best_score:
            best, best_score = c.slug, score
    return best if best_score >= 0.8 else None


def load_catalog(chain, max_stores=None, barcoded_only=False):
    """Return {item_code: {"name", "manufacturer"}} for a chain, cached per day."""
    import israeli_prices as ilp
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    tag = f"{chain}_{max_stores or 'all'}{'_bc' if barcoded_only else ''}_{dt.date.today()}"
    path = CACHE_DIR / f"{tag}.json"
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))

    stores = ilp.get_stores(chain).stores
    if max_stores:
        stores = stores[:max_stores]
    catalog, failed = {}, 0
    for st in stores:
        try:
            items = ilp.get_prices(chain, st.store_id).items
        except Exception as e:  # a store's file can be missing or malformed
            failed += 1
            print(f"    {chain} store {st.store_id}: {type(e).__name__}")
            continue
        for it in items:
            if barcoded_only and not it.is_barcoded:
                continue
            catalog.setdefault(it.item_code, {"name": (it.name or "").strip(),
                                              "manufacturer": (it.manufacturer or "").strip() or None})
    print(f"  catalog {chain}: {len(catalog)} items from {len(stores) - failed} store(s)")
    path.write_text(json.dumps(catalog, ensure_ascii=False), encoding="utf-8")
    return catalog


def code_candidates(code):
    code = str(code or "").strip()
    if not code.isdigit():
        return []
    out = [code]
    if len(code) < 13:
        out += ["729" + code.zfill(10), code.zfill(13)]
    return list(dict.fromkeys(out))


def similarity(a, b):
    """Name similarity ignoring spaces (OCR names often have stray spaces)."""
    a, b = (a or "").replace(" ", ""), (b or "").replace(" ", "")
    return SequenceMatcher(None, a, b).ratio() if a and b else 0.0


class Lookup:
    def __init__(self, own_chain=None, fallback_chains=FALLBACK_CHAINS):
        self.sources = []  # (chain, catalog, is_own)
        if own_chain:
            self.sources.append((own_chain, load_catalog(own_chain), True))
        for ch in fallback_chains:
            if ch != own_chain:
                try:
                    self.sources.append((ch, load_catalog(ch, FALLBACK_STORES, barcoded_only=False), False))
                except Exception as e:
                    print(f"  fallback {ch} unavailable: {type(e).__name__}: {e}")

    def find(self, code, ocr_name):
        """Return (entry, chain, matched_code, similarity) or None."""
        for chain, catalog, is_own in self.sources:
            for cand in code_candidates(code):
                entry = catalog.get(cand)
                if not entry or not entry["name"]:
                    continue
                sim = similarity(entry["name"], ocr_name)
                if is_own or len(str(code)) == 13 or sim >= MIN_SIMILARITY:
                    return entry, chain, cand, sim
        return None


def fix_items(items, lookup):
    """Replace item names with official names; keep the OCR name alongside."""
    fixed = []
    for it in items:
        it = dict(it)
        ocr_name = it.get("name")
        hit = lookup.find(it.get("code"), ocr_name)
        if hit:
            entry, chain, matched, sim = hit
            it["name"] = entry["name"]
            it["ocr_name"] = ocr_name
            it["manufacturer"] = entry["manufacturer"]
            it["full_code"] = matched
            it["name_source"] = f"catalog:{chain}"
            it["name_similarity"] = round(sim, 2)
        else:
            it["name_source"] = "ocr"
        fixed.append(it)
    return fixed


# ---------------------------------------------------------------------------
# Post-processing compare_ocr.py output
# ---------------------------------------------------------------------------

HEADER_KEYS = ("store_name", "branch", "address", "date", "time")


def finalize(out_dir, items_from=("hybrid", "qwen-json")):
    """Write <out>/final/<receipt>.json: header fields + items with official names.

    Header fields come from the `header` backend when it ran, else from the items
    backend. Items come from the first of `items_from` that produced valid JSON.
    """
    out_dir = Path(out_dir)
    final_dir = out_dir / "final"
    final_dir.mkdir(exist_ok=True)
    names = sorted({p.stem for b in ("header", *items_from) for p in (out_dir / b).glob("*.json")})
    lookups = {}  # chain -> Lookup, built once per chain
    summary = {}
    for name in names:
        def load(b):
            try:
                return json.loads((out_dir / b / f"{name}.json").read_text(encoding="utf-8"))
            except (FileNotFoundError, json.JSONDecodeError):
                return None
        header = load("header") or {}
        src, body = next(((b, d) for b in items_from if (d := load(b)) and d.get("items")), (None, None))
        if body is None:
            print(f"  {name}: no valid items JSON, skipped")
            continue
        receipt = {k: header.get(k) or body.get(k) for k in HEADER_KEYS}
        chain = chain_for_store(receipt["store_name"])
        if chain not in lookups:
            print(f"  building lookup for chain {chain or '(unknown, fallbacks only)'} ...")
            lookups[chain] = Lookup(chain)
        receipt["chain"] = chain
        receipt["items"] = fix_items(body["items"], lookups[chain])
        for k in ("discounts", "total", "payment_method"):
            receipt[k] = body.get(k)
        receipt["items_source"] = src
        (final_dir / f"{name}.json").write_text(json.dumps(receipt, ensure_ascii=False, indent=2), encoding="utf-8")
        n = len(receipt["items"])
        n_cat = sum(1 for i in receipt["items"] if i["name_source"] != "ocr")
        summary[name] = {"items": n, "names_from_catalog": n_cat}
        print(f"  {name}: {n_cat}/{n} item names from catalog")
    return summary


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out_dir", nargs="?", default="ocr_results")
    ap.add_argument("--items-from", nargs="+", default=["hybrid", "qwen-json"],
                    help="Backends to take items from, in order of preference")
    args = ap.parse_args()
    finalize(args.out_dir, tuple(args.items_from))
    print(f"Done. See {Path(args.out_dir) / 'final'}/")


if __name__ == "__main__":
    main()
