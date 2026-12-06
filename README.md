# RM-Sahayak

**A real-time, multilingual voice assistant for bank Relationship Managers (RMs), built on Gemini Live and Google Cloud.**
Entry for the *Build with Google Gemini* hackathon (Hack2skill × YourStory × Google Cloud), problem statement PS01.

An RM in a client meeting, at a branch counter or in a car asks a question out loud in the language they think in
(English, Hindi, Marathi, Bengali, Assamese, Hinglish…). RM-Sahayak answers by voice in the same language within about
a second, grounded in the bank's **internal rate cards** and **product knowledge base**, with **live competitor
benchmarks** from Google Search, and then **acts**: it logs the lead and follow-up in the CRM after a spoken read-back.

> **Live demo:** https://rm-sahayak-559119174925.us-central1.run.app (open access during judging; use earphones) · Rate Card admin: `/admin`
>
> **Demo video (2 min):** https://youtu.be/c4fU9t5v7sE

---

## Live internal product API, not web scraping

The judges asked us to *"move beyond public web scraping to live internal product APIs"*. Every Bank of Baroda number
the agent speaks now comes from an **internal Rate Card API**, the same pattern as a bank's core pricing system:

- **106 rate tables** (FD, RD, savings, home/car/personal/education/gold/MSME/agri loans, MCLR/repo/BRLLR, service
  charges) stored in **Firestore**, each with an **effective date**, a **version number** and a **change log**.
- The agent calls `get_rate_card` for every rate question; the answer card on screen shows the table, version and
  effective date. Lookups take about 10 ms (held in memory, refreshed on every change).
- A rate change made through the API (or the `/admin` page, protected by an admin token in Secret Manager) bumps the
  version, is written to the audit log, and is quoted by the agent on the next question. No re-scraping, no re-indexing.
- Competitor comparisons also take Bank of Baroda's side from this API, never from scraped pages.

**Check it yourself (read-only, public during judging):**

| What | Link |
|---|---|
| Search the rate card like the agent does | https://rm-sahayak-559119174925.us-central1.run.app/internal/rates?q=senior%20citizen%20fd%201%20year |
| One table with version and effective date | https://rm-sahayak-559119174925.us-central1.run.app/internal/rates/term_deposits-01 |
| Audit log of live rate changes | https://rm-sahayak-559119174925.us-central1.run.app/internal/rates/term_deposits-01/history |
| All 106 tables | https://rm-sahayak-559119174925.us-central1.run.app/internal/rates |

The audit log shows the live test from 6 Dec 2026: senior citizen 1-year FD changed 6.75% → 7.00% → 6.75%, and in a
new session the agent quoted 7.00% straight after the change. In production, this API is the integration point for the bank's real pricing system:
the agent and its tools stay the same; only the data source behind `/internal/rates` changes.

---

## What it does

| Capability | How |
|---|---|
| **Native voice, sub-second turns, interruptions** | Gemini Live speech-to-speech on Vertex AI via Google ADK bidi-streaming; barge-in clears playback instantly; latency shown on screen for every turn |
| **Vernacular and code-switched speech** | Answers in the language the RM just spoke (tested: English, Hindi, Marathi, Bengali, Assamese, Hinglish) |
| **Cross-language retrieval** | Questions in any language are turned into English queries over English sources, then answered in the RM's language |
| **Internal Rate Card API** | 106 official rate tables (FD, savings, retail/MSME/agri loans, MCLR/repo, service charges) served from Firestore with versions, effective dates and a change log. Change a rate in `/admin` and the agent quotes it on the next question |
| **Product knowledge base (RAG)** | 643 Bank of Baroda pages → 8,274 chunks in Vertex AI RAG Engine for features, eligibility, documents and FAQs; official rate cards ranked first |
| **Competitor intelligence** | `lookup_competitor` (any bank, any product, live) and `compare_with_competitors` (SBI, HDFC, ICICI, Axis, PNB): Google Search grounding per bank, each figure marked *official site* / *online source* / *not found* |
| **Action execution** | Create and update leads with a follow-up log in Firestore; next-5 follow-ups panel; voice "who do I call today?" |
| **Trust and safety** | Sources and effective dates on every card; nothing is written without a spoken read-back and "yes" (enforced on the server); honest comparisons (never cherry-picks a competitor) |
| **Hands-free** | End the session by voice ("bye", "session band karo"); a plain "stop" only interrupts |

