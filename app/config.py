"""Read on demand, so tests can override env without re-importing."""

import os
from datetime import timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import unquote, urlparse

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env", override=False)

APP_NAME = "Aster Stay Support Lab"

TAX_RATE = Decimal("0.12")
IST = timezone(timedelta(hours=5, minutes=30))

VALID_GATEWAY_MODES = ("success", "decline", "timeout_after_charge")
VALID_APP_MODES = ("lab", "demo")


def _env(name: str, default: str = "") -> str:
    value = os.getenv(name)
    return default if value is None or value.strip() == "" else value.strip()


def app_mode() -> str:
    mode = _env("APP_MODE", "lab").lower()
    if mode not in VALID_APP_MODES:
        raise RuntimeError(f"APP_MODE must be one of {VALID_APP_MODES}, got {mode!r}")
    return mode


def is_demo() -> bool:
    return app_mode() == "demo"


def db_config() -> dict:
    url = _env("MYSQL_URL") or _env("DATABASE_URL")
    if url and not _env("DB_HOST"):
        parsed = urlparse(url)
        return {
            "host": parsed.hostname or "127.0.0.1",
            "port": parsed.port or 3306,
            "user": unquote(parsed.username or "hotel_app"),
            "password": unquote(parsed.password or ""),
            "database": _env("DB_NAME") or parsed.path.lstrip("/") or "hotel_lab",
        }
    return {
        "host": _env("DB_HOST", "127.0.0.1"),
        "port": int(_env("DB_PORT", "3306")),
        "user": _env("DB_USER", "hotel_app"),
        "password": os.getenv("DB_PASSWORD", ""),
        "database": _env("DB_NAME", "hotel_lab"),
    }


def gateway_mode() -> str:
    mode = _env("GATEWAY_MODE", "success").lower()
    if mode not in VALID_GATEWAY_MODES:
        raise RuntimeError(
            f"GATEWAY_MODE must be one of {VALID_GATEWAY_MODES}, got {mode!r}"
        )
    return mode


def gateway_delay_ms() -> int:
    return max(0, int(_env("GATEWAY_DELAY_MS", "0")))


def log_file() -> Path:
    path = Path(_env("LOG_FILE", "logs/app.log"))
    return path if path.is_absolute() else BASE_DIR / path


def seed_reference_date() -> str | None:
    return _env("SEED_REFERENCE_DATE", "") or None


def seed_random_seed() -> int:
    return int(_env("SEED_RANDOM_SEED", "20261222"))
