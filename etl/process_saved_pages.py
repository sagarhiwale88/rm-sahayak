"""
Step 1 (manual route): turn Bank of Baroda pages YOU saved from your browser into clean Markdown.

How to save a page: open it in Chrome/Edge -> Ctrl+S -> "Webpage, HTML only" ->
save into  knowledge_base/bob/saved_html/

Then run:
    .venv/Scripts/python etl/process_saved_pages.py

Output: knowledge_base/bob/pages/<page>.md  (main content only, rate tables kept,
with source URL, title, category and date in a header block).
"""
import datetime as dt
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

from bs4 import BeautifulSoup
from markdownify import markdownify

ROOT = Path(__file__).resolve().parent.parent
IN_DIR = ROOT / "knowledge_base" / "bob" / "saved_html"
OUT_DIR = ROOT / "knowledge_base" / "bob" / "pages"

BOILERPLATE_LINES = {
    "know more", "apply online", "apply now", "read more", "read less", "view more",
    "track loan status", "calculate", "check eligibility", ">", "click here", "share",
}


def source_url(html: str, soup: BeautifulSoup) -> str:
    m = re.search(r"saved from url=\(\d+\)(\S+)", html[:2000])  # Chrome/Edge "saved from" comment
    if m:
        return m.group(1).strip(" -->")
    for sel, attr in (('link[rel="canonical"]', "href"), ('meta[property="og:url"]', "content")):
        tag = soup.select_one(sel)
        if tag and tag.get(attr):
            return tag[attr]
    return ""


def extract(html: str) -> tuple[str, str, str]:
    """Return (url, title, markdown) for the page's main content."""
    soup = BeautifulSoup(html, "html.parser")
    url = source_url(html, soup)
    title = soup.title.get_text(strip=True) if soup.title else ""
    for t in soup(["script", "style", "noscript", "svg", "iframe", "form", "input", "button", "img", "select"]):
        t.decompose()
    main = soup.find(id="content") or soup.find("main") or soup.body
    for el in main.select('[class*="calculator"], [class*="popup"], [class*="videos-tab"], [class*="articles-tab"], [class*="breadcrumb"]'):
        el.decompose()
    md = markdownify(str(main), heading_style="ATX", strip=["a"])
    lines = [ln.rstrip() for ln in md.splitlines() if ln.strip().lower() not in BOILERPLATE_LINES]
    md = "\n".join(lines)
    # Site-wide blocks repeated on every page: drop them so they don't pollute search results.
    # 1) "Need Assistance?" contact box (FAQs that follow it are kept).
    md = re.sub(r"(?s)#+ Need Assistance\?.*?(?=\n#+\s|\nFrequently Asked|\Z)", "", md)
    # 2) "Related Products" list (just product names) and the blog links at the very end.
    md = re.split(r"\n#*\s*Related Products\s*\n", md)[0]
    md = re.sub(r"(?s)\n(Blogs|Banking Mantra)\s*\n\s*\* Articles\s*\n\s*\* Videos\s*$", "", md.rstrip())
    md = re.sub(r"\n#+\s*\n", "\n", md)  # empty headings
    md = re.sub(r"\n{3,}", "\n\n", md).strip()
    return url, title, md


def slug_for(url: str, fallback: str) -> str:
    path = urlparse(url).path.strip("/") if url else fallback
    return re.sub(r"[^a-zA-Z0-9]+", "_", path or fallback)[:150]


def main():
    files = sorted(list(IN_DIR.glob("*.htm")) + list(IN_DIR.glob("*.html")))
    if not files:
        sys.exit(f"No saved pages found in {IN_DIR}. Save pages there first (Ctrl+S, 'Webpage, HTML only').")
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    ok = 0
    for f in files:
        html = f.read_text(encoding="utf-8", errors="ignore")
        if "captcha" in html.lower()[:5000] and len(html) < 20000:
            print(f"skip (CAPTCHA page, re-save it after the page loads): {f.name}")
            continue
        url, title, md = extract(html)
        if len(md) < 200:
            print(f"skip (no main content found): {f.name}")
            continue
        category = urlparse(url).path.strip("/").split("/")[0] if url else "unknown"
        saved_on = dt.date.fromtimestamp(f.stat().st_mtime).isoformat()
        header = (
            "---\n"
            f"source_url: {url}\n"
            f"title: \"{title.replace(chr(34), '')}\"\n"
            f"category: {category}\n"
            "bank: Bank of Baroda\n"
            f"fetched_on: {saved_on}\n"
            "---\n\n"
        )
        out = OUT_DIR / f"{slug_for(url, f.stem)}.md"
        out.write_text(header + md + "\n", encoding="utf-8")
        ok += 1
        print(f"ok  {f.name} -> {out.name} ({len(md):,} chars)")
    print(f"done: {ok}/{len(files)} pages converted into {OUT_DIR}")


if __name__ == "__main__":
    main()
