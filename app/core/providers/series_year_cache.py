"""Small in-process cache for the year of the series behind a live episode.

Session payloads from Plex and Jellyfin only carry the episode's own year, so
the series year needs one metadata request. It is cached per server and series
so a running episode never adds a request on every collection.
"""

from __future__ import annotations

import threading
import time
from typing import Callable, Optional

SERIES_YEAR_RAW_KEY = "VodumSeriesYear"

_FOUND_TTL_SECONDS = 24 * 3600
_MISSING_TTL_SECONDS = 3600
_ERROR_TTL_SECONDS = 600
_MAX_ENTRIES = 2000

_lock = threading.Lock()
_cache: dict[tuple[str, str], tuple[Optional[int], float]] = {}


def normalize_year(value) -> Optional[int]:
    if value in (None, ""):
        return None
    try:
        year = int(str(value).strip()[:4])
    except (TypeError, ValueError):
        return None
    return year if 1800 <= year <= 2200 else None


def cached_series_year(server_key, series_id, fetch: Callable[[], object]) -> Optional[int]:
    """Return the series year, calling ``fetch`` only on a cache miss.

    ``fetch`` returns a raw year value (or None). Any exception is swallowed:
    a missing year must never break session collection.
    """
    series_id = str(series_id or "").strip()
    if not series_id:
        return None
    key = (str(server_key or ""), series_id)
    now = time.monotonic()

    with _lock:
        cached = _cache.get(key)
        if cached is not None and cached[1] > now:
            return cached[0]

    try:
        year = normalize_year(fetch())
        ttl = _FOUND_TTL_SECONDS if year else _MISSING_TTL_SECONDS
    except Exception:
        year = None
        ttl = _ERROR_TTL_SECONDS

    with _lock:
        if len(_cache) >= _MAX_ENTRIES:
            for stale_key in [k for k, v in _cache.items() if v[1] <= now] or list(_cache)[: _MAX_ENTRIES // 4]:
                _cache.pop(stale_key, None)
        _cache[key] = (year, now + ttl)
    return year


def clear_series_year_cache() -> None:
    with _lock:
        _cache.clear()
