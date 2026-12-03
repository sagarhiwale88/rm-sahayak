"""Lead + follow-up actions: the agent's write path into a (mock) CRM.

Two-step save, enforced on the server so nothing is written without the RM's spoken "yes":
    create_lead(...)       -> only prepares a DRAFT and returns a read-back sentence
    confirm_lead(draft_id) -> writes the draft to the store and returns the saved lead

Store: Firestore (default database of GOOGLE_CLOUD_PROJECT) when it is reachable, otherwise a local
JSON file (backend/data/leads.json) so the demo still works offline. LEADS_STORE=firestore|local|auto.
"""
import datetime as dt
import json
import logging
import os
import secrets
import threading
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

log =logging.getLogger("rm-sahayak.leads")

STORE_MODE = os.getenv("LEADS_STORE", "auto").lower()
LOCAL_FILE = Path(__file__).resolve().parent.parent / "data" / "leads.json"
COLLECTION = "leads"
DRAFT_TTL_S = 15 * 60

_lock = threading.Lock()
_drafts: dict[str, tuple[float, dict]] = {}
_fs = None            # Firestore client once it has worked
_backend = None       # "firestore" | "local", decided on first use


# ---------------------------------------------------------------- storage
def _use_local(reason: str) -> str:
    global _backend
    if _backend != "local":
        log.warning("leads: using local file store (%s)", reason)
    _backend = "local"
    return _backend


def _store() -> str:
    """Pick the store once: Firestore if it answers, else the local file."""
    global _fs, _backend
    if _backend:
        return _backend
    if STORE_MODE == "local":
        return _use_local("LEADS_STORE=local")
    try:
        from google.cloud import firestore
        client = firestore.Client(project=os.environ["GOOGLE_CLOUD_PROJECT"])
        list(client.collection(COLLECTION).limit(1).stream(timeout=5))  # fails fast if no database
        _fs, _backend = client, "firestore"
        log.info("leads: using Firestore")
    except Exception as e:
        if STORE_MODE == "firestore":
            raise
        _use_local(f"Firestore unavailable: {type(e).__name__}")
    return _backend


def _read_local() -> list[dict]:
    if not LOCAL_FILE.exists():
        return []
    return json.loads(LOCAL_FILE.read_text(encoding="utf-8") or "[]")


def _save(lead: dict) -> None:
    if _store() == "firestore":
        _fs.collection(COLLECTION).document(lead["lead_id"]).set(lead)
        return
    with _lock:
        rows = _read_local()
        rows.append(lead)
        LOCAL_FILE.parent.mkdir(parents=True, exist_ok=True)
        LOCAL_FILE.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")


def upcoming(limit: int = 5) -> list[dict]:
    """Open leads with a follow-up date today or later, soonest first."""
    today = dt.date.today().isoformat()
    if _store() == "firestore":
        from google.cloud.firestore_v1.base_query import FieldFilter
        q = (_fs.collection(COLLECTION).where(filter=FieldFilter("follow_up_date", ">=", today))
             .order_by("follow_up_date").limit(limit * 3))
        rows = [d.to_dict() for d in q.stream(timeout=10)]
    else:
        with _lock:
            rows = [r for r in _read_local() if r.get("follow_up_date", "") >= today]
    rows = [r for r in rows if r.get("status", "open") == "open"]
    rows.sort(key=lambda r: (r.get("follow_up_date", ""), r.get("created_at", "")))
    return rows[:limit]


def store_label() -> str:
    return "Firestore" if _store() == "firestore" else "local file"


# ---------------------------------------------------------------- helpers
def _rupees_spoken(n: float) -> str:
    if n >= 1e7:
        return f"₹{n / 1e7:g} crore"
    if n >= 1e5:
        return f"₹{n / 1e5:g} lakh"
    return f"₹{n:,.0f}"


def _parse_date(s: str) -> dt.date | None:
    try:
        return dt.date.fromisoformat((s or "").strip()[:10])
    except ValueError:
        return None


