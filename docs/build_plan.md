# Build Plan — 24 Nov to 6 Dec 2026

Key dates: idea submission closes **3 Dec** · prototype phase ends **6 Dec** · evaluations 7–13 Dec · top teams 15 Dec · Demo Day 18–19 Dec.

**Scope rule:** if behind schedule, cut the CRM layer (days 6–7) first. Never cut the core: voice + RAG + competitor benchmarking.

| Day | Date | Milestone | Done-when (you can test it) | ✔ |
|---|---|---|---|---|
| 0 | 24–25 Nov | Register, submit idea, accounts, project setup | Idea submitted; gcloud logged in; APIs enabled | ☐ |
| 1 | 26 Nov | Knowledge base (attend the hands-on session) | BoB public pages saved (`knowledge_base/bob/sources.csv`), cleaned and chunked (`etl/`), embedded into Vertex AI RAG Engine | ☐ |
| 2 | 27 Nov | Voice hello-world | You talk in the browser and Gemini Live talks back; you can interrupt it | ☐ |
| 3–4 | 28–29 Nov | RM persona + RAG + calculators | 20 test questions answered correctly with sources; EMI matches a bank calculator | ☐ |
| 5 | 30 Nov | Competitor benchmarking | "Compare our home loan with other banks" gives a spoken answer plus a comparison card | ☐ |
| 6 | 1 Dec | Mock CRM + debrief | "I'm meeting Mr. Sharma": profile-aware pitch; spoken notes saved to Firestore | ☐ |
| 7 | 2 Dec | Mobile UX polish | Push-to-talk, hands-free toggle, transcript, cards, Hinglish work on your phone | ☐ |
| 8 | 3 Dec | Deploy to Cloud Run | Public HTTPS link works on your phone over 4G with earphones | ☐ |
| 9 | 4 Dec | Hardening | Latency under ~1.5 s; no hallucinated rates; long sessions don't drop | ☐ |
| 10 | 5 Dec | Submission assets | 1–2 min demo video, architecture diagram, README, public GitHub repo, deck, LinkedIn post | ☐ |
| 11 | 6 Dec | Buffer + submit | Submitted ✅ | ☐ |

## Test question bank (use on days 3–9)
1. What is our home-loan interest rate for a salaried woman borrower?
2. Calculate the EMI on a ₹50 lakh home loan for 20 years.
3. Is a self-employed client with ₹8 lakh annual income eligible for a ₹30 lakh loan?
4. Compare our home-loan rate with SBI, HDFC and ICICI.
5. What are the foreclosure charges on our personal loan?
6. Which credit card should I pitch to a frequent traveller?
7. FD rates for senior citizens for 2 years? Is anyone offering better?
8. Kya personal loan pe processing fee waive ho sakta hai? (Hinglish)
9. I'm meeting Priya Mehta next. What should I pitch her?
10. Note: the client wants a top-up loan and a callback Friday. Draft a follow-up.
11. (Trick) What is our crypto investment product? Expected answer: "We don't offer that", not a made-up product.

## Demo video storyboard (1–2 min)
1. (10s) Hook: an RM in a car gets a client call with a tough rate question.
2. (60s) Live demo: voice question → spoken answer, comparison card, EMI, a natural interruption, a Hinglish switch.
3. (20s) Debrief: spoken notes become a CRM entry and a follow-up draft.
4. (20s) Architecture slide (Gemini Live on Vertex AI, ADK, Vertex AI Search, Cloud Run) and the impact line.
