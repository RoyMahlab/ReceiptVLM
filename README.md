# RecieptsVLM

Two related tools built on Israel's supermarket price-transparency data:

1. **Receipt reader**: reads Hebrew supermarket receipt PDFs (store, address, date, items, prices).
2. **Grocery compare app**: an iPhone/Android app that prices your shopping list at nearby
   supermarkets, as a table (by distance band, then price) and on a map.

Set up the Python environment once with [uv](https://docs.astral.sh/uv/):

```bash
uv sync               # server + barcode lookup only (~40 MB): enough for the app
uv sync --group ocr   # also the receipt reader (torch, Qwen3-VL, Hebrew OCR: ~6 GB)
```

Note that `uv sync` makes the environment match exactly what you ask for, so on a machine that
runs the receipt reader always include `--group ocr`, or the OCR packages are removed.

## 1. Receipt reader

Needs `uv sync --group ocr`, an NVIDIA GPU with ~20 GB of memory for Qwen3-VL-8B (or Apple silicon
with 24 GB+, slower), and poppler for PDF rendering (`apt install poppler-utils` / `brew install poppler`).

```bash
uv run compare_ocr.py data/ --backends header hybrid
```

- `header`: store name, branch, address, date (DD/MM/YYYY) and time, read from a crop of the receipt top.
- `hybrid`: items (code, name, quantity, price) using Qwen3-VL plus a Hebrew OCR model.
- Item names are then replaced by the official names from the chains' price files (`barcode_lookup.py`).

Results: `ocr_results/final/<receipt>.json`, and `ocr_results/report.html` to compare against the images.

## 2. Grocery compare app

### Server (`server/`)

```bash
uv run python -m server.ingest      # download branches + prices of all supermarket chains (~1 h)
uv run python -m server.geocode     # give branches map coordinates (first run ~30 min, cached)
uv run uvicorn server.api:app --host 0.0.0.0 --port 8000
```

- The database (`.data/prices.sqlite`) takes ~400 MB for all ~1,400 branches (~10 million prices).
  Copy it to another machine instead of rebuilding it; `server.ingest` then refreshes prices.
- Data comes from the chains' public price files via [`israeli-prices`](https://github.com/rxradar/israeli-prices);
  branch locations from OpenStreetMap (Nominatim). Everything is stored in `.data/prices.sqlite`.
- Re-run `server.ingest` daily to refresh prices (then `server.geocode` for any new branches).
- API docs: `http://<host>:8000/docs`. Endpoints: `GET /search?q=`, `POST /basket`, `GET /health`.

### App (`mobile/`, Expo / React Native)

```bash
cd mobile
cp .env.example .env.local          # set EXPO_PUBLIC_API_URL to the server's address
npm install
npx expo start                      # add --tunnel if the phone is not on the same network
```

Install **Expo Go** on the phone (App Store / Google Play) and scan the QR code.
The phone must be able to reach the server's address (same network or VPN).

### How results are ordered

Branches are grouped into distance bands (0–1, 1–3, 3–5, 5–10, 10–20 km, then farther), closest band
first. Inside a band, branches that sell every item on the list come first, cheapest first; then
branches missing items. Distances are straight-line.

### Known limitations

- Prices are shelf prices; promotions (e.g. "2 ב-30") and club discounts are not applied yet.
- Products are compared by barcode. Produce and other items sold under chain-internal codes
  (tomatoes, cucumbers…) usually only match within the same chain.
- A few branches have no usable address and are placed at their city centre (shown as "משוער"),
  or are left off the map.
