"""Every connection: UTC + READ COMMITTED."""

import pymysql
from pymysql.cursors import DictCursor

from . import config


def connect(
    *, database: str | None = None, use_database: bool = True, autocommit: bool = False
):
    cfg = config.db_config()
    conn = pymysql.connect(
        host=cfg["host"],
        port=cfg["port"],
        user=cfg["user"],
        password=cfg["password"],
        database=(cfg["database"] if database is None else database)
        if use_database
        else None,
        charset="utf8mb4",
        cursorclass=DictCursor,
        autocommit=autocommit,
        connect_timeout=10,
        read_timeout=60,
        write_timeout=60,
    )
    with conn.cursor() as cur:
        cur.execute(
            "SET SESSION time_zone='+00:00', transaction_isolation='READ-COMMITTED'"
        )
    return conn
