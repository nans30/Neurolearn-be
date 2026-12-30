# Neuro Learn AI — Backend Architecture

## Style: Modular Monolith + Async Workers

- **Web API (`app/main.py`, `app/api/v1/`)**: FastAPI serves versioned REST endpoints (`/api/v1`) and SSE streams.
- **Core (`app/core/`)**: Centralized settings, async SQLAlchemy 2.0 database engine/mixins, async Redis client, structured logging with `X-Request-ID`, and unified exception handling.
- **Domain Modules (`app/modules/`)**: Added strictly by phase (`router -> service -> repository -> model`). Business logic never lives inside route handlers.
- **Integrations (`app/integrations/`)**: Provider abstractions for AI (LLM, Embedding, STT, TTS, OCR), S3-compatible object storage, and hybrid search.
- **Workers (`app/workers/`)**: Celery workers backed by Redis for idempotent document ingestion, OCR/transcription, chunking, embedding, and long-running generations.

## Core Engineering Rules
1. **Workspace Isolation**: Every workspace-owned table and vector query filters by `workspace_id` after verifying user authorization.
2. **Deterministic Non-AI Decisions**: Objective quiz scoring, historical concept mastery estimation, and study planner scheduling use deterministic algorithms.
3. **Database Migrations Only**: All schema changes go through Alembic (`alembic/versions/`).
