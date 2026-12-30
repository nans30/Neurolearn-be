import asyncio
from logging.config import fileConfig

from alembic import context
from app.core.config import get_settings
from app.core.database import Base
from app.modules.adaptive import models as _adaptive_models  # noqa: F401
from app.modules.administration import models as _administration_models  # noqa: F401
from app.modules.analytics import models as _analytics_models  # noqa: F401
from app.modules.assessments import models as _assessment_models  # noqa: F401
from app.modules.auth import models as _auth_models  # noqa: F401
from app.modules.documents import models as _document_models  # noqa: F401
from app.modules.exams import models as _exam_models  # noqa: F401
from app.modules.flashcards import models as _flashcard_models  # noqa: F401
from app.modules.generation import models as _generation_models  # noqa: F401
from app.modules.knowledge import models as _knowledge_models  # noqa: F401
from app.modules.notes import models as _note_models  # noqa: F401
from app.modules.planner import models as _planner_models  # noqa: F401
from app.modules.studio import models as _studio_models  # noqa: F401
from app.modules.tutor import models as _tutor_models  # noqa: F401
from app.modules.users import models as _user_models  # noqa: F401
from app.modules.workspaces import models as _workspace_models  # noqa: F401
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import async_engine_from_config

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def get_database_url() -> str:
    return get_settings().DATABASE_URL


def run_migrations_offline() -> None:
    context.configure(
        url=get_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
    )

    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = get_database_url()

    connectable = async_engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)

    await connectable.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
