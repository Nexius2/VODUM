"""Periods shared by the Monitoring tabs (Users, Libraries, Servers, Activity).

Every tab offers the same choices, shows them with the same control and keeps
the last choice of each tab in its own cookie.
"""

PERIODS = ('7d', '30d', '6m', '12m', 'all')
DEFAULT_PERIOD = '30d'
# SQLite datetime modifiers of the bounded periods; "all" has no lower bound.
PERIOD_SQL = {'7d': '-7 days', '30d': '-30 days', '6m': '-6 months', '12m': '-12 months'}
# Former values, still accepted from bookmarks and saved links.
LEGACY_PERIODS = {'1m': '30d', '1y': '12m', '7': '7d', '30': '30d', '90': '6m', '365': '12m'}
PERIOD_COOKIE_MAX_AGE = 365 * 24 * 60 * 60


def normalize_period(value, fallback=DEFAULT_PERIOD):
    value = str(value or '').strip().lower()
    value = LEGACY_PERIODS.get(value, value)
    return value if value in PERIODS else fallback


def period_cookie(tab):
    return f'monitoring_{tab}_period'


def resolve_period(tab, args, cookies, legacy_args=()):
    """Return (period, chosen): ``chosen`` when the request itself selects it."""
    for name in ('range', *legacy_args):
        value = normalize_period(args.get(name), None)
        if value:
            return value, True
    return normalize_period((cookies or {}).get(period_cookie(tab))), False


def period_minute_floor(period):
    """SQL expression of the first play minute in the period, None for all time."""
    modifier = PERIOD_SQL.get(period)
    return f"strftime('%Y-%m-%d %H:%M', 'now', '{modifier}')" if modifier else None
