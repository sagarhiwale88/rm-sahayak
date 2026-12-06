"""Web server: serves the RM-Sahayak page and bridges browser audio <-> Gemini Live (via ADK).

Browser -> server (WebSocket /ws):
    binary frame  = microphone audio, 16-bit PCM mono, 16 kHz
    text frame    = JSON {"type": "text", "text": "..."}  (typed question, optional)
Server -> browser:
    binary frame  = agent voice, 16-bit PCM mono, 24 kHz
    text frame    = JSON events: transcript / tool_call / tool_result / interrupted / turn_complete / error
"""
import asyncio
import json
import logging
import os
import uuid
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from fastapi import FastAPI, Header, HTTPException, WebSocket, WebSocketDisconnect  # noqa: E402
from fastapi.responses import FileResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from google.adk.agents import LiveRequestQueue  # noqa: E402
from google.adk.agents.run_config import RunConfig, StreamingMode, ToolThreadPoolConfig  # noqa: E402
from google.adk.runners import InMemoryRunner  # noqa: E402
from google.genai import types  # noqa: E402

from .agent import root_agent  # noqa: E402
from . import rates  # noqa: E402
from .leads import list_upcoming_followups  # noqa: E402
from pydantic import BaseModel  # noqa: E402
from .tools import is_transient  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("rm-sahayak")

APP_NAME = "rm_sahayak"
FRONTEND = Path(__file__).resolve().parents[2] / "frontend"
VOICE = os.getenv("LIVE_VOICE", "")

app = FastAPI(title="RM-Sahayak")


@app.on_event("startup")
async def warm_caches():
    """Load the rate tables before the first question, so no RM waits for the Firestore read."""
    async def load():
        try:
            await asyncio.to_thread(rates.tables, True)
            log.info("rate card cache warmed (%d tables)", len(rates.tables()))
        except Exception as e:  # the first question will retry
            log.warning("rate card warm-up failed: %s", e)
    asyncio.create_task(load())
runner = InMemoryRunner(app_name=APP_NAME, agent=root_agent)


TRANSCRIBE_LANGS = [c for c in os.getenv(
    "TRANSCRIBE_LANGS", "en-IN,hi-IN,mr-IN,bn-IN,as-IN,ta-IN,te-IN,kn-IN,gu-IN,pa-IN,ml-IN,or-IN").split(",") if c]


def _transcription_config() -> types.AudioTranscriptionConfig:
    return types.AudioTranscriptionConfig(language_codes=TRANSCRIBE_LANGS) if TRANSCRIBE_LANGS \
        else types.AudioTranscriptionConfig()


def run_config() -> RunConfig:
    speech = None
    if VOICE:
        speech = types.SpeechConfig(
            voice_config=types.VoiceConfig(prebuilt_voice_config=types.PrebuiltVoiceConfig(voice_name=VOICE))
        )
    return RunConfig(
        streaming_mode=StreamingMode.BIDI,
        response_modalities=["AUDIO"],
        speech_config=speech,
        # On-screen transcripts: hint the supported Indian languages so speech-to-text does not guess
        # an unrelated language from background audio.
        input_audio_transcription=_transcription_config(),
        output_audio_transcription=_transcription_config(),
        # Long meetings: every turn's audio and tool results stay in context and slow the first reply,
        # so trim old turns early (the model keeps recent turns; leads are safe in Firestore).
        context_window_compression=types.ContextWindowCompressionConfig(
            trigger_tokens=int(os.getenv("CONTEXT_TRIGGER_TOKENS", "32000")),
            sliding_window=types.SlidingWindow(target_tokens=int(os.getenv("CONTEXT_TARGET_TOKENS", "16000"))),
        ),
        tool_thread_pool_config=ToolThreadPoolConfig(max_workers=4),
        # Speech detection tuned for RMs in noisy places: end the turn soon after the RM stops talking
        # (faster replies), but need clearer speech to START a turn, so background chatter, traffic or a
        # TV does not barge in. VAD_SILENCE_MS can be raised if RMs get cut off during natural pauses.
        realtime_input_config=types.RealtimeInputConfig(
            automatic_activity_detection=types.AutomaticActivityDetection(
                start_of_speech_sensitivity=types.StartSensitivity.START_SENSITIVITY_LOW,
                end_of_speech_sensitivity=types.EndSensitivity.END_SENSITIVITY_HIGH,
                prefix_padding_ms=200,
                silence_duration_ms=int(os.getenv("VAD_SILENCE_MS", "600")),
            )
        ),
    )


@app.get("/")
async def index():
    return FileResponse(FRONTEND / "index.html")


@app.get("/admin")
async def admin_page():
    """Rate Card admin: edit a rate live (saving needs RATES_ADMIN_TOKEN)."""
    return FileResponse(FRONTEND / "admin.html")


@app.get("/health")  # Cloud Run reserves paths ending in "z", so /healthz only works locally
@app.get("/healthz")
async def healthz():
    return {"ok": True, "model": root_agent.model}


# Access code: when ACCESS_CODE is set (public deployment), the voice session and the RM's data need it,
# so a leaked link cannot run up Gemini usage. Public bank rate tables stay readable.
ACCESS_CODE = os.getenv("ACCESS_CODE", "")


def _code_ok(code: str | None) -> bool:
    return not ACCESS_CODE or (code or "") == ACCESS_CODE


@app.get("/api/config")
def config():
    return {"access_code_required": bool(ACCESS_CODE)}


