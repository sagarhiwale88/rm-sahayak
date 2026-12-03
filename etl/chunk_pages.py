"""
Step 2: split the cleaned Markdown pages into retrieval chunks for the RAG index.

Rules:
- Split on headings first, so a chunk stays within one product section.
- Target ~1,000 characters per chunk with ~150 characters of overlap.
- Never split a Markdown table (rate tables stay whole).
- Each chunk starts with "Bank > Page title > Section" so it makes sense on its own.
- Every chunk keeps its source URL and fetch date, so answers can cite "as per BoB website, <date>".

Run:
    .venv/Scripts/python etl/chunk_pages.py
Output: knowledge_base/bob/chunks.jsonl   (one JSON object per line)
"""
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PAGES = ROOT / "knowledge_base" / "bob" / "pages"
OUT = ROOT / "knowledge_base" / "bob" / "chunks.jsonl"

TARGET = 1000
OVERLAP = 150


def parse_page(text: str) -> tuple[dict, str]:
    meta, body = {}, text
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    if m:
        for line in m.group(1).splitlines():
            k, _, v = line.partition(":")
            meta[k.strip()] = v.strip().strip('"')
        body = text[m.end():]
    return meta, body


def blocks(section: str) -> list[str]:
    """Paragraph-level blocks; consecutive table rows are kept together as one block."""
    out, buf, in_table = [], [], False
    for line in section.splitlines():
        is_row = line.strip().startswith("|")
        if is_row != in_table and buf:
            out.append("\n".join(buf).strip())
            buf = []
        in_table = is_row
        if not line.strip() and not in_table:
            if buf:
                out.append("\n".join(buf).strip())
                buf = []
            continue
        buf.append(line)
    if buf:
        out.append("\n".join(buf).strip())
    return [b for b in out if b]


def split_table(block: str, limit: int = 1500) -> list[str]:
    """Split a long Markdown table into row groups, repeating the header row in each part."""
    rows = [r.strip() for r in block.splitlines() if r.strip()]
    if len(block) <= limit or len(rows) < 4:
        return [block]
    has_header = len(rows) > 1 and re.match(r"^\|[\s:|-]+\|$", rows[1])
    header = rows[:2] if has_header else []
    body = rows[2:] if has_header else rows
    parts, cur = [], []
    for r in body:
        if cur and len("\n".join(header + cur + [r])) > limit:
            parts.append("\n".join(header + cur))
            cur = []
        cur.append(r[:limit])  # guard against a single giant cell
    if cur:
        parts.append("\n".join(header + cur))
    return parts


def table_as_sentences(table: str, caption: str) -> list[str]:
    """Turn each table row into a sentence ("1 year: General Public 6.25; Sr. Citizen 6.75").

    Number-heavy tables match spoken questions poorly in vector search; row sentences fix that.
    Returns groups of sentences (~TARGET chars each), each starting with the table caption.
    """
    rows = [r.strip() for r in table.splitlines() if r.strip().startswith("|")]
    if len(rows) < 3 or not re.match(r"^\|[\s:|-]+\|$", rows[1]):
        return []
    cells = lambda r: [c.replace("\\*", "*").strip() for c in r.strip("|").split("|")]  # noqa: E731
    header = cells(rows[0])
    if len(header) < 2:
        return []
    cap = re.sub(r"\s+", " ", caption).strip()[:220]
    sentences = []
    for r in rows[2:]:
        c = cells(r)
        if not c or not c[0]:
            continue
        pairs = [f"{h}: {v}" for h, v in zip(header[1:], c[1:]) if h and v]
        if pairs:
            sentences.append(f"{c[0]} — " + "; ".join(pairs) + ".")
    groups, cur = [], ""
    for s in sentences:
        if cur and len(cur) + len(s) > TARGET:
            groups.append(cur)
            cur = ""
        cur = f"{cur}\n{s}" if cur else s
    if cur:
        groups.append(cur)
    head = f"Rates as sentences ({cap})" if cap else "Rates as sentences"
    return [f"{head}:\n{g}" for g in groups]


def sections(body: str) -> list[tuple[str, str]]:
    parts, heading, buf = [], "", []
    for line in body.splitlines():
        if re.match(r"#{1,4} ", line):
            if buf:
                parts.append((heading, "\n".join(buf)))
            heading, buf = line.lstrip("#").strip(), []
        else:
            buf.append(line)
    if buf:
        parts.append((heading, "\n".join(buf)))
    return parts


