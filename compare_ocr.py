#!/usr/bin/env python
"""Compare OCR models on Hebrew receipt PDFs.

Each PDF is treated as one receipt (a receipt may span several pages).
Pages are rendered to PNG; for Qwen, a multi-page receipt's pages are stacked
into one tall image so no item is split at a page break. Each backend reads the whole receipt,
JSON outputs are checked (item prices should add up to the total), and a
side-by-side HTML report is written.

Backends:
  paddle-he   Rivok/paddleocr-hebrew (ONNX word detector + SVTRv2 recognizer), plain text
  qwen-text   Qwen3-VL: plain transcription (prone to repetition loops; not run by default)
  qwen-json   Qwen3-VL: structured JSON from the page images
  hybrid      Qwen3-VL JSON, given the images plus paddle-he's text for Hebrew spelling
  header      Qwen3-VL on an upscaled crop of the receipt top: store_name, branch,
              address, date (DD/MM/YYYY), time only. Fast (~5 s) and the most accurate
              way to get those fields.

Setup (once):
  uv sync --group ocr   # dependencies are in pyproject.toml; run scripts with `uv run`

Usage:
  uv run compare_ocr.py receipt.pdf receipt_short.pdf
  uv run compare_ocr.py receipts/ --backends hybrid --out ocr_results
  uv run compare_ocr.py receipts/ --qwen-model Qwen/Qwen3-VL-4B-Instruct

Output layout:
  <out>/pages/<pdf>_p<N>.png
  <out>/<backend>/<pdf>.txt   (or .json for the JSON backends)
  <out>/checks.json           (sum, header and barcode checks per JSON backend and receipt)
  <out>/timings.json
  <out>/report.html           (images + every model's output side by side)
  <out>/final/<pdf>.json      (header + items with official names from the price
                               files; see barcode_lookup.py)
"""

import argparse
import html
import json
import re
import time
from pathlib import Path

from pdf2image import convert_from_path

# ---------------------------------------------------------------------------
# PDF -> images
# ---------------------------------------------------------------------------

def collect_pdfs(inputs):
    pdfs = []
    for p in map(Path, inputs):
        if p.is_dir():
            pdfs += sorted(p.glob("*.pdf")) + sorted(p.glob("*.PDF"))
        elif p.suffix.lower() == ".pdf":
            pdfs.append(p)
        else:
            raise SystemExit(f"Not a PDF or directory: {p}")
    if not pdfs:
        raise SystemExit("No PDFs found.")
    return pdfs


def render_receipts(pdfs, pages_dir, dpi):
    """Return {receipt_name: [page image paths]}, one entry per PDF."""
    pages_dir.mkdir(parents=True, exist_ok=True)
    receipts = {}
    for pdf in pdfs:
        paths = []
        for i, img in enumerate(convert_from_path(str(pdf), dpi=dpi), start=1):
            path = pages_dir / f"{pdf.stem}_p{i}.png"
            img.convert("RGB").save(path)
            paths.append(path)
        receipts[pdf.stem] = paths
    n_pages = sum(map(len, receipts.values()))
    print(f"Rendered {n_pages} page(s) from {len(pdfs)} receipt(s) at {dpi} DPI")
    return receipts


def trim_page(img, thresh=245, pad=10, gap=60, footer_frac=0.12):
    """Crop blank margins from a page and drop a footer band, if there is one.

    The footer is the last block of ink if it is short, lies in the bottom
    `footer_frac` of the page and is separated from the content above by at
    least `gap` blank rows (e.g. the "תודה שקנית / pairzon.com" line printed on
    every page). Dropping it keeps a stitched receipt continuous.
    """
    import numpy as np
    gray = np.asarray(img.convert("L"))
    h = gray.shape[0]
    rows = np.where((gray < thresh).any(axis=1))[0]
    if len(rows) == 0:
        return img
    # split the inked rows into blocks separated by >= gap blank rows
    breaks = np.where(np.diff(rows) > gap)[0]
    starts = np.r_[rows[0], rows[breaks + 1]]
    ends = np.r_[rows[breaks], rows[-1]]
    if len(starts) > 1 and starts[-1] > h * (1 - footer_frac) and ends[-1] - starts[-1] < h * footer_frac:
        ends = ends[:-1]
    top, bottom = max(starts[0] - pad, 0), min(ends[-1] + pad, h)
    return img.crop((0, top, img.width, bottom))