## Architecture

```mermaid
flowchart LR
    subgraph Client["RM's phone / laptop (browser)"]
        MIC["Mic 16 kHz PCM<br/>+ echo cancel / noise suppression"]
        SPK["Speaker 24 kHz PCM<br/>barge-in: clear buffer"]
        UI["Transcript · cards · latency chip<br/>follow-ups panel"]
    end

    subgraph CR["Cloud Run · rm-sahayak (FastAPI + Google ADK)"]
        WS["WebSocket /ws<br/>access code"]
        AG["ADK agent<br/>prompt: language, honesty,<br/>read-back rules"]
        T1["get_rate_card"]
        T2["search_bob_products"]
        T3["lookup_competitor<br/>compare_with_competitors"]
        T4["create / update / confirm_lead<br/>get_lead · list_upcoming_followups"]
        T5["calculate_emi · end_session"]
        API["Internal Rate Card API<br/>GET/PATCH /internal/rates · /admin"]
    end

    subgraph GCP["Google Cloud"]
        LIVE["Gemini Live<br/>native audio (Vertex AI)"]
        RAG["Vertex AI RAG Engine<br/>8,274 chunks · text-embedding-005"]
        GS["Gemini + Google Search<br/>grounding (one call per bank)"]
        FS[("Firestore<br/>rate_cards · rate_card_changes · leads")]
        SM["Secret Manager<br/>admin token · access code"]
    end

    MIC -- audio --> WS
    WS -- audio + events --> SPK
    WS -- JSON events --> UI
    WS <--> AG
    AG <--> LIVE
    AG --> T1 & T2 & T3 & T4 & T5
    T1 --> FS
    API --> FS
    T2 --> RAG
    T3 --> GS
    T3 --> RAG
    T4 --> FS
    CR -. secrets .-> SM
```

### Action execution path (example)

```mermaid
sequenceDiagram
    participant RM
    participant Agent as RM-Sahayak (Gemini Live + ADK)
    participant Rates as Rate Card API (Firestore)
    participant CRM as Leads (Firestore)
    RM->>Agent: "Senior citizen FD rate 1 saal ka kya hai?"
    Agent->>Rates: get_rate_card("fixed deposit", "senior citizen", "1 year")
    Rates-->>Agent: term_deposits-01 · 6.75% · w.e.f. 12-11-2026 · v3
    Agent-->>RM: (Hinglish) "1 saal ke liye 6.75% hai, effective 12 November." + card on screen
    RM->>Agent: "Mrs. Rao ke liye lead daalo, 10 lakh FD, Monday call back"
    Agent->>CRM: create_lead(...)  → draft D-3FA9C1 (nothing saved yet)
    Agent-->>RM: "New lead for Mrs. Rao: FD ₹10 lakh, call back Monday 7 Dec. Save karun?"
    RM->>Agent: "Haan"
    Agent->>CRM: confirm_lead(D-3FA9C1)
    CRM-->>Agent: saved L-7D02 + next 5 follow-ups
    Agent-->>RM: "Saved, lead L-7D02." (card turns green, panel updates)
```

## Agent tools

| Tool | Source of truth | Used for |
|---|---|---|
| `get_rate_card` | Internal Rate Card API (Firestore) | Any BoB rate, MCLR/repo, fee: **first stop for numbers** |
| `search_bob_products` | Vertex AI RAG Engine | Features, eligibility, documents, processes; fallback for rates |
| `lookup_competitor` | Gemini + Google Search grounding | One bank's product, rate or fee (any bank) |
| `compare_with_competitors` | RAG (BoB) + Google Search (5 peer banks) | Side-by-side table, honest verdict, pitch points |
| `calculate_emi` | Python | EMI, total interest |
| `create_lead`, `update_lead`, `confirm_lead` | Firestore `leads` | Draft → spoken read-back → save; activity log per lead |
| `get_lead`, `list_upcoming_followups` | Firestore `leads` | Client history; who to call next |
| `end_session` | — | Hands-free end of conversation |

