import os

import psycopg

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS progress_jobs (
        id uuid PRIMARY KEY,
        last_sequence bigint NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS progress_events (
        job_id uuid NOT NULL REFERENCES progress_jobs(id),
        sequence bigint NOT NULL,
        event_id uuid NOT NULL,
        progress integer NOT NULL CHECK (progress BETWEEN 0 AND 100),
        PRIMARY KEY (job_id, sequence),
        UNIQUE (job_id, event_id)
    )""",
)

if __name__ == "__main__":
    url = os.environ.get("MIGRATION_DATABASE_URL")
    if not url:
        raise SystemExit("MIGRATION_DATABASE_URL is required")
    with psycopg.connect(url, connect_timeout=5) as conn:
        for statement in SCHEMA:
            conn.execute(statement)
