# Idea Submission — Build with Google Gemini (Hack2skill × YourStory × Google Cloud)

Copy each section into the matching field of the Hack2skill form. Where a field has a character
limit, use the **Short** version. Replace the [bracketed] parts in the Team section.

---

## Project title
**RM-Sahayak: a hands-free voice assistant that gives bank Relationship Managers grounded product answers and live competitor comparisons**

## Problem statement
**PS01: Voice-Powered Enterprise Knowledge & Decision Agent**
(Also fits PS03: Customer & Frontline Voice Agents)

## One-line pitch
A Gemini Live voice assistant in the RM's earphones: ask about any product in English, Hindi or
Hinglish, and get the bank's exact rate with its effective date, a live comparison with other banks,
and a pitch line, while the full table appears on the phone screen.

---

## The problem
**Short (~450 characters)**
Bank Relationship Managers meet clients in the field, often without a laptop. When a client asks
"What's your home-loan rate for me, and how does it compare with SBI?", the RM has to say "I'll get
back to you". Rates and charges change often, live in long web pages and circulars, and are hard
to search on a phone mid-conversation. Clients compare banks openly, but RMs have no quick, reliable
view of competitors. Deals slow down or are lost.

**Detailed**
- A large bank publishes hundreds of products, rate tables and charge schedules, revised every few weeks.
- Finding "senior-citizen FD rate for 444 days" or "personal-loan foreclosure charges" on a phone
  during a meeting is slow, and old pages can show outdated rates.
- Competitor rates sit on other banks' websites and on comparison portals of mixed reliability.
- Typing on a phone in front of a client is awkward. RMs need hands-free answers through their
  earphones, plus a quick visual to glance at.
- Wrong or remembered numbers are a compliance risk. Every figure must be traceable to a source.

## Our solution
**Short (~550 characters)**
RM-Sahayak is a voice-first assistant built on Gemini Live (speech-to-speech) and Google Cloud.
The RM speaks naturally through earphones, in English, Hindi or Hinglish. The agent calls tools on
its own: RAG over the bank's own published product, rate and FAQ pages (Vertex AI RAG Engine), live
competitor benchmarking with Google Search grounding, and an EMI calculator. It speaks a two-sentence
answer with the effective date, and shows a comparison table, sources and pitch points on screen.
Every competitor figure is checked against the websites actually used.

**Detailed: how it works**
1. The RM opens the mobile web app, puts in earphones and taps the mic. They can interrupt at any
   time; Gemini Live's built-in voice activity detection handles turn-taking.
2. Audio streams over WebSocket to a Python backend built on **Google's Agent Development Kit (ADK)**,
   connected to **Gemini 3.8 Live on Vertex AI** (us-central1).
3. The agent decides which tool to call:
   - **`search_bob_products` (RAG):** searches the bank's knowledge base. Official rate cards rank
     above older product pages, and the effective date ("w.e.f.") is read out.
   - **`compare_with_competitors`:** fetches the bank's own figure from the knowledge base and, in
     parallel, runs one **Google-Search-grounded Gemini** query per competitor (default: SBI, HDFC
     Bank, ICICI Bank, Axis Bank, PNB). Each figure is labelled **official site**, **online source**
     (comparison or news site) or **not found**. Numbers are never guessed.
   - **`calculate_emi`:** exact loan maths, so the model never estimates numbers itself.
4. The RM hears a short spoken answer, e.g. *"6.95% for senior citizens on the 444-day deposit,
   effective 12 November 2026."* At the same time, the screen shows the rate table, a side-by-side
   comparison card with the bank's own row highlighted, source links and two or three pitch points.

**Built-in guardrails**
- Product facts come only from tools, never from the model's memory. If a figure isn't found, the
  agent says so and suggests checking the circular.
- Honest comparisons: the agent compares against the *best* competitor figure, says plainly when
  another bank is cheaper, and then pivots to the bank's real strengths. Fees are compared on both
  percentage and cap. It never criticises another bank.
- Third-party competitor figures are spoken as "as per online sources".

