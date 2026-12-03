# Hands-on Session Notes (26 Nov 2026)
Speaker: Manish Kumar, Customer Engineer / AI Architect, Google Cloud. Host: Hack2skill.
Video: https://www.youtube.com/watch?v=41ibVzOHCtU (57 min). Notes taken from a machine transcript, so model names are as heard: confirm exact IDs in the console.

## 1. Core message
- **Use Gemini Live (speech-to-speech), not an STT → LLM → TTS chain.** A chain adds 300–400 ms per model, with hops between regions, and loses tone and emotion. Gemini Live is one model, with time to first audio of about 500 ms–1 s.
- Use the standard **Live model** (heard as "3.8 Live"). Skip the **"Extended Thinking"** variant: it adds a larger reasoning model behind the scenes, and he said hackathon use cases won't need it.
- Available in **both Google AI Studio and Google Cloud (Vertex AI)**.
- **Not available to us:** live avatar and cloned voices, which are only for allowlisted strategic customers. All languages and stock voices are available.
- **Region:** use **us-central1**. India → US adds about 250 ms, which is fine once the streaming connection is open. An India region is planned, mainly for production BFSI customers.

## 2. Capabilities shown in demos
| Demo | What it shows | Relevance to RM-Sahayak |
|---|---|---|
| Shopify Sidekick | The model looks at the screen and guides the user | — |
| Insurance claim (first notice of loss) | **Video input**: frames from the camera; the model asks to come closer | Optional extra: the RM shows a competitor's offer letter or brochure to the camera → instant comparison |
| Clinic front desk (avatar) | Booking flow | — |
| **Bank wealth advisor (CD renewal)** | **Tool calls that change the UI**: rate options pop up as cards and dashboards, and the agent submits the renewal | **Exactly our comparison-card pattern.** Copy this design |
| Debt-collection call (Hinglish) | Natural Hindi–English switching, empathetic tone, easy interruption | Our Hinglish feature: proof that it works out of the box |
| "Jarvis" desktop agent | Tool calls that perform real actions | Our log-note and follow-up tools |

## 3. Google Cloud documentation to follow
Location: **docs.cloud.google.com → Vertex AI / Generative AI → Gemini Live API.**
He called the **Best Practices** page "the most important one". It covers:
- **System instructions:** how to write them well
- **Tool definitions:** follow the documented JSON payload format exactly
- **Crafting effective prompts**
- **Session resumption:** reconnect and continue past the 15–20 minute range
- **Context window compression:** trims the model's memory on long sessions
- **`usage_metadata`:** tokens and audio seconds in and out per turn. Use it for cost and latency tracking
- **Semantic VAD:** built-in detection of when the user has finished speaking, with configurable options
- **Language code:** pin the language, e.g. Indian English or Hindi
- **Voices:** he likes "Despina" and one heard as "Sulafat"; try others
- Troubleshooting section, reference guides and examples

**His tip:** give the Best Practices page URL to your coding agent and tell it to apply everything on it.

**Three "Get started" paths in the docs:**
1. **ADK (Agent Development Kit):** Google's open-source orchestrator, comparable to LangGraph, CrewAI and LlamaIndex. Good for multi-agent setups. ← **our choice**
2. **Raw WebSocket:** plain Python streaming
3. **Google Gen AI SDK:** `from google import genai`

There are **ready-made demo apps on GitHub** linked from the docs. Clone one and iterate.
Other orchestrators are supported via partners: **LiveKit** and **Pipecat** (these can also do phone calls).

He also has a personal GitHub Pages site on optimisation: prompt cards, cost, VAD and noise cancellation, plus an animated architecture section. Hack2skill said they would share the links within about a day; watch the event resources page.

## 4. RAG with Gemini Live (his answer to a participant's question)
- Give Gemini Live a **tool that calls your RAG engine**. The question goes to the RAG engine, which does a top-k search and returns passages; the model summarises them and speaks.
- The whole loop takes **about 1–2.5 seconds**.
- There are GitHub repos in the docs showing **RAG Engine plugged in as a tool inside Gemini Live**.
- → Confirms our plan: BoB pages → chunks → **Vertex AI RAG Engine** → `search_bob_products` tool.

## 5. Use-case and design ideas he raised
- Per-user context: start each session with system instructions about *who* the user is and their history. → For us, load the **client profile** at session start.
- Memory and tool calling for personalisation.
- Fintech and BFSI explicitly mentioned: KYC, scheme explainers, wealth advisory.

## 6. Pricing and credits
- Four billing units: **input audio, input text (including system instructions), output audio, output text.** Keep system instructions short (prompt cards) to save cost.
- **$300 free trial** on a new Google Cloud account (needs a credit card). **$100 credits** go to teams whose ideas are shortlisted.
- Idea submission deadline is still **3 Dec**.

## 7. Changes to our pipeline
1. Model: the Gemini Live model on **Vertex AI, us-central1**; not the extended-thinking variant.
2. Start from an **ADK bidi-streaming sample** from the docs, not from scratch.
3. Implement every **Best Practices** item: session resumption, context compression, `usage_metadata` logging, semantic VAD settings, `en-IN` language code, tool JSON schema.
4. RAG Engine as a tool (top-k ~5) with source URL and date in each result.
5. **UI-changing tool calls** for comparison cards and EMI cards (the wealth-advisor pattern).
6. Hinglish demo moment (the debt-collection demo proves it works).
7. Optional "wow" extra if time allows: show a competitor's offer letter to the camera → Gemini Live reads it → spoken comparison with BoB.
