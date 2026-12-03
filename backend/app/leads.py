"""Lead + follow-up actions: the agent's write path into a (mock) CRM.

Two-step save, enforced on the server so nothing is written without the RM's spoken "yes":
    create_lead(...) / update_lead(...) -> only prepare a DRAFT and return a read-back sentence
    confirm_lead(draft_id)              -> writes the draft (new lead, or change to an existing one)

One lead per client opportunity: changes and follow-up notes are added to that lead's "activity" log
(created, called, date moved, amount changed, won/lost...), so the RM keeps a continuous history.

Store: Firestore (default database of GOOGLE_CLOUD_PROJECT) when it is reachable, otherwise a local
JSON file (backend/data/leads.json) so the demo still works offline. LEADS_STORE=firestore|local|auto.
"""
import datetime as dt
import json
import logging
import os
import re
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


def _write_local(rows: list[dict]) -> None:
    LOCAL_FILE.parent.mkdir(parents=True, exist_ok=True)
    LOCAL_FILE.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")


def _put(lead: dict) -> None:
    """Create or replace one lead (keyed by lead_id)."""
    if _store() == "firestore":
        _fs.collection(COLLECTION).document(lead["lead_id"]).set(lead)
        return
    with _lock:
        rows = [r for r in _read_local() if r.get("lead_id") != lead["lead_id"]] + [lead]
        _write_local(rows)


def _get(lead_id: str) -> dict | None:
    lead_id = (lead_id or "").strip().upper()
    if not lead_id:
        return None
    if _store() == "firestore":
        snap = _fs.collection(COLLECTION).document(lead_id).get(timeout=10)
        return snap.to_dict() if snap.exists else None
    with _lock:
        return next((r for r in _read_local() if r.get("lead_id") == lead_id), None)


def _all() -> list[dict]:
    if _store() == "firestore":
        return [d.to_dict() for d in _fs.collection(COLLECTION).stream(timeout=10)]
    with _lock:
        return _read_local()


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
STATUSES = {"open", "won", "lost", "closed"}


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


def _check_date(s: str) -> tuple[dt.date | None, str]:
    if not s:
        return None, ""
    d = _parse_date(s)
    if not d:
        return None, f"Could not read follow-up date '{s}'. Use YYYY-MM-DD."
    if d < dt.date.today():
        return None, f"Follow-up date {d.isoformat()} is in the past. Ask the RM for a future date."
    return d, ""


def _now() -> str:
    return dt.datetime.now().isoformat(timespec="seconds")


def _tokens(s: str) -> set[str]:
    return {t for t in re.findall(r"[a-z0-9]+", (s or "").lower()) if len(t) > 1}


def _name_match(asked: str, name: str) -> bool:
    """"Priya" or "priya mehta" or "Mrs Mehta" all match "Priya Mehta"."""
    a = _tokens(asked) - {"mr", "mrs", "ms", "shri", "smt", "ji", "sir", "madam"}
    return bool(a) and a <= _tokens(name)


def _find_open(client_name: str, product: str = "") -> list[dict]:
    rows = [r for r in _all() if r.get("status", "open") == "open" and _name_match(client_name, r.get("client_name", ""))]
    if product:
        same = [r for r in rows if _tokens(product) & _tokens(r.get("product", ""))]
        rows = same or rows
    return sorted(rows, key=lambda r: r.get("created_at", ""), reverse=True)


def _brief(r: dict) -> dict:
    return {k: r.get(k) for k in ("lead_id", "client_name", "product", "amount_rupees", "follow_up_date",
                                  "follow_up_action", "status", "notes")}


def _new_draft(payload: dict) -> str:
    draft_id = "D-" + secrets.token_hex(3).upper()
    now = time.time()
    with _lock:
        for k in [k for k, (t, _) in _drafts.items() if now - t > DRAFT_TTL_S]:
            del _drafts[k]
        _drafts[draft_id] = (now, payload)
    return draft_id