## Key features
- Hands-free, natural speech-to-speech conversation with interruption support (Gemini Live)
- English, Hindi and Hinglish, switching mid-conversation
- Grounded answers with source links and effective dates (RAG on the bank's own pages)
- Live competitor comparison with source verification for every figure
- On-screen cards: rate tables, comparison table, EMI breakdown, pitch points
- Silent mode: type a question instead of speaking
- Mobile-first web app (phone and laptop), nothing to install
- Automatic reconnection on unstable mobile networks

## What makes it unique
1. **Built for the employee, not the customer.** Most banking voice bots replace the human. RM
   RM-Sahayak strengthens the trusted human relationship, and is used *inside* a live sales meeting.
2. **Inside knowledge and outside benchmark in one answer.** Internal RAG plus live web competitor
   data gives the RM a data-backed pitch, not just a product fact.
3. **Trust by design.** Every number shows its source and date. Competitor figures carry a
   verification badge, and the agent is instructed to be honest when a competitor is better.
4. **Built for the field.** Earphones-first, under two-sentence voice answers, a screen to glance at,
   Hinglish, and recovery from network drops.

## Data used (public information only)
The prototype's knowledge base is built **only from Bank of Baroda's publicly available website
pages** (product, interest-rate, service-charge and FAQ pages, saved on 27 Nov 2026). No internal,
confidential or customer data is used. Competitor information comes from live public web search.
*This is a personal prototype; it is not affiliated with or endorsed by any bank.*

**Data pipeline:** 66 public pages → cleaned to Markdown (rate tables preserved) → split into
section-aware chunks (big tables split with repeated headers and captions, and each table row also
stored as a sentence so spoken questions match rate rows) → 1,687 chunks embedded with Google's
`text-embedding-005` → **Vertex AI RAG Engine** (serverless mode). Each chunk carries its source URL,
document type and date. The pipeline works for any bank: point it at another bank's pages and rebuild.

## Business impact
- RMs answer most product and comparison questions on the spot: fewer "I'll get back to you"
  moments, faster closures, more cross-sell per meeting.
- Consistent, source-backed answers lower the compliance risk of quoting old or remembered rates.
- New RMs ramp up faster: product knowledge is available in their ear from day one.
- Competitive intelligence becomes a daily habit instead of an occasional exercise.
- Low running cost: the serverless backend scales to zero when idle, and Gemini Live usage is billed
  per minute of conversation.
- Extends to insurance agents, mutual-fund distributors, NBFC field officers and other field-sales teams.

## Technology stack (Google Cloud)
| Layer | Technology |
|---|---|
| Voice (speech-to-speech) | Gemini 3.8 Live on Vertex AI (native audio, semantic VAD, barge-in) |
| Agent orchestration | Google Agent Development Kit (ADK), bidirectional streaming, function calling |
| Knowledge base (RAG) | Vertex AI RAG Engine (serverless) + `text-embedding-005`, source files in Cloud Storage |
| Competitor benchmarking | Gemini 3.5 Flash-Lite with Google Search grounding, plus source-domain verification |
| Backend / hosting | Python (FastAPI + WebSocket), containerised on Cloud Run |
| Frontend | Mobile-first web app: Web Audio worklets (16 kHz mic in, 24 kHz voice out), live transcript, cards |
| Security & cost control | Keys server-side only, access code, instance cap, budget alerts |

## Architecture (text version)
RM's phone (mic + earphones) → WebSocket → Cloud Run (ADK agent) ⇄ Gemini 3.8 Live (Vertex AI) →
tool calls: [Vertex AI RAG Engine: bank's public pages] · [Gemini + Google Search: competitor banks,
in parallel, with verification] · [EMI calculator] → spoken two-sentence answer + on-screen cards
with sources and pitch points.

## Prototype status
**A working prototype is already built and tested end to end:**
- Voice conversation with Gemini 3.8 Live through ADK, including interruptions and Hinglish
- RAG over 66 public bank pages (1,687 chunks). Test questions such as the senior-citizen 444-day FD
  rate, home-loan rate for salaried borrowers, car-loan tenure and education-loan documents return
  the right official page.
- Live comparison against SBI, HDFC Bank, ICICI Bank, Axis Bank and PNB, with official-site
  verification of each figure
- EMI calculator and on-screen cards
- Next: Cloud Run deployment with an access code, broader accuracy testing, and a post-meeting
  voice debrief (notes and follow-up draft) if time allows

## Demo plan (1–2 minute video)
1. An RM between meetings gets a client call: "What's your home-loan rate, and is SBI cheaper?"
2. Spoken question → spoken answer with effective date → comparison card appears with badges and pitch points.
3. Hinglish follow-up and an interruption mid-answer.
4. EMI question → instant breakdown.
5. Architecture slide and impact line.

## Team
- [Your name]: [Your role], [Company], [X] years in [banking / sales / technology]
- [Teammates, if any; team size 1–4]
