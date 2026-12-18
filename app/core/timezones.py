"""Time zone catalogue shared by the setup wizard and Settings > General."""
from core.error_reporting import log_handled_failure

DEFAULT_TIMEZONE = "Europe/Paris"


def valid_timezone(value: str) -> bool:
    try:
        import pytz

        return value in pytz.all_timezones_set
    except Exception:
        log_handled_failure("setup.timezone_catalog")
        return bool(value)


def timezone_choices(current: str) -> list[str]:
    try:
        import pytz

        choices = list(pytz.common_timezones)
    except Exception:
        log_handled_failure("setup.timezone_catalog")
        choices = []
    # Keep a value saved before the list existed visible, so it is never
    # replaced silently when another setting is saved.
    if current and current not in choices:
        choices.insert(0, current)
    return choices
