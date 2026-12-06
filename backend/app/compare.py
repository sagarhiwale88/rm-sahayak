"""Competitor comparison tool: Bank of Baroda (our knowledge base) vs other banks (live Google Search).

Flow (all lookups run in parallel):
 1. BoB's figures for the product come from the RAG knowledge base (public BoB pages).
 2. One small Google-Search-grounded Gemini call per competitor bank. Because each call covers one
    bank, every web source it returns belongs to that bank, which makes verification reliable:
      - "official"     -> a page on the bank's own website was among the sources
      - "third_party"  -> only comparison/news sites were found (shown with a warning)
      - "not_found"    -> nothing found; no number is shown
 3. A final fast call (no web access) turns BoB passages + verified findings into one table with
    pitch points, using only figures that were actually found.
"""
import datetime as dt
import json
import os
import re
import threading
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from urllib.parse import urlparse

from google import genai
from google.genai import types

from . import rates
from .tools import _retry, search_bob_products

COMPARE_MODEL = os.getenv("COMPARE_MODEL", "gemini-3.5-flash-lite")
COMPARE_LOCATION = os.getenv("COMPARE_LOCATION", "global")
DEFAULT_BANKS = ["SBI", "HDFC Bank", "ICICI Bank", "Axis Bank", "PNB"]

# Official website domains (Indian banks moved to *.bank.in; older domains kept as well).
OFFICIAL_DOMAINS = {
    "SBI": ["sbi.bank.in", "sbi.co.in", "homeloans.sbi", "sbi.com"],
    "HDFC Bank": ["hdfc.bank.in", "hdfcbank.com"],
    "ICICI Bank": ["icici.bank.in", "icicibank.com"],
    "Axis Bank": ["axis.bank.in", "axisbank.com"],
    "PNB": ["pnb.bank.in", "pnbindia.in", "pnb.co.in"],
    "Kotak Mahindra Bank": ["kotak.bank.in", "kotak.com"],
    "Bank of India": ["bankofindia.bank.in", "bankofindia.co.in"],
    "Canara Bank": ["canarabank.bank.in", "canarabank.com"],
    "Union Bank of India": ["unionbankofindia.bank.in", "unionbankofindia.co.in"],
    "IDFC FIRST Bank": ["idfcfirst.bank.in", "idfcfirstbank.com"],
    "Yes Bank": ["yes.bank.in", "yesbank.in"],
}
ALIASES = {"state bank": "SBI", "sbi": "SBI", "hdfc": "HDFC Bank", "icici": "ICICI Bank", "axis": "Axis Bank",
           "pnb": "PNB", "punjab national": "PNB", "kotak": "Kotak Mahindra Bank", "bank of india": "Bank of India",
           "boi": "Bank of India", "canara": "Canara Bank", "union bank": "Union Bank of India",
           "idfc": "IDFC FIRST Bank", "yes bank": "Yes Bank"}

_client = genai.Client(vertexai=True, project=os.environ["GOOGLE_CLOUD_PROJECT"], location=COMPARE_LOCATION)

BANK_PROMPT = """Today is {today}. Find the CURRENT "{product}" at {bank} (India) for this customer profile: {profile}.
Search {bank}'s official website first ({domains}); use other sites only if the official page is not found.
Answer in at most 3 short lines: the rate or range (with unit), key fees/charges if relevant, the effective
date stated on the page (if any), and the website you used. If you cannot find it, say "not found"."""

TABLE_PROMPT = """You build a comparison table for a Bank of Baroda relationship manager. Today is {today}.
Product: "{product}". Customer profile: "{profile}".

Bank of Baroda facts. The "Internal Rate Card API" table, when present, is the bank's official current rate
card and OVERRIDES every other passage for rates and fees. Other passages (BoB website) are for features:
---
{bob_context}
---

Competitor findings from live web search (verification: official = bank's own website was a source;
third_party = only comparison/news sites; not_found = nothing found):
---
{findings}
---

Return ONLY a JSON object:
{{"rows": [{{"bank": "...", "rate": "...", "fees": "...", "key_feature": "...", "effective_date": "..."}}],
  "pitch_points": ["..."], "summary": "..."}}
Rules:
- First row is Bank of Baroda, then one row per competitor in the order given. Same unit for every bank.
- Copy figures exactly from the passages/findings. Never add numbers that are not in them. Use "not found" if missing.
- Write rate ranges as "X% to Y%" (lowest first), for BoB and competitors alike; never quote only the top of a range.
- pitch_points: 2-3 short factual reasons to position BoB, using ONLY figures present above. No criticism of other banks.
- summary: one honest sentence on where BoB stands versus the BEST competitor figure (lowest loan rate /
  highest deposit rate), naming that bank if it beats BoB. If competitor figures are not_found or
  third_party, say so briefly.
- Every field under 90 characters."""