@app.get("/api/followups")
def followups(x_access_code: str = Header(default="")):
    """Next 5 open follow-ups, shown on screen when the page opens (sync: runs in a worker thread)."""
    if not _code_ok(x_access_code):
        raise HTTPException(401, "Access code required")
    return list_upcoming_followups(5)


# ---------------- Internal Rate Card API (mock of the bank's core pricing system) ----------------
RATES_ADMIN_TOKEN = os.getenv("RATES_ADMIN_TOKEN", "")


class RateUpdate(BaseModel):
    row: int
    column: str
    value: str
    effective_date: str = ""
    changed_by: str = "admin"


@app.get("/internal/rates")
def rates_list(q: str = ""):
    """All rate tables (summary), or the best matches for ?q=..."""
    if q:
        return {"query": q, "tables": rates.search(q, limit=3), "store": rates.store_label()}
    return {"tables": rates.summaries(), "store": rates.store_label()}


@app.get("/internal/rates/{table_id}")
def rates_get(table_id: str):
    t = rates.get_table(table_id)
    if not t:
        raise HTTPException(404, f"No rate table {table_id}")
    return t


@app.get("/internal/rates/{table_id}/history")
def rates_history(table_id: str):
    return {"table_id": table_id, "changes": rates.history(table_id)}


@app.patch("/internal/rates/{table_id}")
def rates_update(table_id: str, body: RateUpdate, x_admin_token: str = Header(default="")):
    """Change one rate (admin only). The agent quotes the new figure on the next question."""
    if not RATES_ADMIN_TOKEN or x_admin_token != RATES_ADMIN_TOKEN:
        raise HTTPException(403, "Admin token missing or wrong (set RATES_ADMIN_TOKEN on the server).")
    try:
        return rates.update_cell(table_id, body.row, body.column, body.value, body.effective_date, body.changed_by)
    except KeyError as e:
        raise HTTPException(400, str(e))


@app.websocket("/ws")
async def ws_endpoint(ws: WebSocket):
    await ws.accept()
    if not _code_ok(ws.query_params.get("code")):
        await ws.close(code=4401, reason="access code required")  # the page asks for the code again
        return
    user_id = f"rm-{uuid.uuid4().hex[:8]}"
    session = await runner.session_service.create_session(app_name=APP_NAME, user_id=user_id)
    queue = LiveRequestQueue()
    log.info("session started %s", user_id)

    async def browser_to_agent():
        while True:
            msg = await ws.receive()
            if msg.get("type") == "websocket.disconnect":
                break
            if msg.get("bytes"):
                queue.send_realtime(types.Blob(data=msg["bytes"], mime_type="audio/pcm;rate=16000"))
            elif msg.get("text"):
                data = json.loads(msg["text"])
                if data.get("type") == "text" and data.get("text", "").strip():
                    queue.send_content(types.Content(role="user", parts=[types.Part(text=data["text"])]))

    async def agent_to_browser():
        # Reconnect to Gemini Live if the network resets the connection (common on some Wi-Fi/ISPs).
        failures = 0
        while True:
            try:
                async for ev in runner.run_live(session=session, live_request_queue=queue, run_config=run_config()):
                    failures = 0
                    await forward(ev)
                return  # live flow ended normally
            except (WebSocketDisconnect, asyncio.CancelledError):
                raise
            except Exception as e:
                failures += 1
                if not is_transient(e) or failures > 4:
                    raise
                log.warning("live connection dropped (%s); reconnecting (attempt %d)", type(e).__name__, failures)
                await ws.send_text(json.dumps({"type": "reconnecting"}))
                await asyncio.sleep(0.5 * failures)

    async def forward(ev):
        """Send one ADK event to the browser as audio bytes or a JSON message."""
        if ev.error_code or ev.error_message:
            await ws.send_text(json.dumps({"type": "error", "message": ev.error_message or ev.error_code}))
        if ev.interrupted:
            await ws.send_text(json.dumps({"type": "interrupted"}))
        if ev.input_transcription and ev.input_transcription.text:
            await ws.send_text(json.dumps({"type": "transcript", "role": "user",
                                           "text": ev.input_transcription.text,
                                           "final": bool(ev.input_transcription.finished)}))
        if ev.output_transcription and ev.output_transcription.text:
            await ws.send_text(json.dumps({"type": "transcript", "role": "agent",
                                           "text": ev.output_transcription.text,
                                           "final": bool(ev.output_transcription.finished)}))
        if ev.content and ev.content.parts:
            for p in ev.content.parts:
                if p.inline_data and p.inline_data.mime_type and p.inline_data.mime_type.startswith("audio/"):
                    await ws.send_bytes(p.inline_data.data)
                elif p.function_call:
                    await ws.send_text(json.dumps({"type": "tool_call", "name": p.function_call.name,
                                                   "args": p.function_call.args or {}}, default=str))
                elif p.function_response:
                    await ws.send_text(json.dumps({"type": "tool_result", "name": p.function_response.name,
                                                   "result": p.function_response.response}, default=str))
        if ev.turn_complete:
            await ws.send_text(json.dumps({"type": "turn_complete"}))

    tasks = [asyncio.create_task(browser_to_agent()), asyncio.create_task(agent_to_browser())]
    try:
        done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        for t in done:
            if t.exception() and not isinstance(t.exception(), WebSocketDisconnect):
                log.exception("session error", exc_info=t.exception())
                try:
                    await ws.send_text(json.dumps({"type": "error", "message": str(t.exception())[:300]}))
                except Exception:
                    pass
    finally:
        queue.close()
        for t in tasks:
            t.cancel()
        log.info("session ended %s", user_id)


app.mount("/static", StaticFiles(directory=FRONTEND), name="static")
