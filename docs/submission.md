# Prototype submission: RM-Sahayak (Team Prism)

## Links
- Working prototype: https://rm-sahayak-559119174925.us-central1.run.app (Chrome, tap the mic, earphones; rate admin at `/admin`)
- GitHub: https://github.com/sagarhiwale88/rm-sahayak (public)
- Demo video: https://youtu.be/c4fU9t5v7sE
- Deck PDF: `docs/RM-Sahayak_Prototype_Deck.pdf`

---

## 1. Prototype brief (what we built and who it helps)

RM-Sahayak is a real-time, voice-to-voice assistant for bank Relationship Managers, built on Gemini Live (Vertex AI)
and Google ADK, live on Cloud Run. An RM in a client meeting, at a branch counter or on the road asks out loud in the
language they think in (English, Hindi, Marathi, Bengali, Assamese or Hinglish) and hears the answer in the same
language within seconds. Numbers come from an internal Rate Card API (106 versioned rate tables in Firestore, with
effective dates and a change log); features, eligibility and documents come from a RAG index of 643 Bank of Baroda
pages; competitor rates come live from Google Search, each figure marked "official site" or "online source". It then
acts: it creates or updates the lead and next follow-up in a Firestore CRM, but only after reading the details back
and hearing the RM say "yes". Latency is shown on screen for every turn. It helps branch, field and phone-banking RMs
answer clients on the spot instead of "I'll get back to you", and never lose a follow-up.

**Live internal product API (judges' feedback):** every Bank of Baroda rate the agent speaks comes from the internal
Rate Card API, not from scraped pages. A rate changed through the API is versioned, written to an audit log and quoted
on the very next question. Verify it read-only: rate search
https://rm-sahayak-559119174925.us-central1.run.app/internal/rates?q=senior%20citizen%20fd%201%20year and the audit log
of our live rate-change test https://rm-sahayak-559119174925.us-central1.run.app/internal/rates/term_deposits-01/history

## 2. Build journey (how it developed / what we learned)

We started with a simple question: can an RM get an exact, sourced rate answer by voice in under a few seconds? Day 1
was the knowledge base: the bank's site blocks crawlers, so we saved pages from the browser and built a pipeline to
clean, chunk and embed them, growing from 66 to 650 pages. Scaling up taught us our first lesson: with 5× more pages,
product pages (sometimes with year-old rates) began outranking the official rate card, so we fixed retrieval ranking
and filtered 1,000 menu and banner chunks. After shortlisting, the judges asked us to move beyond scraped pages, so we
turned the rate pages into a structured, versioned internal Rate Card API; changing a rate in the admin page now
changes the agent's next answer. Live testing taught us the rest: an RM's "haan" must go straight to the save step
(we once lost a lead between read-back and confirmation), updates must add to one lead's history instead of creating
duplicates, and a plain "stop" must interrupt while "bye" ends the session. The biggest learning: trust comes from
showing the source, the effective date and asking before acting, not just from a fast answer.
