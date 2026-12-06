"""Internal Rate Card API: the bank's structured, versioned rate tables (mock of a core pricing system).

Data: Firestore collection "rate_cards" (one document per table, loaded by etl/build_rate_cards.py --load).
Falls back to knowledge_base/bob/rate_cards.json (read-only) if Firestore is not reachable.

Used by:
  - the agent tool get_rate_card (first stop for any rate / fee number)
  - the REST routes in main.py: GET /internal/rates..., PATCH /internal/rates/{id} (admin token)
Every change bumps the table's version and is logged in "rate_card_changes", so the agent quotes the
new figure on the very next question: this is what makes it a live system rather than scraped pages.
"""
import datetime as dt
import json
import logging
import os
import re
import threading
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")
log = logging.getLogger("rm-sahayak.rates")

COLLECTION, CHANGES = "rate_cards", "rate_card_changes"
LOCAL_JSON = Path(__file__).resolve().parents[2] / "knowledge_base" / "bob" / "rate_cards.json"
CACHE_TTL_S = 600  # Firestore is in Mumbai, the app in the US: re-reading 106 tables costs 1-2 s, so cache.
#                    An admin edit refreshes this instance at once; other instances within 10 minutes.

_lock = threading.Lock()
_cache: dict = {"at": 0.0, "tables": [], "store": ""}
_fs = None

# Spoken words -> words used in the rate tables
SYNONYMS = {
    "fd": "fixed deposit term deposits", "fixed deposit": "term deposits", "term deposit": "term deposits",
    "rd": "recurring deposit", "senior": "senior citizen sr", "super senior": "super senior",
    "home loan": "home housing", "housing": "home", "car": "car vehicle", "vehicle": "car two wheeler",
    "bike": "two wheeler", "scooter": "two wheeler", "personal loan": "personal", "education": "education",
    "gold": "gold", "savings": "savings sb", "sb": "savings", "nre": "nre", "nro": "nro", "fcnr": "fcnr",
    "tax": "tax saving", "green": "green earth", "mortgage": "mortgage property", "lap": "mortgage property",
    "processing fee": "processing charges", "charges": "charges service", "locker": "locker",
    "mclr": "mclr", "repo": "repo brllr", "brllr": "brllr", "msme": "msme micro small medium",
    "kisan": "kisan agriculture agri", "agri": "agriculture agri", "top up": "top up", "pension": "pensioner",
    "doctor": "doctors", "mudra": "mudra", "export": "export", "nri": "nri nre nro",
}
GENERIC = {"rate", "rates", "interest", "roi", "loan", "loans", "deposit", "deposits", "term", "fixed",
           "baroda", "bob", "bank", "the", "for", "of", "and", "what", "is", "our", "current", "latest", "kya",
           "hai", "ka", "ki", "per", "annum", "scheme", "account", "charges", "service", "citizen"}
QUALIFIERS = {"nre", "fcnr", "advantage", "green", "earth", "tax", "staff", "bulk", "msme", "export", "agri",
              "agriculture", "pensioner", "pensioners", "doctors", "rent", "future", "nri"}
MIN_SCORE = 4  # below this the match is a guess: return nothing so the agent uses search_bob_products
CATEGORY_HINTS = [
    (r"\b(fd|deposit|deposits|tenor|days|senior)\b", ("term_deposits", "tax_saving_fd", "green_deposits")),
    (r"\b(savings|sb)\b", ("savings_account",)),
    (r"\bfcnr\b", ("fcnr_deposits",)),
    (r"\b(loan|loans|emi|mclr|brllr|repo|lending)\b", ("retail_loans",)),
    (r"\b(msme|sme|business|corporate|export|cmr)\b", ("msme_loans", "priority_sector_loans")),
    (r"\b(agri|agriculture|kisan|priority|farmer)\b", ("priority_sector_loans",)),
    (r"\b(charge|charges|fee|fees|penal|locker|neft|rtgs|cheque|minimum balance)\b", ("service_charges",)),
    (r"\b(crore|crores|bulk)\b", ("bulk_term_deposits", "term_deposits")),
]


