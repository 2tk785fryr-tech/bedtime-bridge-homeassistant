"""How times read in notifications and Live Activities (v0.4.7 item 10): 12- or 24-hour, as the
app's Settings → Clock says (sent with every message as `clock_24h`).

v0.6.1 item 24: and in the phone's time zone (sent as `time_zone`, an IANA name such as
"America/Los_Angeles"), so away from home the words say the time where you are. Older apps don't
send it; then times read in Home Assistant's own zone, as before."""

from __future__ import annotations

from datetime import datetime, tzinfo

from homeassistant.util import dt as dt_util

_use_24h = False
_zone: tzinfo | None = None
_zone_name: str | None = None


def set_24h(on: bool) -> None:
    global _use_24h
    _use_24h = bool(on)


def uses_24h() -> bool:
    return _use_24h


def valid_zone(name: object) -> bool:
    return isinstance(name, str) and bool(name) and dt_util.get_time_zone(name) is not None


def set_time_zone(name: str | None) -> None:
    """The phone's zone; None or a name Home Assistant doesn't know means Home Assistant's own."""
    global _zone, _zone_name
    zone = dt_util.get_time_zone(name) if isinstance(name, str) and name else None
    _zone, _zone_name = zone, (name if zone is not None else None)


async def async_set_time_zone(name: object) -> bool:
    """v0.6.2 item 15b.11: non-blocking time-zone lookup for the HA event loop."""
    global _zone, _zone_name
    if name is None:
        _zone, _zone_name = None, None
        return False
    if not isinstance(name, str) or not name:
        return False
    zone = await dt_util.async_get_time_zone(name)
    if zone is None:
        return False
    _zone, _zone_name = zone, name
    return True


def time_zone() -> str | None:
    return _zone_name


def local(when: datetime) -> datetime:
    """`when` on the phone's clock (Home Assistant's when the phone's zone isn't known)."""
    if _zone is None:
        return dt_util.as_local(when)
    if when.tzinfo is None:
        when = when.replace(tzinfo=dt_util.UTC)
    return when.astimezone(_zone)


def short(when: datetime) -> str:
    """8:50, or 20:50"""
    return local(when).strftime("%H:%M" if _use_24h else "%-I:%M")


def long(when: datetime) -> str:
    """7:00 AM, or 07:00"""
    return local(when).strftime("%H:%M" if _use_24h else "%-I:%M %p")


def day_long(when: datetime) -> str:
    """Fri 7:00 AM, or Fri 07:00"""
    return local(when).strftime("%a %H:%M" if _use_24h else "%a %-I:%M %p")


def hour(when: datetime) -> str:
    """6 AM, or 06:00"""
    return local(when).strftime("%H:00" if _use_24h else "%-I %p")


def zones_differ(when: datetime) -> bool:
    """Whether the phone's clock and Home Assistant's read differently at `when`."""
    return _zone is not None and local(when).utcoffset() != dt_util.as_local(when).utcoffset()


def home_and_phone(when: datetime) -> str:
    """For texts read in Home Assistant (the weekly summary): "06:57 ET (03:57 where you are)"
    when the phone is in another zone, else just the time."""
    home = dt_util.as_local(when)
    fmt = "%H:%M" if _use_24h else "%-I:%M %p"
    if not zones_differ(when):
        return home.strftime(fmt)
    return f"{home.strftime(fmt)} {_abbreviation(home)} ({local(when).strftime(fmt)} where you are)"


def _abbreviation(when: datetime) -> str:
    """ET, PT, CT, MT for the US zones (EST/EDT read as ET); otherwise the zone's own short name."""
    name = when.tzname() or ""
    if len(name) == 3 and name[0] in "ECMPAH" and name[1] in "SD" and name[2] == "T":
        return f"{name[0]}T"
    return name
