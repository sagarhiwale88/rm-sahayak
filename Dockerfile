# RM-Sahayak: Cloud Run container (FastAPI + Google ADK + Gemini Live on Vertex AI)
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PORT=8080 TZ=Asia/Kolkata
# India time for follow-up dates, "today" in the prompt and log timestamps
RUN apt-get update && apt-get install -y --no-install-recommends tzdata && rm -rf /var/lib/apt/lists/*
WORKDIR /app

COPY backend/requirements.txt backend/requirements.txt
RUN pip install -r backend/requirements.txt

# Layout matches the repo: backend/app/main.py serves ../../frontend; rates.py falls back to the JSON copy.
COPY backend/app backend/app
COPY frontend frontend
COPY knowledge_base/bob/rate_cards.json knowledge_base/bob/rate_cards.json

WORKDIR /app/backend
# One worker: live voice sessions keep state in memory (Cloud Run scales by instances instead).
CMD exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT} --workers 1 --ws-ping-interval 20 --ws-ping-timeout 30