# ---------------------------------------------------------------- storage
def _client():
    global _fs
    if _fs is None:
        from google.cloud import firestore
        _fs = firestore.Client(project=os.environ["GOOGLE_CLOUD_PROJECT"])
    return _fs


def tables(force: bool = False) -> list[dict]:
    with _lock:
        if not force and _cache["tables"] and time.time() - _cache["at"] < CACHE_TTL_S:
            return _cache["tables"]
    try:
        rows = [d.to_dict() for d in _client().collection(COLLECTION).stream(timeout=10)]
        store = "Firestore"
        if not rows:
            raise RuntimeError("rate_cards collection is empty; run etl/build_rate_cards.py --load")
    except Exception as e:
        log.warning("rates: Firestore unavailable (%s); using %s", type(e).__name__, LOCAL_JSON.name)
        rows = json.loads(LOCAL_JSON.read_text(encoding="utf-8"))["tables"]
        store = "local file (read-only)"
    rows.sort(key=lambda t: t["id"])
    with _lock:
        _cache.update(at=time.time(), tables=rows, store=store)
    return rows


def store_label() -> str:
    tables()
    return _cache["store"]


def get_table(table_id: str) -> dict | None:
    return next((t for t in tables() if t["id"] == table_id), None)


def summaries() -> list[dict]:
    return [{k: t.get(k) for k in ("id", "category", "caption", "section", "effective_date", "version",
                                   "updated_at")} | {"rows": len(t["rows"])} for t in tables()]


# ---------------------------------------------------------------- search
def _words(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text.lower()))


def _expand(query: str) -> set[str]:
    q = query.lower()
    extra = " ".join(v for k, v in SYNONYMS.items() if re.search(rf"\b{re.escape(k)}\b", q))
    return _words(f"{q} {extra}")


def search(query: str, limit: int = 2) -> list[dict]:
    """Best-matching tables for a spoken product query, with rows narrowed to the product if possible."""
    words = _expand(query)
    specific = words - GENERIC
    hinted = {c for pat, cats in CATEGORY_HINTS if re.search(pat, query.lower()) for c in cats}
    wants_history = bool(re.search(r"histor|past|previous|trend", query.lower()))
    wants_bulk = bool(re.search(r"crore|bulk|\b[3-9]\s*cr", query.lower()))
    scored = []
    first_of_category = {}
    for t in tables():
        first_of_category.setdefault(t["category"], t["id"])
    for t in tables():
        if t["category"].startswith("history") and not wants_history:
            continue
        head = _words(f"{t['caption']} {t['section']} {t['page_title']}")
        cols = _words(" ".join(t["columns"]))
        best_row = max((len(specific & _words(" ".join(r.values()))) for r in t["rows"]), default=0)
        score = 3 * len(specific & head) + 2 * len(specific & cols) + 3 * best_row + 0.5 * len((words - specific) & head)
        score += 3 if t["category"] in hinted else (-3 if hinted else 0)
        score += 1 if first_of_category[t["category"]] == t["id"] else 0  # each page lists its main table first
        score += 0.5 if t.get("effective_date") else 0
        # variant tables (NRE, Advantage, Green, staff...) only when the RM asked for that variant
        variants = (QUALIFIERS & head) - words
        score -= min(4, 3 * len(variants))
        is_bulk = bool(re.search(r"3\.00 crores? (up )?to|crores? to|above (₹|rs\.?) ?10", t["caption"].lower()))
        if is_bulk:
            score += 4 if wants_bulk else -4
        if specific and not (best_row or specific & head):
            continue  # nothing product-specific matched (e.g. only "rate"/"deposit")
        if "service_charges" in hinted and len(specific) >= 2 and best_row < 2:
            continue  # a fee answer must name the product AND the fee in the same row, or RAG answers instead
        if score >= MIN_SCORE:
            scored.append((score, t))
    scored.sort(key=lambda x: -x[0])
    out = []
    for _, t in scored[:limit]:
        rows = t["rows"]
        if specific:
            hit = [r for r in rows if specific & _words(" ".join(r.values()))]
            if hit and len(hit) < len(rows):
                rows = hit
        out.append({**t, "rows": rows[:20], "rows_total": len(t["rows"])})
    return out


