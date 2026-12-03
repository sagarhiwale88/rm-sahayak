"""
Step 2b: write knowledge_base/bob/sources.csv, the single list of every source page and its status.

One row per page URL: site section, the saved HTML file, the Markdown page made from it, how many
RAG chunks it produced, the date it was saved, and a status:
    indexed      -> in chunks.jsonl (and the RAG corpus after build_rag_index.py)
    no_content   -> saved, but the page has no usable text (link lists, calculators)
    not_saved    -> on our wanted list but not yet saved from the browser (kept from the previous run)

Run after process_saved_pages.py and chunk_pages.py:
    .venv/Scripts/python etl/build_manifest.py
"""
import csv
import datetime as dt
import json
import re
import sys
from collections import Counter
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent))
from process_saved_pages import slug_for, source_url  # noqa: E402

from bs4 import BeautifulSoup  # noqa: E402

KB = Path(__file__).resolve().parent.parent / "knowledge_base" / "bob"
OUT = KB / "sources.csv"
FIELDS = ["url", "section", "status", "html_file", "page_file", "chunks", "saved_on"]


def norm(u: str) -> str:
    return u.strip().rstrip("/").replace("http://", "https://").replace("://www.", "://")


def main():
    previous = {}
    if OUT.exists():
        with OUT.open(encoding="utf-8") as f:
            previous = {r["url"]: r for r in csv.DictReader(f)}

    chunks = Counter(norm(json.loads(ln)["source_url"])
                     for ln in (KB / "chunks.jsonl").read_text(encoding="utf-8").splitlines())
    rows = {}
    for f in sorted((KB / "saved_html").glob("*.htm*")):
        html = f.read_text(encoding="utf-8", errors="ignore")
        url = norm(source_url(html, BeautifulSoup(html[:200_000], "html.parser")))
        page = KB / "pages" / f"{slug_for(url, f.stem)}.md"
        rows[url] = {
            "url": url,
            "section": urlparse(url).path.strip("/").split("/")[0],
            "status": "indexed" if chunks.get(url) else "no_content",
            "html_file": f.name,
            "page_file": page.name if page.exists() else "",
            "chunks": chunks.get(url, 0),
            "saved_on": dt.date.fromtimestamp(f.stat().st_mtime).isoformat(),
        }
    for url, r in previous.items():  # pages still to save stay on the list until they are saved
        if url not in rows and r.get("status") == "not_saved":
            rows[url] = {**{k: "" for k in FIELDS}, **r, "chunks": 0}

    with OUT.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(sorted(rows.values(), key=lambda r: (r["section"], r["url"])))
    print(f"{len(rows)} sources -> {OUT}: {dict(Counter(r['status'] for r in rows.values()))}")


if __name__ == "__main__":
    main()
