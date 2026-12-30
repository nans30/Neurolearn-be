# Neuro Learn AI — Backend (`Neurolearn-be`)

Modular Monolith backend built with **FastAPI**, **SQLAlchemy 2.0**, **Alembic**, **PostgreSQL + pgvector**, **Redis**, and **Celery**.

## Laptop-Friendly Local Setup (Low RAM & Drive `D:` Storage)

Instead of heavy Docker Desktop, this repo supports native **PostgreSQL 18 + pgvector + Redis 8 inside WSL2 Ubuntu** (capped via `%USERPROFILE%\.wslconfig` at 1.5 GB RAM / 2 cores, using ~76 MB disk) and keeps all Python virtual environments & caches on Drive `D:`.

1. **Create virtual environment & install packages on Drive `D:`:**
   ```powershell
   cd D:\Neuro-Learn\Neurolearn-be
   $env:PIP_CACHE_DIR = "D:\Neuro-Learn\.cache\pip"
   py -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -e ".[dev]"
   ```
2. **Configure environment:**
   ```powershell
   Copy-Item .env.example .env
   ```
3. **Start / stop lightweight local PostgreSQL (`pgvector`) + Redis (WSL2):**
   ```powershell
   # Start before coding
   powershell -ExecutionPolicy Bypass -File .\scripts\infra-up.ps1

   # Stop after coding (releases 100% WSL2 RAM back to Windows)
   powershell -ExecutionPolicy Bypass -File .\scripts\infra-down.ps1
   ```
   *(Optional: `docker compose up -d postgres redis minio` is also available for Docker environments, or point `.env` to Neon/Supabase + Upstash + Cloudflare R2.)*
4. **Apply database migrations:**
   ```powershell
   .\.venv\Scripts\alembic.exe upgrade head
   ```
5. **Run API server:**
   ```powershell
   .\.venv\Scripts\uvicorn.exe app.main:app --reload --port 8000
   ```
6. **Verify:**
   - Liveness: `GET http://127.0.0.1:8000/api/v1/health`
   - Readiness: `GET http://127.0.0.1:8000/api/v1/health/ready`
   - OpenAPI Docs: `http://127.0.0.1:8000/docs`

## Quality Checks
```powershell
.\.venv\Scripts\ruff.exe check app tests
.\.venv\Scripts\pytest.exe -v
```