# ---------------------------------------------------------------- live updates
def update_cell(table_id: str, row: int, column: str, value: str, effective_date: str = "",
                changed_by: str = "admin") -> dict:
    """Change one rate and bump the table version; logged for audit."""
    from google.cloud import firestore
    db = _client()
    ref = db.collection(COLLECTION).document(table_id)

    @firestore.transactional
    def txn(tx):
        snap = ref.get(transaction=tx)
        if not snap.exists:
            raise KeyError(f"no table {table_id}")
        t = snap.to_dict()
        if column not in t["columns"]:
            raise KeyError(f"no column '{column}' in {table_id}; columns: {t['columns']}")
        if not 0 <= row < len(t["rows"]):
            raise KeyError(f"row must be 0..{len(t['rows']) - 1}")
        old = t["rows"][row].get(column, "")
        t["rows"][row][column] = value
        now = dt.datetime.now().isoformat(timespec="seconds")
        upd = {"rows": t["rows"], "version": int(t.get("version", 1)) + 1, "updated_at": now,
               "updated_by": changed_by}
        if effective_date:
            upd["effective_date"] = effective_date
        tx.update(ref, upd)
        tx.set(db.collection(CHANGES).document(), {
            "table_id": table_id, "row": row, "row_label": next(iter(t["rows"][row].values()), ""),
            "column": column, "old": old, "new": value, "version": upd["version"], "at": now, "by": changed_by})
        return {"table_id": table_id, "row": row, "column": column, "old": old, "new": value,
                "version": upd["version"], "updated_at": now}

    result = txn(db.transaction())
    tables(force=True)  # this instance answers with the new figure immediately
    return result


def history(table_id: str, limit: int = 20) -> list[dict]:
    q = _client().collection(CHANGES).where("table_id", "==", table_id).limit(limit)
    return sorted((d.to_dict() for d in q.stream(timeout=10)), key=lambda c: c["at"], reverse=True)


def title(t: dict) -> str:
    """Display title. Service-charge tables have no reliable caption on the site: use their column header."""
    if t["category"] == "service_charges":
        head = next((c for c in t["columns"][1:] if re.search(r"charge|w\.e\.f", c, re.I)), t["columns"][-1])
        return f"Service charges · {head}"
    return t["caption"] or t["section"] or t["page_title"]


# ---------------------------------------------------------------- agent tool
def get_rate_card(product: str, customer_segment: str = "", tenure_or_amount: str = "") -> dict:
    """Get Bank of Baroda's CURRENT official rates from the bank's internal Rate Card API.

    Use this FIRST for any Bank of Baroda number: FD/RD/savings interest rates, senior-citizen rates,
    loan interest rates (home, car, personal, education, gold, mortgage, MSME, agri), MCLR/repo/BRLLR,
    and service charges/fees. Use search_bob_products for features, eligibility and documents, or if
    this returns no matching table.

    Args:
        product: The product in English, e.g. "fixed deposit", "home loan", "car loan", "savings account",
            "MCLR", "processing fee home loan", "locker charges".
        customer_segment: Optional, e.g. "senior citizen", "super senior citizen", "salaried", "NRI", "women".
        tenure_or_amount: Optional, e.g. "1 year", "444 days", "50 lakh", "5 crore".

    Returns:
        A dict with "tables": each has title, effective_date, version, columns and the matching rows
        (pick the row for the tenure/segment asked), notes (footnotes that change the rate), and source.
    """
    query = " ".join(x for x in (product, customer_segment, tenure_or_amount) if x)
    found = search(query)
    if not found:
        return {"source": "Internal Rate Card API", "tables": [],
                "note": "No matching rate table. Use search_bob_products instead."}
    return {
        "source": "Internal Rate Card API",
        "store": store_label(),
        "query": query,
        "tables": [{
            "id": t["id"], "title": title(t), "category": t["category"],
            "effective_date": t.get("effective_date", ""), "version": t.get("version", 1),
            "updated_at": t.get("updated_at", ""), "columns": t["columns"], "rows": t["rows"],
            "rows_total": t["rows_total"], "notes": t.get("notes", "")[:400], "source_url": t["source_url"],
        } for t in found],
        "note": "Official internal rate card. Say the effective date. Footnote symbols (*, #, $) are explained in notes.",
    }