def _canonical(name: str) -> str:
    """Map "hdfc", "State Bank" etc. to our canonical bank names; unknown names are kept as said."""
    return next((v for k, v in ALIASES.items() if k in name.lower()), name.strip())


def _normalise_banks(banks: str) -> list[str]:
    """Comparisons in this prototype use the five peer banks only (or the subset the RM names)."""
    out = []
    for raw in re.split(r",|/| and |&", banks or ""):
        key = _canonical(raw) if raw.strip() else ""
        if key in DEFAULT_BANKS and key not in out:
            out.append(key)
    return out or DEFAULT_BANKS


def _domain(s: str) -> str:
    s = (s or "").strip().lower()
    host = urlparse(s).netloc if "://" in s else s.split("/")[0]
    return host.removeprefix("www.")


AGGREGATORS = ("bankbazaar", "paisabazaar", "policybazaar", "moneycontrol", "economictimes", "livemint",
               "groww", "cleartax", "wikipedia", "youtube", "magicbricks", "financialexpress", "business-standard")
_NAME_STOP = {"bank", "of", "the", "india", "ltd", "limited", "small", "finance", "co", "operative", "first"}


def _is_official(bank: str, domain: str) -> bool:
    """Known official domains first; otherwise a domain carrying the bank's name (Indian banks use
    <name>.bank.in), never a comparison or news site."""
    if any(domain == d or domain.endswith("." + d) for d in OFFICIAL_DOMAINS.get(bank, [])):
        return True
    if any(a in domain for a in AGGREGATORS):
        return False
    tokens = [t for t in re.findall(r"[a-z]+", bank.lower()) if t not in _NAME_STOP and len(t) > 2]
    host = domain.split(".")[0] if domain.endswith(".bank.in") else domain
    return bool(tokens) and all(t in host.replace("-", "") for t in tokens[:2])


def _extract_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text or "", re.S)
    if not m:
        return {}
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return {}


CACHE_TTL_S = int(os.getenv("COMPETITOR_CACHE_S", str(12 * 3600)))  # competitor rates change rarely
HEDGE_AFTER_S = float(os.getenv("SEARCH_HEDGE_S", "3"))
_cache: dict[str, tuple[float, dict]] = {}
_cache_lock = threading.Lock()
_pool = ThreadPoolExecutor(max_workers=16)


def _search_bank(bank: str, product: str, profile: str, prompt: str = "") -> dict:
    """Cached, hedged web search for one bank. A repeat question within CACHE_TTL_S answers instantly.
    Web search time varies a lot (2 s one call, 7 s the next), so if the first call has not returned
    after HEDGE_AFTER_S a second identical call starts and whichever finishes first is used."""
    prompt = prompt or BANK_PROMPT.format(
        today=dt.date.today().isoformat(), product=product, bank=bank, profile=profile or "general",
        domains=", ".join(OFFICIAL_DOMAINS.get(bank, [f"{bank}'s official .bank.in site"])))
    key = re.sub(r"\s+", " ", prompt.lower())
    with _cache_lock:
        hit = _cache.get(key)
    if hit and time.time() - hit[0] < CACHE_TTL_S:
        return {**hit[1], "cached": True}
    futures = [_pool.submit(_search_bank_once, bank, prompt)]
    done, _ = wait(futures, timeout=HEDGE_AFTER_S)
    if not done:
        futures.append(_pool.submit(_search_bank_once, bank, prompt))
        done, _ = wait(futures, return_when=FIRST_COMPLETED)
    result = next(iter(done)).result()
    if result["verification"] != "not_found":  # never cache failures
        with _cache_lock:
            _cache[key] = (time.time(), result)
    return result


