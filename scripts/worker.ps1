# Start lightweight local Celery worker on Windows (--pool=solo uses minimal RAM).
Set-Location (Join-Path $PSScriptRoot "..")
.\.venv\Scripts\celery.exe -A app.workers.celery_app:celery_app worker --loglevel=info --pool=solo
