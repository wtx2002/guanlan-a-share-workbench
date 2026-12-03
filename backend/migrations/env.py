"""Alembic environment. DB URL comes from GUANLAN_DB / config, so the
same migrations run for the app DB and for tests."""
import os
import sys
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import config  # noqa: E402

cfg = context.config
if cfg.config_file_name is not None:
    try:
        fileConfig(cfg.config_file_name)
    except Exception:
        pass


def db_url():
    url = cfg.get_main_option("sqlalchemy.url")
    # config.DB_PATH (env GUANLAN_DB) wins over the ini default.
    return "sqlite:///" + os.path.abspath(config.DB_PATH)


def run_migrations_offline():
    context.configure(url=db_url(), literal_binds=True,
                      dialect_opts={"paramstyle": "named"})
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    engine = create_engine(db_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