def chunk_page(meta: dict, body: str) -> list[dict]:
    title = re.sub(r"\s*\|\s*Bank of Baroda\s*$", "", meta.get("title", ""))
    chunks = []
    for heading, text in sections(body):
        prefix = f"Bank of Baroda > {title}" + (f" > {heading}" if heading else "")
        cur = ""
        caption = ""  # the short line just above a table, e.g. "Domestic Term Deposits ... (w.e.f 12-11-2026)"

        def add(piece: str):
            nonlocal cur
            if cur and len(cur) + len(piece) > TARGET:
                chunks.append((prefix, cur))
                tail = cur[-OVERLAP:] if not cur.lstrip().startswith("|") else ""
                cur = (tail + "\n" if tail else "") + piece
            else:
                cur = f"{cur}\n\n{piece}" if cur else piece

        for b in blocks(text):
            if b.lstrip().startswith("|"):
                for sent_chunk in table_as_sentences(b, caption):
                    chunks.append((prefix, sent_chunk))
                parts = split_table(b)
                if len(parts) > 1:
                    # Each part of a split table becomes its own chunk and repeats the table caption,
                    # so rows like "1 year" keep their context and effective date.
                    if cur.strip() and cur.strip() != caption.strip():
                        chunks.append((prefix, cur))
                    cur = ""
                    for part in parts:
                        chunks.append((prefix, f"{caption}\n{part}" if caption else part))
                else:
                    add(b)
                caption = ""
                continue
            caption = b if len(b) < 400 else ""
            if len(b) > TARGET * 2:  # very long paragraph: split on sentences
                sents, buf = re.split(r"(?<=[.;:])\s+", b), ""
                for s_ in sents:
                    if buf and len(buf) + len(s_) > TARGET:
                        add(buf)
                        buf = ""
                    buf = f"{buf} {s_}".strip()
                if buf:
                    add(buf)
            else:
                add(b)
        if cur.strip():
            chunks.append((prefix, cur))
    out = []
    for i, (prefix, text) in enumerate(chunks):
        content = f"{prefix}\n\n{text.strip()}"
        if len(text.strip()) < 40:
            continue
        cid = hashlib.sha1(f"{meta.get('source_url')}#{i}".encode()).hexdigest()[:16]
        out.append({
            "id": cid,
            "text": content,
            "source_url": meta.get("source_url", ""),
            "title": title,
            "section": prefix.split(" > ")[-1],
            "category": meta.get("category", ""),
            # Official rate-card pages win when product pages show older rates (seen on the live site).
            "doc_type": ("official_rate_card" if meta.get("category") == "interest-rate-and-service-charges"
                         else "faq" if meta.get("category") == "faqs" else "product_page"),
            "bank": meta.get("bank", "Bank of Baroda"),
            "fetched_on": meta.get("fetched_on", ""),
        })
    return out


def _body(c: dict) -> str:
    return c["text"].split("\n\n", 1)[-1].strip()


def is_navigation(body: str) -> bool:
    """Menus and tab lists ("* Benefits * Features * Eligibility ..."): short bullet lines, no figures."""
    lines = [ln.strip() for ln in body.splitlines() if ln.strip() and ln.strip() != "---"]
    if not lines:
        return True
    short = [ln for ln in lines if ln.startswith(("* ", "- ")) and len(ln) < 45 and not re.search(r"\d", ln)]
    return len(short) / len(lines) >= 0.7


SITEWIDE_REPEAT = 10  # the same text on this many pages is a site-wide banner, not product content


def main():
    files = sorted(PAGES.glob("*.md"))
    chunks = []
    for p in files:
        meta, body = parse_page(p.read_text(encoding="utf-8"))
        chunks.extend(chunk_page(meta, body))
    pages_per_body: dict[str, set] = {}
    for c in chunks:
        pages_per_body.setdefault(_body(c), set()).add(c["source_url"])
    kept = [c for c in chunks
            if not is_navigation(_body(c)) and len(pages_per_body[_body(c)]) < SITEWIDE_REPEAT]
    with OUT.open("w", encoding="utf-8") as f:
        for c in kept:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
    print(f"{len(files)} pages -> {len(chunks)} chunks, {len(chunks) - len(kept)} menu/banner chunks dropped "
          f"-> {len(kept)} chunks -> {OUT}")


if __name__ == "__main__":
    main()