def stitch_pages(pages, out_path):
    """Stack a receipt's pages vertically into one tall image, so no item is
    split across two images. Returns the stitched image path."""
    from PIL import Image
    imgs = [trim_page(Image.open(p).convert("RGB")) for p in pages]
    width = max(i.width for i in imgs)
    canvas = Image.new("RGB", (width, sum(i.height for i in imgs)), "white")
    y = 0
    for i in imgs:
        canvas.paste(i, (0, y))
        y += i.height
    canvas.save(out_path)
    return out_path


# ---------------------------------------------------------------------------
# Backends: each exposes .ext and .run(list_of_page_paths) -> str
# ---------------------------------------------------------------------------

class PaddleHebrew:
    ext = "txt"

    def __init__(self, args):
        from huggingface_hub import snapshot_download
        from paddleocr_hebrew import HebrewOCR

        models = snapshot_download(
            "Rivok/paddleocr-hebrew",
            allow_patterns=["config.json", "charset_v2f.txt", "word-det/*", "server-svtrv2/*"],
        )
        self.ocr = HebrewOCR.word(models)

    def read_page(self, image_path):
        result = self.ocr.read(str(image_path))
        # Text comes back in logical (reading) order; don't reverse it.
        return "\n".join(line["text"] for line in result["lines"])

    def run(self, pages, page_markers=True):
        texts = [self.read_page(p) for p in pages]
        if len(texts) == 1 or not page_markers:
            return "\n".join(texts)
        return "\n".join(f"--- page {i} ---\n{t}" for i, t in enumerate(texts, start=1))


TEXT_PROMPT = (
    "This is an Israeli supermarket receipt in Hebrew. Transcribe all of its text "
    "exactly as printed, line by line, top to bottom. Keep numbers, prices, dates "
    "and barcodes exactly. Output only the transcription, with no commentary."
)

JSON_PROMPT = (
    "This is an Israeli supermarket receipt in Hebrew{pages_note}. Extract its contents "
    "as JSON with exactly this schema:\n"
    "{{\n"
    '  "store_name": string,\n'
    '  "branch": string | null,\n'
    '  "address": string | null,\n'
    '  "date": "DD/MM/YYYY" | null,\n'
    '  "time": "HH:MM" | null,\n'
    '  "items": [{{"code": string | null, "name": string, "quantity": number | null, "price": number}}],\n'
    '  "discounts": [{{"description": string, "amount": number}}],\n'
    '  "total": number | null,\n'
    '  "payment_method": string | null\n'
    "}}\n"
    "Rules:\n"
    "- store_name is the chain name printed large at the top of the receipt "
    "(e.g. שופרסל, רמי לוי, אושר עד), not the receipt-software company in the footer.\n"
    "- branch: the branch name (after סניף), without the word סניף.\n"
    "- address: the store's street address from the header, exactly as printed in "
    "Hebrew: the line with a street name, house number and city (e.g. "
    "\"הרצל 12, ראשון לציון\"), usually just above the phone line (טלפון). It is NOT "
    "the legal company name (a line ending in בע\"מ), the ח.פ. number or the branch line. "
    "Copy the street name letter by letter; do not guess a different street.\n"
    "- date: the purchase date (תאריך קניה / תאריך). Israeli receipts print dates as "
    "day/month/year: copy it in DD/MM/YYYY form exactly as printed and never swap "
    "day and month. If the year is printed with 2 digits, write 20YY.\n"
    "- time: the purchase time (שעה) as HH:MM, 24-hour.\n"
    "- name: the full item description exactly as printed in Hebrew, including the "
    "second line of the description if there is one (size, flavour, brand), joined "
    "with a space. Do not put the item code in the name.\n"
    "- code: the item code / barcode from the קוד פריט column, as a string of digits "
    "copied digit by digit (often 13 digits starting with 729, sometimes short like "
    "66264). null if the line has no code.\n"
    "- quantity: the number in the כמות column (may be a weight such as 0.16).\n"
    "- price: the amount printed in the מחיר column for that item, copied exactly. "
    "Never multiply or divide it.\n"
    "- discounts: any הנחה/מבצע lines, as positive amounts.\n"
    "- total: the amount to pay (לתשלום).\n"
    "Output only the JSON."
)

