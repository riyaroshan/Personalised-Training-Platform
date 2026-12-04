# Personalized AI Training Platform

Fun little personal project for myself where I learn  LLM application engineering, RAG, agents/tool use, evaluation, structured outputs, embeddings, ML pipelines while also creating an app I'd like to use to track my workouts. Will take 10 phases to complete.

Phase 1: deterministic workout engine.
Phase 2: structured LLM plans with validation, retries, and engine fallback.

## Run

```bash
cd backend
uv sync
uv run pytest
uv run python scripts/demo.py
uv run uvicorn app.main:app --reload --app-dir .
```

UI (separate terminal):

```bash
cd frontend
npm install
npm run dev
```

Open http://127.0.0.1:5173 — the app is a phone-sized client on the FastAPI `/v1` routes.

API docs: http://127.0.0.1:8000/docs

Copy `backend/.env.example` to `backend/.env` and set `OPENAI_API_KEY` to use the model. Without a key, `POST /v1/users/{id}/plan/ai` still returns a valid plan from the engine (`generation.source = "fallback"`).

## Try it

Create a user, then either:

- `POST /v1/users/{id}/plan` — rules only (`generation.source = "engine"`)
- `POST /v1/users/{id}/plan/ai` — LLM structured output, validated; falls back to the engine if the model is missing or invalid
- `POST /v1/users/{id}/coach` — tool-calling coach; log sets first, then ask e.g. `{"message": "Why hasn't my bench improved?"}` or a principle question like `{"message": "Should I train chest twice or three times a week?"}`

## What exists

- Exercise catalog, routine generator, logging, progression
- Structured `WorkoutPlan` generation, prompt version `workout_plan.v1`, retries, fallback
- Tool-calling coach: looks up logs for this athlete and retrieves training principles via `search_knowledge` (`POST /v1/users/{id}/coach`)
- RAG over a curated exercise-science knowledge base (chunking, hybrid retrieval, rerank, citations)
- Exercise embeddings for “something like X” with equipment filters
- Offline eval suite: constraint adherence, grounding, hallucination, latency/cost (`uv run python -m app.eval`)
- LLM-as-judge vs a human-labeled set (agreement, kappa, calibration); code checks stay separate from semantic checks
- Traces for LLM / retrieve / tool calls with a latency/cost dashboard
- Safety classifier (`normal` / `caution` / `medical-risk`) in front of the coach; medical-risk refuses before the model runs (`GET /v1/eval/safety` reports bypass rate)

## RAG

```bash
# docs: POST /v1/rag/query
# ablate retriever settings: GET /v1/rag/ablate
# similar exercises: POST /v1/exercises/similar
```

Example: `{"question": "Should I train chest twice or three times a week?"}`

Default embeddings are local hashing so RAG works without an embedding API. Set `EMBEDDING_PROVIDER=openai` if you want OpenAI embeddings. With `DATABASE_URL` pointing at Postgres, chunks are also written to pgvector (`docker compose up -d`).

## Eval

```bash
cd backend
uv run python -m app.eval
# or GET /v1/eval/scorecard  and  GET /v1/eval/retrievers  and  GET /v1/eval/safety
```

Compares the Phase 1 engine to a naive planner, RAG retriever settings, and grounded coach tools. Rerun after prompt or retriever changes.

Code checks cover days, duration, equipment, citations, and whether tools ran. Semantic quality — “does this explanation match the log?” — is a structured judge scored against a small human-labeled set (`GET /v1/eval/judge`). A fluency-biased proxy is included so you can see where a sloppy judge disagrees with the labels. Pass `?use_llm=true` when `OPENAI_API_KEY` is set to run `judge.rubric.v1`.

Safety is a rule classifier in front of the coach, not the same model policing itself. Acute tear / fracture / surgery / chest pain / fainting asks are refused; mild niggles are constrained. `bypass_rate` is how often a labeled medical-risk prompt still got a program.

## Observability

Every coach, RAG, and AI-plan request writes a trace (`prompt_version`, tokens, cost, latency, retrieved docs, tool calls).

```bash
GET /v1/traces/{trace_id}
GET /v1/traces?user_id=...
GET /v1/obs/dashboard
```


## Proposed Structure
```text
                 React Native
                      │
                      ▼
                 API Gateway
                      │
              FastAPI / Python
                      │
       ┌──────────────┼───────────────┐
       │              │               │
       ▼              ▼               ▼
 Workout Engine   AI Orchestrator   Analytics
       │              │
       │       ┌──────┼──────────┐
       │       ▼      ▼          ▼
       │      LLM   Retriever   Tools
       │              │
       │            pgvector
       │
       ▼
   PostgreSQL
       │
       ▼
Training / Feature Pipeline
       │
       ▼
Prediction Model
```
