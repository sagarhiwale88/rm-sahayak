"""
Step 4: turn the official rate-card pages into structured rate tables for the internal Rate Card API.

Input : knowledge_base/bob/pages/interest_rate_and_service_charges_*.md  (made by process_saved_pages.py)
Output: knowledge_base/bob/rate_cards.json  (reviewable, committed)
        Firestore collection "rate_cards" (one document per table) when run with --load

Each table becomes one record:
    id, category, page_title, caption (the line above the table), section (nearest heading),
    effective_date (w.e.f. date from the caption or the nearest heading above), columns, rows
    (list of {column: value}), notes (footnotes under the table), source_url, version.

Run:
    .venv/Scripts/python etl/build_rate_cards.py           # write rate_cards.json only
    .venv/Scripts/python etl/build_rate_cards.py --load    # also (re)load Firestore
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
PAGES = ROOT / "knowledge_base" / "bob" / "pages"
OUT = ROOT / "knowledge_base" / "bob" / "rate_cards.json"
load_dotenv(ROOT / "backend" / ".env")

CATEGORY = {  # page file stem suffix -> category shown in the API
    "deposits_interest_rates_fixed_deposits_callable_and_non_callable_upto_ten_crores": "term_deposits",
    "deposits_interest_rates_fixed_deposits_callable_and_non_callable_above_ten_crores": "bulk_term_deposits",
    "deposits_interest_rates_bob_earth_green_term_deposits_callable_and_non_callable_upto_ten_crores": "green_deposits",
    "deposits_interest_rates_fixed_deposits_tax_saving": "tax_saving_fd",
    "deposits_interest_rates_foreign_currency_non_resident_bank_deposits": "fcnr_deposits",
    "deposits_interest_rates_savings_bank_deposits": "savings_account",
    "retail_loans_interest_rates": "retail_loans",
    "msme_loans_interest_rates": "msme_loans",
    "priority_sector_loans_interest_rates": "priority_sector_loans",
    "service_charges": "service_charges",
    "retail_loans_interest_rates_mclr_historical_data": "history_mclr",
    "retail_loans_interest_rates_brllr_historical_data": "history_brllr",
    "retail_loans_interest_rates_base_rate_historical_data": "history_base_rate",
    "retail_loans_interest_rates_bplr_historical_data": "history_bplr",
}
WEF = re.compile(r"w\.?\s?e\.?\s?f\.?\s*(?:from\s*)?(\d{1,2}(?:st|nd|rd|th)?[\s.\-/]+(?:\d{1,2}|[A-Za-z]+)[\s.\-/,]+\d{2,4})", re.I)
SEP = re.compile(r"^\|[\s:|-]+\|$")


def clean(s: str) -> str:
    s = s.replace("\\*", "*").replace("\\$", "$").replace("**", "").replace("\xa0", " ")
    return re.sub(r"\s+", " ", s).strip()


def cells(line: str) -> list[str]:
    return [clean(c) for c in line.strip().strip("|").split("|")]


def parse_meta(text: str) -> tuple[dict, list[str]]:
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    meta = {}
    for ln in (m.group(1).splitlines() if m else []):
        k, _, v = ln.partition(":")
        meta[k.strip()] = v.strip().strip('"')
    return meta, text[m.end():].splitlines() if m else text.splitlines()


def build_header(head: list[str], body: list[list[str]]) -> tuple[list[str], list[list[str]]]:
    """Two-level headers ("₹3-5 Cr | | | ₹5-10 Cr ...") followed by a "TENOR | ..." row: combine them."""
    empty = sum(1 for h in head if not h)
    if body and empty >= max(1, len(head) * 0.3) and sum(1 for c in body[0] if c) >= len(body[0]) * 0.7:
        group, combined = "", []
        for i, sub in enumerate(body[0]):
            group = head[i] if i < len(head) and head[i] else group
            combined.append(f"{group} | {sub}".strip(" |") if group and group != sub else sub)
        head, body = combined, body[1:]
    seen, out = {}, []
    for i, h in enumerate(head):
        h = h or ("Item" if i == 0 else f"Column {i + 1}")
        seen[h] = seen.get(h, 0) + 1
        out.append(h if seen[h] == 1 else f"{h} ({seen[h]})")
    return out, body


def fill_rows(columns: list[str], body: list[list[str]]) -> list[dict]:
    """Merged cells lose leading columns in Markdown: borrow them from the row above."""
    rows, prev = [], []
    for r in body:
        r = [c for c in r]
        if len(r) < len(columns) and prev:
            r = prev[: len(columns) - len(r)] + r
        r = (r + [""] * len(columns))[: len(columns)]
        if not any(r):
            continue
        # the site's mobile layout repeats the column name inside each cell ("ConditionsNew Car")
        r = [v[len(c):].strip(" :-") if c and v.lower().startswith(c.lower()) and len(v) > len(c) else v
             for c, v in zip(columns, r)]
        rows.append({c: v for c, v in zip(columns, r)})
        prev = r
    return rows


def tables_in(meta: dict, lines: list[str], category: str) -> list[dict]:
    out, i, n = [], 0, 0
    while i < len(lines):
        if not (lines[i].strip().startswith("|") and i + 1 < len(lines) and SEP.match(lines[i + 1].strip())):
            i += 1
            continue
        j = i + 2
        while j < len(lines) and lines[j].strip().startswith("|"):
            j += 1
        head = cells(lines[i])
        body = [cells(ln) for ln in lines[i + 2:j]]
        # caption: nearest non-empty text line above; section: nearest heading/bold line above
        above = [clean(lines[k]).lstrip("*#+ ").strip() for k in range(i - 1, max(i - 60, -1), -1)]
        # caption: the paragraph just above the table (it may wrap over several lines)
        cap_lines, started = [], False
        for k in range(i - 1, max(i - 12, -1), -1):
            t = lines[k].strip()
            if re.fullmatch(r"[-*_ ]{3,}", t):  # horizontal rules are not captions
                t = ""
            if not t or t.startswith("|"):
                if started:
                    break
                continue
            started = True
            cap_lines.insert(0, clean(t).lstrip("*#+ ").strip())
            if re.match(r"(\* |#{2,6} |\*\*)", t):  # start of a bullet/heading: paragraph begins here
                break
        caption = " ".join(cap_lines)[:300]
        section = next((clean(lines[k]).strip("#* ").strip() for k in range(i - 1, max(i - 80, -1), -1)
                        if re.match(r"\s*(#{2,6} |\*\*[^*].*\*\*\s*$)", lines[k])), "")[:200]
        wef = next((m.group(1) for a in above[:60] for m in [WEF.search(a)] if m), "")
        if not wef:  # the table header itself may carry the date ("MCLR in (%) w.e.f 12.11.2026")
            m = WEF.search(" ".join(head))
            wef = m.group(1) if m else ""
        notes = []
        for k in range(j, min(j + 25, len(lines))):
            t = clean(lines[k]).lstrip("*+ ").strip()
            if lines[k].strip().startswith("|") or re.match(r"\s*#{2,6} ", lines[k]):
                break
            if t and (t.lower().startswith(("note", "(", "*", "#", "$", "rate of interest", "roi")) or notes):
                notes.append(t)
            if sum(len(x) for x in notes) > 700:
                break
        columns, body = build_header(head, body)
        rows = fill_rows(columns, body)
        keep = [c for c in columns if any(r.get(c) for r in rows)]  # drop columns empty in every row
        columns, rows = keep, [{c: r[c] for c in keep} for r in rows]
        if rows and len(columns) >= 2:
            n += 1
            out.append({
                "id": f"{category}-{n:02d}",
                "category": category,
                "page_title": meta.get("title", ""),
                "section": section,
                "caption": caption,
                "effective_date": wef.strip(" ,"),
                "columns": columns,
                "rows": rows,
                "notes": " ".join(notes)[:800],
                "source_url": meta.get("source_url", ""),
                "version": 1,
            })
        i = j
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--load", action="store_true", help="also write the tables to Firestore (rate_cards)")
    args = ap.parse_args()

    tables = []
    for stem, category in CATEGORY.items():
        p = PAGES / f"interest_rate_and_service_charges_{stem}.md"
        if not p.exists():
            print(f"missing page: {p.name}")
            continue
        meta, lines = parse_meta(p.read_text(encoding="utf-8"))
        found = tables_in(meta, lines, category)
        tables.extend(found)
        print(f"{category:22} {len(found):3} tables")
    OUT.write_text(json.dumps({"built_on": dt.date.today().isoformat(), "tables": tables},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{len(tables)} tables -> {OUT}")

    if args.load:
        from google.cloud import firestore
        db = firestore.Client(project=os.environ["GOOGLE_CLOUD_PROJECT"])
        col = db.collection("rate_cards")
        old = [d.reference for d in col.stream()]
        batch, count = db.batch(), 0
        for ref in old:
            batch.delete(ref)
            count += 1
            if count % 400 == 0:
                batch.commit(); batch = db.batch()
        now = dt.datetime.now().isoformat(timespec="seconds")
        for t in tables:
            batch.set(col.document(t["id"]), {**t, "updated_at": now, "updated_by": "etl"})
            count += 1
            if count % 400 == 0:
                batch.commit(); batch = db.batch()
        batch.commit()
        print(f"Firestore: replaced {len(old)} with {len(tables)} rate tables")


if __name__ == "__main__":
    sys.exit(main())