HEADER_PROMPT = (
    "This is the top part of an Israeli supermarket receipt in Hebrew. "
    "{ocr_note}Extract these fields as JSON:\n"
    "{{\n"
    '  "store_name": string,\n'
    '  "branch": string | null,\n'
    '  "address": string | null,\n'
    '  "date": "DD/MM/YYYY" | null,\n'
    '  "time": "HH:MM" | null\n'
    "}}\n"
    "Rules:\n"
    "- store_name: the chain name printed large at the top (e.g. שופרסל, רמי לוי, אושר עד).\n"
    "- branch: the branch name after סניף, without the word סניף.\n"
    "- address: the street address line: street name, house number and city, usually "
    "just above the phone line (טלפון). Not the legal company name (a line ending in "
    "בע\"מ), not the ח.פ. number. Copy it letter by letter, without the country (ישראל).\n"
    "- date: the purchase date (תאריך קניה). Israeli dates are day/month/year: copy it "
    "as DD/MM/YYYY exactly as printed, never swap day and month.\n"
    "- time: the purchase time (שעה), HH:MM 24-hour.\n"
    "Output only the JSON."
)

def crop_header(page_path, out_path, frac=0.30, scale=2):
    """Crop the top `frac` of the first page (store, address, date) and upscale it."""
    from PIL import Image
    img = trim_page(Image.open(page_path).convert("RGB"))
    crop = img.crop((0, 0, img.width, int(img.height * frac)))
    crop = crop.resize((crop.width * scale, crop.height * scale), Image.LANCZOS)
    crop.save(out_path)
    return out_path


HYBRID_PREFIX = (
    "A Hebrew OCR engine read this receipt. Its Hebrew words are usually spelled "
    "correctly, but its numbers are often split or reordered, lines may be merged, "
    "and it sometimes inserts stray English words or spaces inside Hebrew words. "
    "Use it as the reference for Hebrew spelling (removing stray spaces and English "
    "junk), and use the image for numbers, prices, layout and which text belongs to "
    "which item. Never write Hebrew words backwards.\n\n"
    "OCR text:\n<<<\n{ocr}\n>>>\n\n"
)


