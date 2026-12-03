"""Age of the stored reading of a device, for the parameter view and the gate of "Auf Bus übertragen".

Only informs. The refusal itself stays with the backend (`programming.job.require_recent_reading`, `release_gate`): this module
reads the time stamp and the same constant `BASELINE_MAX_AGE` and never replaces either gate. The rule is the one of the
backend: a reading from the future or without a usable time stamp is not recent, one of exactly 24 hours still is.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

from knxplain.programming.release_gate import BASELINE_MAX_AGE

Row = dict[str, Any]
SECONDS_PER_HOUR = 3600


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _answer(state: str, age: timedelta | None, captured_at: Any) -> Row:
    return {"state": state, "age_hours": None if age is None else round(age.total_seconds() / SECONDS_PER_HOUR, 2),
            "transfer_allowed": state == "fresh", "captured_at": captured_at if isinstance(captured_at, str) else None}


def reading_age(captured_at: Any, now: datetime) -> Row:
    """`state`: fresh (at most `BASELINE_MAX_AGE`), stale (older), missing (no time stamp), invalid (unreadable, without a zone,
    or in the future). Only a fresh reading has `transfer_allowed`. `age_hours` is set for fresh and stale readings."""
    if captured_at is None:
        return _answer("missing", None, None)
    try:
        age = now - datetime.fromisoformat(captured_at)
    except (TypeError, ValueError):
        return _answer("invalid", None, captured_at)
    if age < timedelta(0):
        return _answer("invalid", None, captured_at)
    return _answer("fresh" if age <= BASELINE_MAX_AGE else "stale", age, captured_at)


def with_reading_age(description: Row, now: datetime | None = None) -> Row:
    """The configuration description of a device plus the key `reading_age`. Every other key stays as it is."""
    reading = description.get("reading")
    captured_at = reading.get("captured_at") if isinstance(reading, dict) else None
    return {**description, "reading_age": reading_age(captured_at, now or _now())}
