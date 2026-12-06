# Prototype submission: RM-Sahayak (Team Prism)

## Links
- Working prototype: https://rm-sahayak-559119174925.us-central1.run.app (Chrome, tap the mic, earphones; rate admin at `/admin`)
- GitHub: https://github.com/sagarhiwale88/rm-sahayak (public)
- Demo video: https://youtu.be/c4fU9t5v7sE
- Deck PDF: `docs/RM-Sahayak_Prototype_Deck.pdf`

---

## 1. Prototype brief (944 / 1024 characters)

RM-Sahayak is a real-time voice-to-voice assistant for bank Relationship Managers, built on Gemini Live (Vertex AI) and Google ADK, live on Cloud Run. In a client meeting, an RM asks out loud in Hindi, Marathi, English or Hinglish, switching freely, and hears the answer in the same language in about a second. Every rate comes from a live internal Rate Card API (106 versioned tables in Firestore with effective dates and an audit log), not scraped pages: change a rate and the next answer uses it. Features and documents come from a RAG index of 643 bank pages; competitor rates come live via Google Search grounding, marked "official site" or "online source", with an honest comparison. It then acts: creates or updates leads and follow-ups in a Firestore CRM only after a spoken read-back and the RM's "yes". Latency is shown on screen every turn. RMs answer clients on the spot instead of "I'll get back to you" and never lose a follow-up.

**Verify the live internal Rate Card API** (read-only): rate search https://rm-sahayak-559119174925.us-central1.run.app/internal/rates?q=senior%20citizen%20fd%201%20year · audit log of the live rate-change test https://rm-sahayak-559119174925.us-central1.run.app/internal/rates/term_deposits-01/history

## 2. Build journey (964 / 1024 characters)

We began with one question: can an RM get an exact, sourced rate by voice in seconds? The bank's site blocks crawlers, so we saved pages and built a pipeline to clean, chunk and embed them, growing from 66 to 650 pages. Scale taught us lesson one: old product pages began outranking the official rate card, so we fixed ranking and removed 1,000 menu chunks. After shortlisting, judges asked us to move beyond scraping, so we built a versioned internal Rate Card API; an admin change now reaches the next spoken answer. Live testing taught the rest: "haan" must go straight to the save step (we once lost a lead), updates must add to one lead's history, "stop" interrupts while "bye" ends. Tuning showed that more guardrails are not always better: extra language rules and a noise gate made live speech worse, so we kept the simple, measured version. Biggest learning: trust comes from showing the source and effective date and asking before acting, not just speed.