class QwenVL:
    _shared = {}  # load the model once even if several qwen modes are selected

    def __init__(self, args, mode):
        self.mode = mode
        self.ext = "txt" if mode == "text" else "json"
        # hybrid: feed Hebrew PaddleOCR text alongside the image(s). Not used for
        # header: on the upscaled crop Qwen reads Hebrew well on its own, and paddle's
        # habit of dropping י at word edges made Qwen copy the misspelling.
        self.paddle = PaddleHebrew(args) if mode == "hybrid" else None
        self.max_new_tokens = args.max_new_tokens
        self.stitch = not args.no_stitch
        key = args.qwen_model
        if key not in QwenVL._shared:
            import torch
            from transformers import AutoModelForImageTextToText, AutoProcessor

            print(f"Loading {key} ...")
            model = AutoModelForImageTextToText.from_pretrained(
                key, dtype=torch.bfloat16, device_map="auto"
            )
            processor = AutoProcessor.from_pretrained(key)
            # Cap per-image resolution so tall receipts don't blow up the token count.
            if args.max_pixels:
                processor.image_processor.size = {
                    "longest_edge": args.max_pixels,
                    "shortest_edge": processor.image_processor.size.get("shortest_edge", 65536),
                }
            QwenVL._shared[key] = (model, processor)
        self.model, self.processor = QwenVL._shared[key]

    def build_prompt(self, pages, n_images):
        if self.mode == "text":
            return TEXT_PROMPT
        note = f", spread over {n_images} page images in order" if n_images > 1 else ""
        prompt = JSON_PROMPT.format(pages_note=note)
        if self.paddle:
            # Paddle reads each page at its native size (its detector downsizes to
            # 1280 px, which would make a stitched image unreadable).
            ocr = self.paddle.run(pages, page_markers=not self.stitch)
            prompt = HYBRID_PREFIX.format(ocr=ocr) + prompt
        return prompt

    def run(self, pages):
        import torch
        from PIL import Image

        if self.mode == "header":
            return self.run_header(pages[0])
        images = pages
        if self.stitch and len(pages) > 1:
            stem = pages[0].name.rsplit("_p", 1)[0]
            images = [stitch_pages(pages, pages[0].parent / f"{stem}_stitched.png")]
        content = [{"type": "image", "image": Image.open(p).convert("RGB")} for p in images]
        content.append({"type": "text", "text": self.build_prompt(pages, len(images))})
        inputs = self.processor.apply_chat_template(
            [{"role": "user", "content": content}], tokenize=True,
            add_generation_prompt=True, return_dict=True, return_tensors="pt",
        ).to(self.model.device)
        with torch.inference_mode():
            out = self.model.generate(**inputs, max_new_tokens=self.max_new_tokens, do_sample=False,
                                      repetition_penalty=1.05)  # curbs "< < < ..." loops
        text = self.processor.batch_decode(
            out[:, inputs["input_ids"].shape[1]:], skip_special_tokens=True
        )[0].strip()
        if self.mode != "text":
            text = self._clean_json(text)
        return text

    def generate(self, images, prompt, max_new_tokens):
        import torch
        from PIL import Image
        content = [{"type": "image", "image": Image.open(p).convert("RGB")} for p in images]
        content.append({"type": "text", "text": prompt})
        inputs = self.processor.apply_chat_template(
            [{"role": "user", "content": content}], tokenize=True,
            add_generation_prompt=True, return_dict=True, return_tensors="pt",
        ).to(self.model.device)
        with torch.inference_mode():
            out = self.model.generate(**inputs, max_new_tokens=max_new_tokens, do_sample=False)
        return self.processor.batch_decode(
            out[:, inputs["input_ids"].shape[1]:], skip_special_tokens=True)[0].strip()

    def run_header(self, first_page):
        stem = first_page.name.rsplit("_p", 1)[0]
        crop = crop_header(first_page, first_page.parent / f"{stem}_header.png")
        text = self._clean_json(self.generate([crop], HEADER_PROMPT.format(ocr_note=""), 512))
        try:  # drop a trailing country name ("..., ישראל") if the model kept it
            d = json.loads(text)
            if d.get("address"):
                d["address"] = re.sub(r"[,\s]*ישראל\s*$", "", d["address"]).strip()
            text = json.dumps(d, ensure_ascii=False, indent=2)
        except json.JSONDecodeError:
            pass
        return text

    @staticmethod
    def _clean_json(text):
        """Strip ```json fences and pretty-print if valid; keep raw text otherwise."""
        m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
        body = m.group(1) if m else text
        try:
            return json.dumps(json.loads(body), ensure_ascii=False, indent=2)
        except json.JSONDecodeError:
            return text


BACKENDS = {
    "paddle-he": lambda a: PaddleHebrew(a),
    "qwen-text": lambda a: QwenVL(a, "text"),
    "qwen-json": lambda a: QwenVL(a, "json"),
    "hybrid": lambda a: QwenVL(a, "hybrid"),
    "header": lambda a: QwenVL(a, "header"),
}


# ---------------------------------------------------------------------------
# Sum check: item prices minus discounts should equal the total
# ---------------------------------------------------------------------------

def header_check(text):
    """Check the date/time format (DD/MM/YYYY, HH:MM) and that store/address are present."""
    from datetime import datetime
    try:
        d = json.loads(text)
    except json.JSONDecodeError:
        return {"ok": None, "msg": "invalid JSON"}
    problems = []
    try:
        datetime.strptime(f"{d.get('date')} {d.get('time')}", "%d/%m/%Y %H:%M")
    except (TypeError, ValueError):
        problems.append(f"bad date/time {d.get('date')!r} {d.get('time')!r}")
    for k in ("store_name", "address"):
        if not d.get(k):
            problems.append(f"missing {k}")
    if problems:
        return {"ok": False, "msg": "; ".join(problems)}
    return {"ok": True, "msg": f"{d['store_name']} · {d['address']} · {d['date']} {d['time']}"}


