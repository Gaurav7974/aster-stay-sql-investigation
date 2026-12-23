"""Create the configured database if needed and apply db/schema.sql.

Run:  python -m db.init
This never drops or deletes existing tables or data.
"""

import re
import sys
from pathlib import Path

from app import config, db

SCHEMA_PATH = Path(__file__).with_name("schema.sql")
_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9_]+$")


def schema_statements() -> list[str]:
    sql = SCHEMA_PATH.read_text(encoding="utf-8")
    lines = [line for line in sql.splitlines() if not line.strip().startswith("--")]
    return [stmt.strip() for stmt in "\n".join(lines).split(";") if stmt.strip()]


def ensure_database(database: str | None = None) -> str:
    name = database or config.db_config()["database"]
    if not _IDENTIFIER_RE.match(name):
        raise ValueError(f"Unsafe database name: {name!r}")
    conn = db.connect(use_database=False, autocommit=True)
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW DATABASES LIKE %s", (name,))
            if cur.fetchone() is None:
                cur.execute(
                    f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci"
                )
    finally:
        conn.close()
    return name


def apply_schema(conn) -> None:
    with conn.cursor() as cur:
        for statement in schema_statements():
            cur.execute(statement)
    conn.commit()


def init_database(database: str | None = None) -> str:
    name = ensure_database(database)
    conn = db.connect(database=name)
    try:
        apply_schema(conn)
    finally:
        conn.close()
    return name


def main() -> int:
    try:
        name = init_database()
    except Exception as exc:  # noqa: BLE001 - CLI boundary prints friendly error
        print(f"Database initialisation failed: {exc}", file=sys.stderr)
        return 1
    print(f"Schema ready in database `{name}`.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
