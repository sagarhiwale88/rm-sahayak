"""Tools the RM-Sahayak voice agent can call.

Each tool returns a small dict. The web page also receives these results and shows them as cards,
so the RM can read exact numbers while the agent speaks a short summary.
"""
import os
import re
import time

from dotenv import load_dotenv
from pathlib import Path

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

try:
    import agentplatform as _platform
    from agentplatform import rag
except ImportError:
    import vertexai as _platform
    from vertexai import rag

PROJECT = os.environ["GOOGLE_CLOUD_PROJECT"]
RAG_LOCATION = os.getenv("RAG_LOCATION", "us-central1")
CORPUS = os.environ.get("RAG_CORPUS_NAME", "")

_platform.init(project=PROJECT, location=RAG_LOCATION, api_transport="rest")

_RATE_QUESTION = re.compile(
    r"rate|interest|roi|%|percent|charge|fee|penal|byaj|fd|rd|deposit|emi|slab|spread|rllr|mclr|repo",
    re.I)

_TYPE_BONUS = {"official_rate_card": 0.0, "product_page": 0.008, "faq": 0.012}


TRANSIENT = ("10053", "10054", "aborted", "reset", "503", "UNAVAILABLE", "TransportError", "timed out", "RemoteDisconnected",
             "valid HTTP response", "InvalidMessage", "ConnectionClosed", "handshake", "1011", "1006")


def is_transient(e: BaseException) -> bool:
    text = f"{type(e).__name__} {e} {e.__cause__!r}"
    return any(s.lower() in text.lower() for s in TRANSIENT)


def _retry(fn, attempts=4):
    for i in range(attempts):
        try:
            return fn()
        except Exception as e:  # some networks randomly reset connections to Google (Windows 10053/10054)
            if i == attempts - 1 or not is_transient(e):
                raise
            time.sleep(0.4 * (i + 1))


def _parse(text: str) -> dict:
    """Split our stored chunk text into its source header and body."""
    src = re.search(r"Source:\s*(\S+)", text)
    typ = re.search(r"Type:\s*(\w+)", text)
    date = re.search(r"as of:\s*([\d-]+)", text)
    body = text.split("\n", 2)[-1] if text.startswith("Source:") else text
    wef = re.search(r"w\.?e\.?f\.?\s*([0-9]{1,2}[-./][0-9]{1,2}[-./][0-9]{2,4})", body, re.I)
    return {
        "source_url": src.group(1) if src else "",
        "doc_type": typ.group(1) if typ else "product_page",
        "saved_on": date.group(1) if date else "",
        "effective_date": wef.group(1) if wef else "",
        "text": body.strip()[:1800],
    }


def search_bob_products(query: str) -> dict:
    """Search Bank of Baroda's public product, interest-rate, charges and FAQ pages.

    Use this for ANY question about Bank of Baroda products: interest rates, FD/RD rates,
    loan eligibility, tenure, margin, processing fees, foreclosure charges, documents,
    credit/debit cards, savings and salary accounts, schemes and insurance products.

    Args:
        query: A short, specific English search query, e.g. "senior citizen FD rate 444 days"
            or "home loan interest rate salaried". Translate questions asked in any other language (Hindi, Marathi, Bengali, Assamese, Hinglish...) to English.

    Returns:
        A dict with "results": passages ordered with official rate cards first. Each has
        source_url, doc_type, effective_date (if stated on the page) and text.
    """
    if not CORPUS:
        return {"error": "Knowledge base not configured (RAG_CORPUS_NAME missing)."}
    resp = _retry(lambda: rag.retrieval_query(
        text=query,
        rag_resources=[rag.RagResource(rag_corpus=CORPUS)],
        rag_retrieval_config=rag.RagRetrievalConfig(top_k=20),
    ))
    scored = []
    for c in resp.contexts.contexts:
        it = _parse(c.text)
        # Relevance first (score = distance, lower is better). Official rate cards get only a small
        # head start, enough to beat an older product-page table on a near-tie, not an unrelated page.
        bonus = _TYPE_BONUS.get(it["doc_type"], 0.01)
        if "Rates as sentences" in it["text"]:
            bonus -= 0.004  # row-by-row rate sentences answer rate questions directly
        scored.append((float(getattr(c, "score", 0) or 0) + bonus, it))
    ranked = sorted(scored, key=lambda x: x[0])
    results = [it for _, it in ranked][:4]
    if ranked and _RATE_QUESTION.search(query):
        # With 600+ pages, product pages often outrank the official rate card on rate/fee questions,
        # and they can show older figures. Put the best 2 close-scoring rate-card passages first.
        top = ranked[0][0]
        cards = [it for sc, it in ranked if it["doc_type"] == "official_rate_card" and sc <= top + 0.05][:2]
        results = cards + [it for _, it in ranked if it not in cards][:4 - len(cards)]
    return {
        "query": query,
        "results": results,
        "note": "Public website data. Prefer official_rate_card results and say the effective date.",
    }


def calculate_emi(principal_rupees: float, annual_rate_percent: float, tenure_months: int) -> dict:
    """Calculate the monthly EMI for a loan. Always use this instead of mental maths.

    Args:
        principal_rupees: Loan amount in rupees, e.g. 5000000 for 50 lakh.
        annual_rate_percent: Annual interest rate in percent, e.g. 7.4.
        tenure_months: Loan tenure in months, e.g. 240 for 20 years.

    Returns:
        A dict with emi, total_interest and total_payment in rupees (rounded).
    """
    p, n = float(principal_rupees), int(tenure_months)
    r = float(annual_rate_percent) / 12 / 100
    if p <= 0 or n <= 0:
        return {"error": "Principal and tenure must be positive."}
    emi = p / n if r == 0 else p * r * (1 + r) ** n / ((1 + r) ** n - 1)
    total = emi * n
    return {
        "principal": round(p),
        "annual_rate_percent": annual_rate_percent,
        "tenure_months": n,
        "emi": round(emi),
        "total_interest": round(total - p),
        "total_payment": round(total),
    }


def end_session(reason: str = "") -> dict:
    """End the voice session when the RM clearly says goodbye or asks to end the session, e.g.
    "that's all", "bye", "thank you, end session", "bas, session band karo", "chalo, bye".
    Do NOT call it for a plain "stop" / "ruko" / "wait" while you are speaking: that only interrupts.

    Args:
        reason: Optional short note, e.g. "RM said bye".

    Returns:
        {"status": "ending"}. Then say one very short goodbye in the RM's language; the app turns the
        microphone off when you finish speaking.
    """
    return {"status": "ending", "reason": reason}
