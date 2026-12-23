import re
from datetime import date

from fastapi.responses import JSONResponse

from ...errors import AppError
from ...serializers import to_jsonable

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def json_response(data, status_code: int = 200) -> JSONResponse:
    return JSONResponse(content=to_jsonable(data), status_code=status_code)


def parse_required_date(value: str | None, field: str) -> date:
    parsed = parse_date_param(value, field, required=True)
    if parsed is None:
        raise AppError(400, "INVALID_DATE", f"{field} is required in YYYY-MM-DD format")
    return parsed


def parse_date_param(value, field: str, *, required: bool = True) -> date | None:
    text = value.strip() if isinstance(value, str) else ""
    if value is None or (isinstance(value, str) and not text):
        if required:
            raise AppError(
                400, "INVALID_DATE", f"{field} is required in YYYY-MM-DD format"
            )
        return None
    if not text or not _DATE_RE.match(text):
        raise AppError(
            400, "INVALID_DATE", f"{field} must be a valid date in YYYY-MM-DD format"
        )
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise AppError(
            400, "INVALID_DATE", f"{field} must be a valid date in YYYY-MM-DD format"
        ) from exc