# ---------------------------------------------------------------- tools
def create_lead(client_name: str, product: str, amount_rupees: float = 0, follow_up_date: str = "",
                follow_up_action: str = "", notes: str = "", force_new: bool = False) -> dict:
    """Prepare a NEW sales lead with a follow-up reminder. This does NOT save it yet.

    Use when the RM asks to log/create/note a new lead, opportunity, callback or reminder for a client.
    Then read the returned "read_back" to the RM and ask for confirmation. Only after the RM clearly says
    yes (yes / haan / ho / hoy / save karo / theek hai), call confirm_lead with the draft_id.
    If the client already has an open lead for this product you get status "existing_lead_found":
    ask the RM whether to update that lead (update_lead) or really create another (force_new=true).

    Args:
        client_name: Client's name as the RM said it, e.g. "Priya Mehta".
        product: Product of interest in English, e.g. "home loan top-up", "senior citizen FD".
        amount_rupees: Amount in rupees if mentioned (e.g. 2000000 for 20 lakh), else 0.
        follow_up_date: Follow-up date as YYYY-MM-DD (convert "Friday", "next week" using today's date).
            Leave empty if the RM gave none.
        follow_up_action: What to do on that date in English, e.g. "call back", "collect ITR documents".
        notes: Short English summary of what the client said/wants, from the conversation.
        force_new: True only if the RM confirmed they want a second lead despite an existing one.

    Returns:
        status "draft" with draft_id and read_back; or "existing_lead_found" with the open leads; or "error".
    """
    name = (client_name or "").strip()
    if not name:
        return {"error": "Client name is missing. Ask the RM for the client's name."}
    if not (product or "").strip():
        return {"error": "Product is missing. Ask the RM which product the client is interested in."}
    date, err = _check_date(follow_up_date)
    if err:
        return {"error": err}
    if not force_new:
        existing = [r for r in _find_open(name, product) if _tokens(product) & _tokens(r.get("product", ""))]
        if existing:
            return {"status": "existing_lead_found", "leads": [_brief(r) for r in existing[:3]],
                    "instruction": "Tell the RM this client already has an open lead (give its product and "
                                   "follow-up date) and ask: update it, or create a new one? For update call "
                                   "update_lead; for new call create_lead again with force_new=true."}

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
    draft_id = _new_draft({"kind": "create", "lead": lead})
    parts = [f"New lead for {name}: {lead['product']}"]
    if amount:
        parts.append(f"for {_rupees_spoken(amount)}")
    if date:
        parts.append(f"— {lead['follow_up_action']} on {date.strftime('%A, %d %B')}")
    log.info("leads: draft %s create for %s (%s)", draft_id, name, lead["product"])
    return {"status": "draft", "kind": "create", "draft_id": draft_id, "read_back": " ".join(parts) + ". Shall I save it?",
            "lead": lead, "instruction": "Read this back in the RM's language and wait. Call confirm_lead only after a clear yes."}


def update_lead(client_name: str = "", lead_id: str = "", follow_up_date: str = "", follow_up_action: str = "",
                amount_rupees: float = 0, product: str = "", note: str = "", status: str = "") -> dict:
    """Prepare a change to an EXISTING lead and add a follow-up note to its activity log. Not saved yet.

    Use when the RM reports progress or changes on a client already being followed up, e.g. "Priya ko call
    kiya, ab 25 lakh chahiye, Monday ko phir call karna", "move Sharma's follow-up to next week",
    "mark Priya's lead as won/lost/closed". Read back the returned read_back and, after a clear yes,
    call confirm_lead with the draft_id. Only pass the fields that change.

    Args:
        client_name: Client's name as the RM said it (first name is enough), e.g. "Priya".
        lead_id: The lead id if known, e.g. "L-7D02". Either this or client_name.
        follow_up_date: New follow-up date as YYYY-MM-DD, if it changes.
        follow_up_action: New next step in English, e.g. "call back", "collect salary slips".
        amount_rupees: New amount in rupees if it changes (e.g. 2500000 for 25 lakh), else 0.
        product: New product if it changes, else empty.
        note: What happened in this follow-up, short English, e.g. "Called; client wants 25 lakh now".
        status: "won", "lost" or "closed" to finish the lead, "open" to reopen; else empty.

    Returns:
        status "draft" with draft_id, read_back and the changes; or "choose_lead" if several leads match;
        or "error".
    """
    lead = _get(lead_id) if lead_id else None
    if not lead:
        if not (client_name or "").strip():
            return {"error": "Which client? Ask the RM for the client's name."}
        matches = _find_open(client_name, product)
        if not matches:
            closed = [r for r in _all() if _name_match(client_name, r.get("client_name", ""))]
            if closed and status == "open":
                matches = closed
            else:
                return {"error": f"No open lead found for '{client_name}'. Offer to create a new lead."}
        if len(matches) > 1 and not product:
            return {"status": "choose_lead", "leads": [_brief(r) for r in matches[:4]],
                    "instruction": "Several open leads match. Ask the RM which one (by product), then call "
                                   "update_lead again with its lead_id."}
        lead = matches[0]

    date, err = _check_date(follow_up_date)
    if err:
        return {"error": err}
    status = (status or "").strip().lower()
    if status and status not in STATUSES:
        return {"error": "status must be won, lost, closed or open."}
    changes = {}
    if date and date.isoformat() != lead.get("follow_up_date"):
        changes["follow_up_date"] = [lead.get("follow_up_date", ""), date.isoformat()]
    if follow_up_action and follow_up_action.strip() != lead.get("follow_up_action"):
        changes["follow_up_action"] = [lead.get("follow_up_action", ""), follow_up_action.strip()]
    if amount_rupees and round(float(amount_rupees)) != lead.get("amount_rupees"):
        changes["amount_rupees"] = [lead.get("amount_rupees", 0), round(float(amount_rupees))]
    if product and product.strip() != lead.get("product"):
        changes["product"] = [lead.get("product", ""), product.strip()]
    if status and status != lead.get("status", "open"):
        changes["status"] = [lead.get("status", "open"), status]
    note = (note or "").strip()[:500]
    if not changes and not note:
        return {"error": "Nothing to change. Ask the RM what to update (date, amount, next step, note or status)."}

    labels = {"follow_up_date": "follow-up", "follow_up_action": "next step", "amount_rupees": "amount",
              "product": "product", "status": "status"}
    said = []
    for k, (old, new) in changes.items():
        if k == "amount_rupees":
            said.append(f"amount {_rupees_spoken(old) if old else 'none'} to {_rupees_spoken(new)}")
        elif k == "follow_up_date":
            said.append(f"follow-up to {dt.date.fromisoformat(new).strftime('%A, %d %B')}")
        else:
            said.append(f"{labels[k]} to {new}")
    if note:
        said.append(f"note: {note}")
    draft_id = _new_draft({"kind": "update", "lead_id": lead["lead_id"], "changes": changes, "note": note})
    log.info("leads: draft %s update %s %s", draft_id, lead["lead_id"], list(changes))
    return {"status": "draft", "kind": "update", "draft_id": draft_id, "lead_id": lead["lead_id"],
            "lead": _brief(lead), "changes": changes, "note": note,
            "read_back": f"Update {lead['client_name']}'s {lead['product']} lead: " + "; ".join(said) + ". Shall I save it?",
            "instruction": "Read this back in the RM's language and wait. Call confirm_lead only after a clear yes."}


