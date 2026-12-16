"""PostgreSQL connection helpers shared by place maintenance commands."""

import os
from env_loader import required_secret

import psycopg2


def connect_from_environment():
    """Use the PostgreSQL environment contract used by production services."""
    return psycopg2.connect(
        dbname=os.getenv("POSTGRES_DB", "hoja"),
        user=os.getenv("POSTGRES_USER", "postgres"),
        password=required_secret("POSTGRES_PASSWORD"),
        host=os.getenv("POSTGRES_HOST", "127.0.0.1"),
        port=int(os.getenv("POSTGRES_PORT", "5432")),
    )
