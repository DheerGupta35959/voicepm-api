# VoicePM API

FastAPI backend for **VoicePM**: upload product documentation (PDF/TXT/MD), process it with background jobs, and query it via text or voice using RAG.

## Tech

- Python + FastAPI (OpenAPI 3.1) + Pydantic v2
- PostgreSQL + pgvector
- Redis + Celery
- OpenAI-compatible API (chat + embeddings + Whisper)

## Local Run

### 1) Prerequisites

- Python 3.10+
- PostgreSQL with `pgvector` available
- Redis

### 2) Install

```bash
python -m venv .venv
python -m pip install -r requirements.txt
```

### 3) Configure env

Copy the example and set values:

```bash
cp .env.example .env
```

Required:

- `DATABASE_URL` (async, `postgresql+asyncpg://...`)
- `DATABASE_URL_SYNC` (sync, `postgresql+psycopg://...`) used by Celery worker
- `REDIS_URL`
- `OPENAI_API_KEY`

### 4) Run API

```bash
uvicorn app.main:app --reload
```

- API docs: http://localhost:8000/docs
- Health: http://localhost:8000/api/health
- Metrics: http://localhost:8000/metrics

### 5) Run Worker

In another shell:

```bash
celery -A app.workers.tasks.celery_app worker -l info
```

## Core Endpoints

- `POST /api/upload` (multipart form: `file`)
- `GET /api/documents`
- `POST /api/query`
- `POST /api/voice/transcribe` (multipart form: `audio`)
- `POST /api/voice/query` (multipart form: `audio`, `documentId`)
- `GET /api/conversations/{conversationId}`

## Render (Free Tier) Deployment

This setup uses:

- 1x Web Service (FastAPI)
- 1x Background Worker (Celery)
- 1x Postgres (Render Managed PostgreSQL)
- 1x Redis (Render Managed Redis)

### 1) Create managed services

1. Create **PostgreSQL** instance.
2. Create **Redis** instance.

### 2) Enable pgvector in Postgres

Connect to the Render Postgres (from Render dashboard credentials) and run:

```sql
CREATE EXTENSION IF NOT EXISTS vector;
```

The API also attempts to create this on startup, but it’s best to ensure it exists.

### 3) Create the Web Service (API)

In Render, create a **Web Service** from this repo.

Build command:

```bash
python -m pip install -r requirements.txt
```

Start command:

```bash
uvicorn app.main:app --host 0.0.0.0 --port $PORT
```

Environment variables (set in Render dashboard):

- `ENVIRONMENT=production`
- `DATABASE_URL` = use Render Postgres internal URL, but with `postgresql+asyncpg://...`
- `DATABASE_URL_SYNC` = use Render Postgres internal URL, but with `postgresql+psycopg://...`
- `REDIS_URL` = Render Redis URL
- `OPENAI_API_KEY`
- (optional) `OPENAI_BASE_URL`, `OPENAI_CHAT_MODEL`, `OPENAI_EMBEDDING_MODEL`, `OPENAI_WHISPER_MODEL`

### 4) Create the Background Worker (Celery)

Create a **Background Worker** from the same repo.

Build command:

```bash
python -m pip install -r requirements.txt
```

Start command:

```bash
celery -A app.workers.tasks.celery_app worker -l info
```

Set the same environment variables as the Web Service (`DATABASE_URL_SYNC`, `REDIS_URL`, `OPENAI_API_KEY`, etc).

### 5) Verify

1. Open the Web Service URL and load `/docs`
2. Upload a document via `POST /api/upload`
3. Watch worker logs to confirm processing (`Processed document_id=...`)
4. Query via `POST /api/query`

## Tests

Integration tests require Postgres env vars:

- `DATABASE_URL`
- `DATABASE_URL_SYNC`

Run:

```bash
pytest -q
```