def confirm_lead(draft_id: str) -> dict:
    """Save a new lead or a lead update that the RM has confirmed by voice. Call ONLY after the RM clearly
    said yes to the read-back of that exact draft (from create_lead or update_lead).

    Args:
        draft_id: The draft_id returned by create_lead or update_lead, e.g. "D-3FA9C1".

    Returns:
        A dict with status "saved", lead_id, the saved lead (with its activity log), and upcoming follow-ups.
    """
    with _lock:
        item = _drafts.pop((draft_id or "").strip().upper(), None)
    if not item:
        log.warning("leads: confirm for unknown/expired draft %s", draft_id)
        return {"error": "No pending draft with that id (it may have expired). Prepare it again with "
                         "create_lead or update_lead."}
    _, d = item
    try:
        if d["kind"] == "create":
            lead = {**d["lead"], "lead_id": "L-" + secrets.token_hex(2).upper(), "created_at": _now(),
                    "updated_at": _now(), "source": "voice",
                    "activity": [{"at": _now(), "type": "created", "note": d["lead"].get("notes", "")}]}
        else:
            lead = _get(d["lead_id"])
            if not lead:
                return {"error": f"Lead {d['lead_id']} no longer exists."}
            for k, (_, new) in d["changes"].items():
                lead[k] = new
            if d["note"]:
                lead["notes"] = d["note"]  # latest note shows in the follow-ups panel
            lead.setdefault("activity", []).append({"at": _now(), "type": "updated", "changes": d["changes"],
                                                    "note": d["note"]})
            lead["updated_at"] = _now()
        _put(lead)
    except Exception as e:
        log.exception("leads: save failed for draft %s", draft_id)
        return {"error": f"Could not save ({type(e).__name__}). Tell the RM it was not saved."}
    log.info("leads: saved %s (%s) for %s", lead["lead_id"], d["kind"], lead["client_name"])
    return {"status": "saved", "kind": d["kind"], "lead_id": lead["lead_id"], "draft_id": draft_id, "lead": lead,
            "store": store_label(), "upcoming": upcoming(5)}


def get_lead(client_name: str = "", lead_id: str = "") -> dict:
    """Get a client's lead(s) with the full follow-up history (activity log).

    Use when the RM asks "what's the status with Priya?", "Sharma ke saath kya hua tha?", "history of my
    follow-ups with ...". Say the current status, next follow-up and the last one or two activities.

    Args:
        client_name: Client's name (first name is enough).
        lead_id: The lead id if known.

    Returns:
        A dict with "leads", each with its fields and "activity" (newest last).
    """
    if lead_id:
        lead = _get(lead_id)
        rows = [lead] if lead else []
    else:
        rows = sorted((r for r in _all() if _name_match(client_name, r.get("client_name", ""))),
                      key=lambda r: (r.get("status", "open") != "open", r.get("created_at", "")))
    if not rows:
        return {"error": f"No lead found for '{client_name or lead_id}'."}
    return {"leads": rows[:3], "store": store_label()}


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
