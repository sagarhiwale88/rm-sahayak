"""
Step 1 of the knowledge-base pipeline: scrape Bank of Baroda's PUBLIC product pages.

STATUS (26 Nov 2026): the site's firewall shows a CAPTCHA to automated tools, so this
crawler stops at the first CAPTCHA page. Use etl/process_saved_pages.py with pages saved
from your browser instead. Keep this script for when the bank grants access (for example,
allowlisting the crawler or providing a data export).

- Reads the official sitemap and keeps only product / rate / FAQ sections.
- Respects robots.txt (it disallows PDFs and some folders; we skip those).
- Polite crawling: one request at a time, with a delay between requests.
- Saves each page as clean Markdown (tables preserved) with source metadata.
- Re-running skips pages already saved (use --refresh to re-download all).

Usage:
    .venv/Scripts/python etl/scrape_bob.py              # full crawl (~10-15 min)
    .venv/Scripts/python etl/scrape_bob.py --limit 20   # quick test
"""
import argparse
import csv
import datetime as dt
import re
import sys
import time
import urllib.robotparser
from pathlib import Path
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from markdownify import markdownify

BASE = "https://bankofbaroda.bank.in"
SITEMAP = f"{BASE}/sitemap.xml"
ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "knowledge_base" / "bob" / "pages"
MANIFEST = ROOT / "knowledge_base" / "bob" / "scrape_log.csv"  # crawl log only; sources.csv is the master list

# Top-level site sections that hold product / rate / service information.
INCLUDE_SECTIONS = {
    "loans", "accounts", "personal-banking", "business-banking", "nri-banking",
    "insurance", "investments", "digital-products", "interest-rate-and-service-charges",
    "faqs", "premium-banking", "start-up-banking", "customer-support", "about-us",
    "calculators", "other-links",
}
# Optional: ~1,000 blog articles. Off by default (noisy); enable with --with-articles.
ARTICLE_SECTION = "banking-mantra"

HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; RMSahayakPrototype/0.1; hackathon research)"}
DELAY_SECONDS = 1.0

BOILERPLATE_LINES = {
    "know more", "apply online", "apply now", "read more", "read less", "view more",
    "track loan status", "calculate", "check eligibility", ">", "click here", "share",
}


def load_robots() -> urllib.robotparser.RobotFileParser:
    rp = urllib.robotparser.RobotFileParser()
    rp.set_url(f"{BASE}/robots.txt")
    rp.read()
    return rp


def allowed(url: str, rp) -> bool:
    path = urlparse(url).path.lower()
    if path.endswith(".pdf"):  # robots.txt: Disallow: /*.pdf$
        return False
    return rp.can_fetch(HEADERS["User-Agent"], url)


def sitemap_urls(with_articles: bool) -> list[str]:
    xml = requests.get(SITEMAP, headers=HEADERS, timeout=60).text
    urls = re.findall(r"<loc>\s*([^<\s]+)\s*</loc>", xml)
    sections = INCLUDE_SECTIONS | ({ARTICLE_SECTION} if with_articles else set())
    keep = []
    for u in urls:
        parts = urlparse(u).path.strip("/").split("/")
        if parts and parts[0] in sections:
            keep.append(u)
    return sorted(set(keep))


def slug_for(url: str) -> str:
    path = urlparse(url).path.strip("/") or "home"
    return re.sub(r"[^a-zA-Z0-9]+", "_", path)[:150]


def extract(html: str) -> tuple[str, str]:
    """Return (title, markdown) of the page's main content."""
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else ""
    for t in soup(["script", "style", "noscript", "svg", "iframe", "form", "input", "button", "img"]):
        t.decompose()
    main = soup.find(id="content") or soup.find("main") or soup.body
    # Remove calculator widgets, popups and video/article carousels inside the content.
    for el in main.select('[class*="calculator"], [class*="popup"], [class*="videos-tab"], [class*="articles-tab"]'):
        el.decompose()
    md = markdownify(str(main), heading_style="ATX", strip=["a"])
    lines = []
    for line in md.splitlines():
        s = line.strip()
        if s.lower() in BOILERPLATE_LINES:
            continue
        lines.append(line.rstrip())
    md = "\n".join(lines)
    md = re.sub(r"\n{3,}", "\n\n", md).strip()
    return title, md


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="only fetch the first N pages (testing)")
    ap.add_argument("--refresh", action="store_true", help="re-download pages already saved")
    ap.add_argument("--with-articles", action="store_true", help="also include blog articles")
    args = ap.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    rp = load_robots()
    urls = [u for u in sitemap_urls(args.with_articles) if allowed(u, rp)]
    if args.limit:
        urls = urls[: args.limit]
    print(f"{len(urls)} pages to process")

    rows = []
    session = requests.Session()
    session.headers.update(HEADERS)
    for i, url in enumerate(urls, 1):
        out = OUT_DIR / f"{slug_for(url)}.md"
        if out.exists() and not args.refresh:
            rows.append({"url": url, "file": out.name, "status": "cached"})
            continue
        try:
            r = session.get(url, timeout=45)
            if r.status_code != 200:
                rows.append({"url": url, "file": "", "status": f"http {r.status_code}"})
                print(f"[{i}/{len(urls)}] {r.status_code} {url}")
                time.sleep(DELAY_SECONDS)
                continue
            title, md = extract(r.text)
            if len(md) < 200:
                rows.append({"url": url, "file": "", "status": "too short"})
            else:
                category = urlparse(url).path.strip("/").split("/")[0]
                fetched = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
                header = (
                    "---\n"
                    f"source_url: {url}\n"
                    f"title: \"{title.replace(chr(34), '')}\"\n"
                    f"category: {category}\n"
                    f"bank: Bank of Baroda\n"
                    f"fetched_on: {fetched}\n"
                    "---\n\n"
                )
                out.write_text(header + md + "\n", encoding="utf-8")
                rows.append({"url": url, "file": out.name, "status": "ok"})
            print(f"[{i}/{len(urls)}] ok {url}")
        except Exception as e:  # keep going on network errors
            rows.append({"url": url, "file": "", "status": f"error {type(e).__name__}"})
            print(f"[{i}/{len(urls)}] ERROR {url}: {e}", file=sys.stderr)
        time.sleep(DELAY_SECONDS)

    with MANIFEST.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=["url", "file", "status"])
        w.writeheader()
        w.writerows(rows)
    ok = sum(r["status"] in ("ok", "cached") for r in rows)
    print(f"done: {ok} pages saved, manifest at {MANIFEST}")


if __name__ == "__main__":
    main()
