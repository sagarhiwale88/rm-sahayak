# RM-Sahayak

A hands-free, voice-first AI assistant for banking Relationship Managers, built on **Gemini Live** and **Google Cloud**.
Entry for the *Build with Google Gemini* hackathon (Hack2skill × YourStory × Google Cloud), problem statement PS01.

> Status: **Day 0, project set up.** Next milestone: voice hello-world (see `docs/build_plan.md`).

## What it does
An RM speaks a question ("What's our home-loan rate for a salaried client with ₹1.2L income, and how does it compare with other banks?"). The agent:
1. Retrieves grounded answers from the bank knowledge base (RAG, Vertex AI Search)
2. Benchmarks competitors from public web data (Google Search grounding)
3. Runs EMI and eligibility calculations (tool calls)
4. Personalises the answer with the client's CRM profile (Firestore)
5. Speaks the answer back in under a second and shows a comparison card with sources

## Architecture
```
Phone (PWA, mic + earphones)
   │ WebSocket (PCM audio)
   ▼
Cloud Run — Python, Google ADK agent + stage state machine
   ⇅ Gemini Live native-audio model (Vertex AI)
   └─ tools: search_bank_kb · google_search · calc_emi · check_eligibility
             · get_client_profile · log_meeting_note / draft_followup
```

## Folder structure
| Folder | Contents |
|---|---|
| `backend/` | Python ADK agent, tools, WebSocket server (Cloud Run service) |
| `frontend/` | Mobile-first web app: mic streaming, audio playback, transcript, cards |
| `knowledge_base/bob/` | Bank of Baroda public pages. **Single source of truth: `saved_html/`** (650 pages saved from the browser). Everything else is generated from it: `pages/` (clean Markdown) → `chunks.jsonl` (RAG chunks) → `rag_files/` (upload copies, not committed). `sources.csv` lists every page with its status (indexed / no_content / not_saved) |
| `etl/` | Data pipeline: `process_saved_pages.py` → `chunk_pages.py` → (next) embedding / RAG Engine upload |
| `knowledge_base/mock_crm/` | Sample client profiles (loaded into Firestore) |
| `docs/` | Idea submission, build plan, setup checklist |

## Disclaimer
Personal prototype built only on publicly available information from Bank of Baroda's website. Not affiliated with or endorsed by the bank. Competitor data comes from public web sources and may be out of date.