def _search_bank_once(bank: str, prompt: str) -> dict:
    """One grounded web search for one bank. All sources returned belong to this bank's answer."""
    try:
        resp = _retry(lambda: _client.models.generate_content(
            model=COMPARE_MODEL, contents=prompt,
            config=types.GenerateContentConfig(tools=[types.Tool(google_search=types.GoogleSearch())], temperature=0,
                                               max_output_tokens=400)))
    except Exception as e:  # one bank failing must not break the whole comparison
        return {"bank": bank, "text": f"not found (search error: {type(e).__name__})",
                "verification": "not_found", "source": "", "source_url": "", "sources": []}
    gm = resp.candidates[0].grounding_metadata if resp.candidates else None
    chunks = (gm.grounding_chunks or []) if gm else []
    sources = [(_domain(ch.web.title or ch.web.uri), ch.web.uri) for ch in chunks if ch.web]
    text = (resp.text or "").strip()
    official = [x for x in sources if _is_official(bank, x[0])]
    if not sources or text.lower().startswith("not found"):
        verification, best = "not_found", None
    elif official:
        verification, best = "official", official[0]
    else:
        verification, best = "third_party", sources[0]
    return {"bank": bank, "text": text[:600], "verification": verification,
            "source": best[0] if best else "", "source_url": best[1] if best else "",
            "sources": sorted({d for d, _ in sources})}


def compare_with_competitors(product: str, customer_profile: str = "", banks: str = "",
                             competitor_product: str = "") -> dict:
    """Compare a Bank of Baroda product with the same product at other banks, using live web search.

    Use this whenever the RM asks to compare BoB with other banks, asks how BoB's rate/fees stand
    against competitors, or names another bank (SBI, HDFC, ICICI, Axis, PNB, Kotak, ...).

    Args:
        product: The product and key attribute in English, e.g. "home loan interest rate",
            "senior citizen fixed deposit rate 1 year", "personal loan processing fee".
        customer_profile: Optional details that change the rate, e.g. "salaried, CIBIL 780, 50 lakh".
        banks: Optional comma-separated subset of SBI, HDFC Bank, ICICI Bank, Axis Bank, PNB.
            Leave empty to compare with all five (comparisons use only these five banks).
        competitor_product: Optional named competitor product the RM mentioned, e.g. "SBI MaxGain",
            "HDFC Regalia credit card". Searched for instead of the generic product.

    Returns:
        A dict with "rows" (one per bank: rate, fees, key_feature, effective_date, source, verification),
        "pitch_points" and "summary". verification is "official", "third_party" or "not_found".
    """
    bank_list = _normalise_banks(banks)
    try:  # the rate card is an in-memory lookup (ms); its versions are part of the cache key
        card = rates.get_rate_card(product, customer_profile).get("tables", [])[:2]
    except Exception:
        card = []
    key = "|".join([product.lower().strip(), customer_profile.lower().strip(), ",".join(bank_list),
                    competitor_product.lower().strip(), dt.date.today().isoformat()]
                   + [f"{t['id']}:v{t['version']}" for t in card])
    with _cache_lock:
        hit = _cache.get("compare|" + key)
    if hit and time.time() - hit[0] < CACHE_TTL_S:
        return {**hit[1], "cached": True}
    with ThreadPoolExecutor(max_workers=len(bank_list) + 1) as ex:  # BoB lookup + every bank in parallel
        # The rate card already has BoB's numbers; the slower knowledge-base search is only a fallback.
        bob_f = None if card else ex.submit(search_bob_products, f"{product} {customer_profile}".strip())
        bank_fs = [ex.submit(_search_bank, b, competitor_product or product, customer_profile) for b in bank_list]
        bob = bob_f.result() if bob_f else {"results": []}
        found = [f.result() for f in bank_fs]

    bob_results = bob.get("results", [])[:4]
    bob_context = "\n\n".join(
        f"[{r['doc_type']}, effective {r['effective_date'] or 'n/a'}] {r['text'][:1500]}" for r in bob_results
    ) or ("" if card else "No BoB passages found.")
    if card:  # official internal rate card first: it overrides website passages for numbers
        card_text = "\n\n".join(
            f"[Internal Rate Card API: {t['title']}, effective {t['effective_date'] or 'n/a'}, version {t['version']}] "
            f"columns {t['columns']}; rows {json.dumps(t['rows'][:12], ensure_ascii=False)[:2500]}; notes {t['notes'][:300]}"
            for t in card)
        bob_context = card_text + "\n\n" + bob_context
    findings = "\n".join(
        f"- {f['bank']} [verification: {f['verification']}; source: {f['source'] or 'none'}]: {f['text']}" for f in found)
    data = {}
    for _ in range(2):  # the table step occasionally returns unusable JSON; try once more
        try:
            resp = _retry(lambda: _client.models.generate_content(
                model=COMPARE_MODEL,
                contents=TABLE_PROMPT.format(today=dt.date.today().isoformat(), product=product,
                                             profile=customer_profile or "general", bob_context=bob_context,
                                             findings=findings),
                config=types.GenerateContentConfig(temperature=0, response_mime_type="application/json")))
            data = _extract_json(resp.text)
        except Exception:
            data = {}
        if data.get("rows"):
            break
    if not data.get("rows"):
        # Fallback: show the verified findings as they are, rather than an empty card.
        data = {"rows": [{"bank": "Bank of Baroda", "rate": "see BoB sources", "fees": "", "key_feature": "",
                          "effective_date": bob_results[0]["effective_date"] if bob_results else ""}] +
                        [{"bank": f["bank"], "rate": f["text"].splitlines()[0][:90] if f["text"] else "not found",
                          "fees": "", "key_feature": "", "effective_date": ""} for f in found],
                "pitch_points": [], "summary": "Table summary unavailable; showing raw findings."}

    by_bank = {f["bank"]: f for f in found}
    rows = []
    for row in data.get("rows", []):
        name = row.get("bank", "")
        if "baroda" in name.lower():
            row.update(bank="Bank of Baroda", verification="official",
                       source="Internal Rate Card API" if card else "bankofbaroda.bank.in (saved pages)",
                       source_url=(card[0]["source_url"] if card else bob_results[0]["source_url"] if bob_results else ""))
            rows.insert(0, row)
            continue
        canonical = next((v for k, v in ALIASES.items() if k in name.lower()), name)
        f = by_bank.get(canonical, {"verification": "not_found", "source": "", "source_url": ""})
        row.update(bank=canonical, verification=f["verification"], source=f["source"], source_url=f["source_url"])
        if f["verification"] == "not_found":
            row.update(rate="not found", fees="not found")
        rows.append(row)

    result = {
        "product": product,
        "customer_profile": customer_profile,
        "rows": rows,
        "pitch_points": data.get("pitch_points", [])[:3],
        "summary": data.get("summary", ""),
        "searched_on": dt.date.today().isoformat(),
        "note": "Competitor figures come from live public web search and may be outdated. 'third_party' means "
                "the bank's own website was not among the sources. Verify before quoting to a customer.",
    }
    if any(r.get("verification") != "not_found" for r in rows[1:]) and data.get("summary") and             "unavailable" not in data["summary"].lower():  # cache only good comparisons
        with _cache_lock:
            _cache["compare|" + key] = (time.time(), result)
    return result