## Repository layout

| Path | Contents |
|---|---|
| `backend/app/` | `main.py` (FastAPI, WebSocket bridge, REST APIs), `agent.py` (prompt + tools), `rates.py` (Rate Card API), `leads.py` (CRM actions), `tools.py` (RAG search, EMI), `compare.py` (competitor search) |
| `frontend/` | Mobile-first web app: mic/speaker AudioWorklets, transcript, cards, latency, follow-ups; `admin.html` for live rate changes |
| `etl/` | Knowledge pipeline: `process_saved_pages.py` → `chunk_pages.py` → `build_manifest.py` → `build_rag_index.py`; `build_rate_cards.py` → Firestore |
| `knowledge_base/bob/` | `pages/` (647 clean Markdown pages), `chunks.jsonl` (RAG chunks), `rate_cards.json` (106 structured tables), `sources.csv` (every page and its status). The raw saved HTML (`saved_html/`, the pipeline's input) is kept offline, not in the repo |
| `Dockerfile`, `.gcloudignore` | Cloud Run container |
| `docs/` | Idea submission, build plan, session notes |

## Run locally

Prerequisites: Python 3.13, `gcloud auth application-default login`, access to the GCP project.

```powershell
py -3.13 -m venv .venv
.venv\Scripts\pip install -r backend\requirements.txt
copy backend\.env.example backend\.env      # fill in project, corpus, model, tokens
cd backend
..\.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

Open <http://localhost:8000> (use earphones) and <http://localhost:8000/admin> for the rate admin.

## Rebuild the knowledge base

```powershell
.venv\Scripts\python etl\process_saved_pages.py     # saved_html -> pages
.venv\Scripts\python etl\chunk_pages.py             # pages -> chunks.jsonl
.venv\Scripts\python etl\build_manifest.py          # sources.csv
.venv\Scripts\python etl\build_rag_index.py --name bob-public-products-v5   # new corpus, switches .env when complete
.venv\Scripts\python etl\build_rate_cards.py --load # rate tables -> Firestore
```

## Deploy (Cloud Run)

```powershell
gcloud run deploy rm-sahayak --source . --region us-central1 `
  --service-account rm-sahayak-run@<project>.iam.gserviceaccount.com `
  --allow-unauthenticated --timeout 3600 --session-affinity --max-instances 3 --memory 1Gi `
  --set-env-vars "GOOGLE_GENAI_USE_VERTEXAI=TRUE,GOOGLE_CLOUD_PROJECT=<project>,GOOGLE_CLOUD_LOCATION=us-central1,RAG_LOCATION=us-central1,RAG_CORPUS_NAME=<corpus>,LIVE_MODEL_ID=<model>,LEADS_STORE=firestore" `
  --set-secrets "RATES_ADMIN_TOKEN=rates-admin-token:latest,ACCESS_CODE=access-code:latest"
```

The service account needs only `roles/aiplatform.user`, `roles/datastore.user`, `roles/logging.logWriter` and
access to the two secrets. `ACCESS_CODE` protects the voice session and the RM's leads on the public URL.

## Internal APIs

| Method | Path | Notes |
|---|---|---|
| GET | `/internal/rates` | All rate tables (summary); `?q=senior citizen fd 1 year` returns the best matches |
| GET | `/internal/rates/{id}` | One table with rows, effective date, version |
| PATCH | `/internal/rates/{id}` | `{row, column, value, effective_date?}` with header `X-Admin-Token`; bumps version, logs change |
| GET | `/internal/rates/{id}/history` | Change log |
| GET | `/api/followups` | Next 5 open follow-ups (header `X-Access-Code` when set) |
| WS | `/ws?code=…` | Voice session: 16 kHz PCM in, 24 kHz PCM out, JSON events (transcripts, tool calls/results, interruptions) |

## Disclaimer
Hackathon prototype built only on publicly available information from Bank of Baroda's website; the "internal" Rate
Card API is a mock of a core pricing system built from those public rate pages. Not affiliated with or endorsed by
the bank. Leads are test data. Competitor figures come from live public web search and may be out of date.