# ---------------------------------------------------------------- tools
def create_lead(client_name: str, product: str, amount_rupees: float = 0, follow_up_date: str = "",
                follow_up_action: str = "", notes: str = "") -> dict:
    """Prepare a new sales lead with a follow-up reminder. This does NOT save it yet.

    Use when the RM asks to log/create/note a lead, opportunity, callback, reminder or meeting notes
    for a client. Then read the returned "read_back" to the RM and ask for confirmation. Only after
    the RM clearly says yes (yes / haan / ho / hoy / save it...), call confirm_lead with the draft_id.
    If the RM corrects a detail, call create_lead again with the corrected values.

    Args:
        client_name: Client's name as the RM said it, e.g. "Priya Mehta".
        product: Product of interest in English, e.g. "home loan top-up", "senior citizen FD".
        amount_rupees: Amount in rupees if mentioned (e.g. 2000000 for 20 lakh), else 0.
        follow_up_date: Follow-up date as YYYY-MM-DD (convert "Friday", "next week" using today's date).
            Leave empty if the RM gave none.
        follow_up_action: What to do on that date in English, e.g. "call back", "collect ITR documents".
        notes: Short English summary of what the client said/wants, from the conversation.

    Returns:
        A dict with status "draft", draft_id, read_back (English sentence to say in the RM's language)
        and the draft lead fields; or an "error" to resolve with the RM.
    """
    name = (client_name or "").strip()
    if not name:
        return {"error": "Client name is missing. Ask the RM for the client's name."}
    if not (product or "").strip():
        return {"error": "Product is missing. Ask the RM which product the client is interested in."}
    date = None
    if follow_up_date:
        date = _parse_date(follow_up_date)
        if not date:
            return {"error": f"Could not read follow-up date '{follow_up_date}'. Use YYYY-MM-DD."}
        if date < dt.date.today():
            return {"error": f"Follow-up date {date.isoformat()} is in the past. Ask the RM for a future date."}

    amount = max(float(amount_rupees or 0), 0)
    lead = {
        "client_name": name,
        "product": product.strip(),
        "amount_rupees": round(amount),
        "follow_up_date": date.isoformat() if date else "",
        "follow_up_action": (follow_up_action or "follow up").strip(),
        "notes": (notes or "").strip()[:500],
        "status": "open",
    }
    draft_id = "D-" + secrets.token_hex(3).upper()
    now = time.time()
    with _lock:
        for k in [k for k, (t, _) in _drafts.items() if now - t > DRAFT_TTL_S]:
            del _drafts[k]
        _drafts[draft_id] = (now, lead)

    parts = [f"New lead for {name}: {lead['product']}"]
    if amount:
        parts.append(f"for {_rupees_spoken(amount)}")
    if date:
        parts.append(f"— {lead['follow_up_action']} on {date.strftime('%A, %d %B')}")
    read_back = " ".join(parts) + ". Shall I save it?"
    return {"status": "draft", "draft_id": draft_id, "read_back": read_back, "lead": lead,
            "instruction": "Read this back in the RM's language and wait. Call confirm_lead only after a clear yes."}


def confirm_lead(draft_id: str) -> dict:
    """Save a lead that the RM has confirmed by voice. Call ONLY after the RM clearly said yes
    to the read-back of that exact draft.

    Args:
        draft_id: The draft_id returned by create_lead, e.g. "D-3FA9C1".

    Returns:
        A dict with status "saved", lead_id, the saved lead, and the next upcoming follow-ups.
    """
    with _lock:
        item = _drafts.pop((draft_id or "").strip().upper(), None)
    if not item:
        return {"error": "No pending draft with that id (it may have expired). Call create_lead again."}
    _, lead = item
    lead = {**lead, "lead_id": "L-" + secrets.token_hex(2).upper(),
            "created_at": dt.datetime.now().isoformat(timespec="seconds"), "source": "voice"}
    try:
        _save(lead)
    except Exception as e:
        log.exception("leads: save failed")
        return {"error": f"Could not save the lead ({type(e).__name__}). Tell the RM it was not saved."}
    return {"status": "saved", "lead_id": lead["lead_id"], "draft_id": draft_id, "lead": lead,
            "store": store_label(), "upcoming": upcoming(5)}


def list_upcoming_followups(limit: int = 5) -> dict:
    """List the RM's next follow-ups (open leads), soonest first.

    Use when the RM asks who to call, what is pending, today's/this week's follow-ups or reminders.

    Args:
        limit: How many to return, default 5.

    Returns:
        A dict with "followups": client_name, product, amount_rupees, follow_up_date, follow_up_action, notes.
    """
    return {"followups": upcoming(max(1, min(int(limit or 5), 10))), "today": dt.date.today().isoformat(),
            "store": store_label()}
