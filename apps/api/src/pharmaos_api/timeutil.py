"""Pharmacy business date (F-012).

Expiry checks, FEFO, document-number day prefixes and day reports all mean the
pharmacy's LOCAL calendar day, never the process clock's UTC date and never a naive
`date.today()` of whatever zone the host happens to be in. `pharmacy_today()` resolves
the day in `Settings.device_timezone` (Africa/Cairo by default, DST included).

If the IANA database is not available (a frozen Windows build without `tzdata`) it
falls back to the OS local clock, which for a device is the pharmacy's local time by
design (the DB session timezone is documented to match the device clock).
"""

import datetime as dt
import logging
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pharmaos_api.config import get_settings

logger = logging.getLogger(__name__)


def pharmacy_today(now: dt.datetime | None = None) -> dt.date:
    """The current pharmacy-local calendar date. `now` is injectable for tests
    (an aware datetime; naive values are taken as UTC)."""
    moment = now if now is not None else dt.datetime.now(dt.UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=dt.UTC)
    try:
        return moment.astimezone(ZoneInfo(get_settings().device_timezone)).date()
    except (ZoneInfoNotFoundError, ValueError):
        logger.warning("device timezone unavailable; using the OS local date")
        return moment.astimezone().date()