LOOKUP_PROMPT = """Today is {today}. Answer this question about {bank} (India) using its CURRENT information: "{question}".
Customer profile (if relevant): {profile}.
Search {bank}'s official website first ({domains}); use other sites only if the official page has no answer.
Answer in at most 4 short lines with exact figures and units, the effective date stated on the page (if any),
and the website you used. If you cannot find it, say "not found"."""


def lookup_competitor(bank: str, question: str, customer_profile: str = "") -> dict:
    """Look up another bank's product, rate, fee, eligibility or feature with live Google Search.

    Use for standalone questions about a competitor that do NOT ask to compare with Bank of Baroda,
    e.g. "What is SBI's car loan rate?", "HDFC Regalia card annual fee?", "ICICI FD rate for 1 year?".
    Works for any bank or lender. After answering, offer to compare with BoB's product.

    Args:
        bank: The bank or lender the RM named, e.g. "SBI", "HDFC Bank", "IndusInd Bank".
        question: The RM's question in English, including any named product, e.g. "car loan interest rate".
        customer_profile: Optional details that change the answer, e.g. "senior citizen", "salaried, 20 lakh".

    Returns:
        A dict with bank, answer (short text with figures), verification ("official" = the bank's own
        website was a source, "third_party" = only other sites, "not_found"), source and source_url.
    """
    name = _canonical(bank or "")
    if not name or "baroda" in name.lower():
        return {"error": "For Bank of Baroda products use search_bob_products."}
    prompt = LOOKUP_PROMPT.format(today=dt.date.today().isoformat(), bank=name, question=question,
                                  profile=customer_profile or "general",
                                  domains=", ".join(OFFICIAL_DOMAINS.get(name, [f"{name}'s official .bank.in site"])))
    r = _search_bank(name, question, customer_profile, prompt=prompt)
    if "search error" in r["text"]:
        return {"error": f"Live search for {name} failed temporarily. Tell the RM and offer to try again."}
    return {
        "bank": name, "question": question, "customer_profile": customer_profile,
        "answer": r["text"] if r["verification"] != "not_found" else "not found",
        "verification": r["verification"], "source": r["source"], "source_url": r["source_url"],
        "searched_on": dt.date.today().isoformat(),
        "note": "Live public web data; may be outdated. 'third_party' means the bank's own site was not a source.",
    }
