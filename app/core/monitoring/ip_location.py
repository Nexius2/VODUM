from collections import OrderedDict
from ipaddress import ip_address
from math import isfinite
from threading import Lock
from time import monotonic

import requests


BATCH_SIZE = 100
CACHE_SIZE = 2048
LOCATION_TTL = 86400
MISS_TTL = 300

_cache = OrderedDict()
_lock = Lock()
_retry_at = 0.0


def _coordinates(data):
    try:
        latitude, longitude = float(data["lat"]), float(data["lon"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    if isfinite(latitude) and isfinite(longitude) and abs(latitude) <= 90 and abs(longitude) <= 180:
        return round(latitude, 2), round(longitude, 2)
    return None


def parse_stream_ip(value):
    try:
        address = ip_address(str(value or "").strip())
    except ValueError:
        return None
    return getattr(address, "ipv4_mapped", None) or address


def is_public_ip(address):
    return address.is_global and not address.is_multicast and not address.is_reserved


def format_ip_location(data):
    parts = (data.get(key) for key in ("city", "regionName", "country"))
    return ", ".join(dict.fromkeys(part.strip() for part in parts if isinstance(part, str) and part.strip()))


def _lookup_batch(addresses):
    global _retry_at
    try:
        response = requests.post(
            "http://ip-api.com/batch",
            params={"fields": "status,query,city,regionName,country,countryCode,lat,lon"},
            json=addresses,
            timeout=(1, 2),
            allow_redirects=False,
        )
        if response.status_code == 429 or response.headers.get("X-Rl") == "0":
            delay = response.headers.get("X-Ttl", "")
            _retry_at = monotonic() + (max(1, int(delay)) if delay.isdecimal() else 60)
        response.raise_for_status()
        rows = response.json()
        if not isinstance(rows, list):
            raise ValueError("Unexpected IP geolocation response")
    except (requests.RequestException, ValueError):
        _retry_at = max(_retry_at, monotonic() + 30)
        return {}

    locations = {}
    for row in rows:
        if not isinstance(row, dict) or row.get("status") != "success":
            continue
        address = parse_stream_ip(row.get("query"))
        if address is not None:
            locations[str(address)] = (format_ip_location(row), _coordinates(row), row.get("city"), row.get("regionName"), row.get("countryCode"))
    return locations


def _load_locations(values, lookup=True):
    parsed = {value: parse_stream_ip(value) for value in values}
    public = {
        value: str(address)
        for value, address in parsed.items()
        if address is not None and is_public_ip(address)
    }
    now = monotonic()
    # Keep page refreshes responsive while another request fills the cache.
    if lookup and public and _lock.acquire(blocking=False):
        try:
            missing = [
                address for address in dict.fromkeys(public.values())
                if _cache.get(address, (0, ""))[0] <= now
            ]
            if missing and now >= _retry_at:
                batch = missing[:BATCH_SIZE]
                locations = _lookup_batch(batch)
                now = monotonic()
                for address in batch:
                    location = locations.get(address, ("", None, None, None, None))
                    ttl = LOCATION_TTL if location[0] or location[1] is not None else MISS_TTL
                    _cache[address] = (now + ttl, location)
                    _cache.move_to_end(address)
                while len(_cache) > CACHE_SIZE:
                    _cache.popitem(last=False)
        finally:
            _lock.release()

    results = {}
    for value, address in parsed.items():
        if address is None:
            results[value] = (False, "", None, None, None, None)
        elif value not in public:
            results[value] = (True, "", None, None, None, None)
        else:
            expires, location = _cache.get(public[value], (0, ("", None, None, None, None)))
            results[value] = (False, *(location if expires > now else ("", None, None, None, None)))
    return results


def load_ip_locations(values):
    """Return approximate labels keyed by the original IP."""
    return {ip: (local, label) for ip, (local, label, *_) in _load_locations(values).items()}


def peek_ip_locations(values):
    """Like load_ip_locations, from the in-memory cache only: never calls the network."""
    return {ip: (local, label) for ip, (local, label, *_) in _load_locations(values, lookup=False).items()}


def load_ip_coordinates(values):
    """Return approximate coordinates and labels for geolocated public IPs."""
    return {
        ip: (coordinates, label, city, region, country)
        for ip, (_, label, coordinates, city, region, country) in _load_locations(values).items()
        if coordinates is not None
    }