def ean13_ok(code):
    """True if a 13-digit code has a valid EAN-13 check digit."""
    d = [int(c) for c in code]
    return (10 - sum(x * (3 if i % 2 else 1) for i, x in enumerate(d[:12])) % 10) % 10 == d[12]


def code_check(text):
    """Validate item codes: 13-digit codes must pass the EAN-13 checksum."""
    try:
        items = json.loads(text).get("items") or []
    except (json.JSONDecodeError, AttributeError):
        return {"ok": None, "msg": "invalid JSON"}
    codes = [str(i.get("code") or "").strip() for i in items]
    missing = sum(1 for c in codes if not c)
    ean = [c for c in codes if len(c) == 13 and c.isdigit()]
    bad = [c for c in ean if not ean13_ok(c)]
    msg = f"{len(ean)} barcodes, {len(bad)} bad checksum, {missing} missing"
    if bad:
        msg += " (" + ", ".join(bad) + ")"
    return {"ok": not bad, "msg": msg}


def sum_check(text, tol=0.05):
    """Return {"ok": bool|None, "msg": str} for a JSON receipt."""
    try:
        d = json.loads(text)
        items_sum = sum(float(i.get("price") or 0) for i in d.get("items") or [])
        disc = sum(abs(float(x.get("amount") or 0)) for x in d.get("discounts") or [])
        total = d.get("total")
    except (json.JSONDecodeError, TypeError, ValueError, AttributeError):
        return {"ok": None, "msg": "invalid JSON"}
    if total is None:
        return {"ok": None, "msg": "no total"}
    total = float(total)
    net = items_sum - disc
    # Some receipts print item prices already net of discount, so accept either.
    if abs(net - total) <= tol or abs(items_sum - total) <= tol:
        return {"ok": True, "msg": f"items {items_sum:.2f} − discounts {disc:.2f} = total {total:.2f}"}
    return {"ok": False, "msg": f"items {items_sum:.2f} − discounts {disc:.2f} = {net:.2f} ≠ total {total:.2f}"}


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def write_report(out_dir, receipts, backend_names, results, timings, checks, hchecks, cchecks):
    def header(b):
        h = f"{html.escape(b)}<br><small>{timings[b]['avg_s']:.1f}s/receipt"
        if b in checks:
            n_ok = sum(1 for c in checks[b].values() if c["ok"])
            h += f" · sum check {n_ok}/{len(checks[b])}"
        return h + "</small>"

    def badge(b, name):
        return "".join(one_badge(x.get(b, {}).get(name)) for x in (hchecks, checks, cchecks))

    def one_badge(c):
        if not c:
            return ""
        cls = {True: "ok", False: "bad", None: "warn"}[c["ok"]]
        icon = {True: "✓", False: "✗", None: "?"}[c["ok"]]
        return f'<div class="badge {cls}">{icon} {html.escape(c["msg"])}</div>'

    cols = "".join(f"<th>{header(b)}</th>" for b in backend_names)
    rows = []
    for name, pages in receipts.items():
        imgs = "".join(f'<a href="pages/{p.name}"><img src="pages/{p.name}"></a>' for p in pages)
        cells = "".join(
            f'<td>{badge(b, name)}<pre dir="auto">{html.escape(results[b].get(name, ""))}</pre></td>'
            for b in backend_names
        )
        rows.append(f'<tr><td class="img"><b>{html.escape(name)}</b> ({len(pages)} p.)<br>{imgs}</td>{cells}</tr>')
    doc = f"""<!DOCTYPE html>
<html lang="he"><head><meta charset="utf-8"><title>OCR comparison</title>
<style>
 body {{ font-family: system-ui, sans-serif; margin: 1rem; }}
 table {{ border-collapse: collapse; width: 100%; table-layout: fixed; }}
 th, td {{ border: 1px solid #ccc; vertical-align: top; padding: .5rem; }}
 th {{ background: #f4f4f4; position: sticky; top: 0; }}
 td.img {{ width: 22%; }}
 td.img img {{ width: 100%; display: block; margin-top: .25rem; }}
 pre {{ white-space: pre-wrap; font-size: 13px; margin: 0; unicode-bidi: plaintext; }}
 .badge {{ font-size: 12px; padding: .25rem .4rem; border-radius: 4px; margin-bottom: .4rem; }}
 .ok {{ background: #e3f6e8; color: #145c2c; }}
 .bad {{ background: #fde8e8; color: #8a1c1c; }}
 .warn {{ background: #fff4d6; color: #6b4e00; }}
</style></head><body>
<h1>OCR comparison ({len(receipts)} receipts)</h1>
<table><tr><th>Receipt</th>{cols}</tr>
{''.join(rows)}
</table></body></html>"""
    (out_dir / "report.html").write_text(doc, encoding="utf-8")


# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("inputs", nargs="+", help="PDF files and/or directories of PDFs")
    ap.add_argument("--backends", nargs="+", choices=list(BACKENDS),
                    default=["header", "paddle-he", "qwen-json", "hybrid"])
    ap.add_argument("--out", default="ocr_results")
    ap.add_argument("--dpi", type=int, default=200)
    ap.add_argument("--qwen-model", default="Qwen/Qwen3-VL-8B-Instruct")
    ap.add_argument("--max-pixels", type=int, default=3000 * 3000,
                    help="Max pixels per image fed to Qwen; stitched multi-page receipts "
                         "are scaled down above this (0 = processor default)")
    ap.add_argument("--no-stitch", action="store_true",
                    help="Send a multi-page receipt as separate page images instead of "
                         "one stitched tall image")
    ap.add_argument("--max-new-tokens", type=int, default=4096)
    ap.add_argument("--no-lookup", action="store_true",
                    help="Skip fixing item names from the chains' public price files")
    args = ap.parse_args()

    out_dir = Path(args.out)
    receipts = render_receipts(collect_pdfs(args.inputs), out_dir / "pages", args.dpi)

    results, timings, checks, hchecks, cchecks = {}, {}, {}, {}, {}
    for bname in args.backends:
        print(f"\n=== {bname} ===")
        t0 = time.time()
        backend = BACKENDS[bname](args)
        load_s = time.time() - t0
        bdir = out_dir / bname
        bdir.mkdir(parents=True, exist_ok=True)
        results[bname], per_receipt = {}, []
        for name, pages in receipts.items():
            t = time.time()
            try:
                text = backend.run(pages)
            except Exception as e:  # keep going; record the failure in the report
                text = f"[ERROR] {type(e).__name__}: {e}"
            per_receipt.append(time.time() - t)
            results[bname][name] = text
            (bdir / f"{name}.{backend.ext}").write_text(text, encoding="utf-8")
            msg = f"  {name}: {per_receipt[-1]:.1f}s, {len(text)} chars"
            if backend.ext == "json":
                hc = header_check(text)
                hchecks.setdefault(bname, {})[name] = hc
                if bname != "header":  # header mode has no items/total
                    c, cc = sum_check(text), code_check(text)
                    checks.setdefault(bname, {})[name] = c
                    cchecks.setdefault(bname, {})[name] = cc
                    msg += f"  [sum {'OK' if c['ok'] else 'CHECK'}: {c['msg']}]"
                    msg += f"  [codes {'OK' if cc['ok'] else 'CHECK'}: {cc['msg']}]"
                msg += f"  [header {'OK' if hc['ok'] else 'CHECK'}: {hc['msg']}]"
            print(msg)
        timings[bname] = {"load_s": round(load_s, 1),
                          "avg_s": sum(per_receipt) / len(per_receipt),
                          "total_s": round(sum(per_receipt), 1)}

    (out_dir / "timings.json").write_text(json.dumps(timings, indent=2), encoding="utf-8")
    (out_dir / "checks.json").write_text(
        json.dumps({"sum": checks, "header": hchecks, "codes": cchecks}, indent=2, ensure_ascii=False), encoding="utf-8")
    write_report(out_dir, receipts, args.backends, results, timings, checks, hchecks, cchecks)
    item_backends = [b for b in ("hybrid", "qwen-json") if b in args.backends]
    if item_backends and not args.no_lookup:
        print("\n=== barcode lookup ===")
        from barcode_lookup import finalize
        finalize(out_dir, tuple(item_backends))
    print(f"\nDone. Open {out_dir / 'report.html'}; final receipts in {out_dir / 'final'}/")


if __name__ == "__main__":
    main()
