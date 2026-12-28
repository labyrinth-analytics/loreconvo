"""UTC timestamp generation and parsing for session storage (SH-100303 r4)."""
from datetime import datetime, timezone


def utc_now_iso() -> str:
    """Return current UTC time as ISO 8601 string with Z suffix.

    The single source of truth for all session writers (auto_save.py,
    periodic_save.py, pre_compact_save.py).
    """
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


def parse_iso_utc(value: str) -> datetime:
    """Parse an ISO 8601 UTC instant, including the documented 'Z' suffix.

    datetime.fromisoformat() only accepts a trailing 'Z' from Python 3.11
    onward; this package's requires-python floor is 3.10 (pyproject.toml),
    where a raw 'Z' raises ValueError. Normalizing 'Z' -> '+00:00' before
    parsing sidesteps the version difference entirely rather than depending
    on it, so this is correct on 3.10 through the current interpreter alike.
    """
    return datetime.fromisoformat(value.replace('Z', '+00:00'))


def validate_date_range(after: str | None, before: str | None) -> str | None:
    """Validate search_sessions() after/before params. Returns an error message, or None if valid.

    Uses parse_iso_utc() rather than datetime.fromisoformat() directly so the
    documented 'Z' suffix format works on Python 3.10.
    """
    if after is not None:
        try:
            after_dt = parse_iso_utc(after)
        except ValueError:
            return f"after must be an ISO 8601 UTC instant (e.g. '2026-07-06T00:00:00Z'), got {after!r}"
    else:
        after_dt = None

    if before is not None:
        try:
            before_dt = parse_iso_utc(before)
        except ValueError:
            return f"before must be an ISO 8601 UTC instant (e.g. '2026-07-06T00:00:00Z'), got {before!r}"
    else:
        before_dt = None

    if after_dt is not None and before_dt is not None and after_dt >= before_dt:
        return f"after ({after!r}) must be strictly before before ({before!r})"

    return None
