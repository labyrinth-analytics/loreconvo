"""Update check for LoreConvo (SH-108123).

Customers who pin ``loreconvo[server]==X`` in their MCP client config never
learn that a newer release exists. This module asks PyPI for the latest
version once per process and reports it.

Privacy: one unauthenticated GET to the PyPI JSON API with a generic
User-Agent. No query parameters, no identifiers, nothing else is sent.
Opt out with LORECONVO_DISABLE_UPDATE_CHECK=1 (or true); when opted out
no network call is made at all.

Never raises. Any lookup failure yields None (latest_version) or
reason='unavailable' (update_status). Never blocks: start_background_check
runs the lookup on a daemon thread.
"""

import json
import os
import sys
import threading
from urllib.request import Request, urlopen

PYPI_URL = "https://pypi.org/pypi/loreconvo/json"
USER_AGENT = "loreconvo-update-check"
OPT_OUT_ENV = "LORECONVO_DISABLE_UPDATE_CHECK"

_UNSET = object()
_cached_latest = _UNSET  # in-process cache; None means the lookup failed


def _disabled() -> bool:
    return os.environ.get(OPT_OUT_ENV) in ("1", "true")


def _parse(version) -> tuple:
    """Parse a plain X.Y.Z version into a numeric tuple. Raises ValueError."""
    if not isinstance(version, str):
        raise ValueError("version is not a string")
    parts = version.split(".")
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        raise ValueError("not an X.Y.Z version: " + repr(version))
    return tuple(int(p) for p in parts)


def latest_version(timeout: float = 2.0):
    """Return the latest released loreconvo version string, or None.

    Result is cached in-process after the first call (including failures).
    """
    global _cached_latest
    if _disabled():
        return None
    if _cached_latest is not _UNSET:
        return _cached_latest
    latest = None
    try:
        req = Request(PYPI_URL, headers={"User-Agent": USER_AGENT})
        with urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        candidate = data["info"]["version"]
        _parse(candidate)
        latest = candidate
    except Exception:
        latest = None
    _cached_latest = latest
    return latest


def _status_for(latest, current_version) -> dict:
    if latest is None:
        return {"checked": False, "reason": "unavailable"}
    try:
        newer = _parse(latest) > _parse(current_version)
    except ValueError:
        return {"checked": False, "reason": "unavailable"}
    result = {"checked": True, "latest_version": latest, "update_available": newer}
    if newer:
        result["message"] = (
            "LoreConvo " + latest + " is available (running " + str(current_version) + "). "
            "If your MCP config pins loreconvo[server]==" + str(current_version) + ", "
            "change the pin to ==" + latest + " and restart the client. "
            "Set " + OPT_OUT_ENV + "=1 to turn this check off."
        )
    return result


def update_status(current_version) -> dict:
    """Compare current_version against PyPI's latest release. Never raises."""
    if _disabled():
        return {"checked": False, "reason": "disabled"}
    return _status_for(latest_version(), current_version)


def cached_status(current_version) -> dict:
    """Like update_status but reads only the in-process cache (no network).

    Returns reason='unavailable' until the background check has finished.
    Used by get_server_info so a status call never waits on PyPI.
    """
    if _disabled():
        return {"checked": False, "reason": "disabled"}
    latest = None if _cached_latest is _UNSET else _cached_latest
    return _status_for(latest, current_version)


def start_background_check(current_version):
    """Warm the cache on a daemon thread; write one stderr line if an update exists.

    Returns the started thread, or None when opted out. Never blocks.
    """
    if _disabled():
        return None

    def _run():
        status = update_status(current_version)
        if status.get("update_available"):
            sys.stderr.write("WARNING [update-check]: " + status["message"] + "\n")
            sys.stderr.flush()

    thread = threading.Thread(target=_run, name="loreconvo-update-check", daemon=True)
    thread.start()
    return thread
