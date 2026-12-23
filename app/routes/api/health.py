from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ... import config, db
from ...logging_setup import current_request_id

router = APIRouter(tags=["health"])


@router.get("/health")
def health(request: Request):
    mode = config.app_mode()
    try:
        conn = db.connect()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT 1 AS ok")
                cur.fetchone()
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - health must report DB outage, not leak details
        rid = current_request_id(request)
        return JSONResponse(
            status_code=503,
            content={
                "status": "unavailable",
                "database": "unavailable",
                "mode": mode,
                "error": {
                    "code": "DATABASE_UNAVAILABLE",
                    "message": "Database is unavailable",
                },
                "request_id": rid,
            },
        )
    return {"status": "ok", "database": "ok", "mode": mode}
