"""Sensors: what the phone planned and what happened to the alarm."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfTime
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.util import dt as dt_util

from . import BedtimeBridgeConfigEntry
from . import drivetime as dtm
from .const import CONF_GOOGLE_BUDGET
from .entity import BedtimeBridgeEntity


def _time(value: Any) -> datetime | None:
    return dt_util.parse_datetime(value) if isinstance(value, str) else None


@dataclass(frozen=True, kw_only=True)
class BridgeSensorDescription(SensorEntityDescription):
    value: Callable[[dict[str, Any]], Any]
    attributes: Callable[[dict[str, Any]], dict[str, Any]] | None = None
    available: Callable[[dict[str, Any]], bool] | None = None
    bridge_attributes: Callable[[Any], dict[str, Any]] | None = None


LADDER_STATUSES = [
    "armed", "done", "idle_override_off", "idle_leave", "idle_uncovered", "idle_no_shift", "idle_own_off", "idle_remote", "idle_duty",
    # Pre-TestFlight review (H2).
    "idle_away",
    # v0.6.1 item 17.
    "idle_appointment_off",
    # v0.6.1 item 35.
    "idle_shifts_off",
    "fault",
]


def _ladder(s: dict[str, Any]) -> dict[str, Any]:
    return s.get("ladder") or {}


def _rung_attributes(s: dict[str, Any]) -> dict[str, Any]:
    """What the Bedtime Readout and the watchdog read instead of re-deriving it."""
    ladder = _ladder(s)
    return {
        "leave_by": ladder.get("leave_by"),
        "leave_by_source": ladder.get("leave_by_source"),
        "first_day_back": ladder.get("first_day_back"),
        "shift_start": ladder.get("shift_start"),
        "appointment": ladder.get("appointment"),
        "appointment_start": ladder.get("appointment_start"),
        "replaces_shift": ladder.get("replaces_shift"),
        # Your own alarm (item 14): how the backstop should fire, gentle or full.
        "firing": ladder.get("firing"),
        # v0.5.4 item 69: when this morning's alarms began. The backstop blueprint counts the
        # exit latch from then (a trip out in the night, before it, doesn't stand it down).
        "first_alarm": s.get("series_start"),
        "delay_minutes": ladder.get("delay_minutes", 0),
        "changed_by": ladder.get("changed_by"),
        "reason": ladder.get("change_reason"),
        "weather_extra_minutes": ladder.get("weather_extra_minutes", 0),
        "condition": ladder.get("condition"),
        # Wake Deadline Backstop's shift gate reads this; Days whenever the ladder is armed.
        "effective_shift": "Days",
    }


def _wind(s: dict[str, Any]) -> dict[str, Any]:
    return s.get("wind_down") or {}


def _last_night(s: dict[str, Any]) -> dict[str, Any]:
    """Tonight once you're in bed, else the last night kept in history."""
    if _wind(s).get("went_to_bed"):
        return _wind(s)
    history = s.get("wind_down_history") or []
    return history[-1] if history else {}


def _briefing_text(s: dict[str, Any]) -> str:
    record = s.get("briefing") or {}
    return record.get(record.get("kind") or "morning") or ""


def _next_rung(s: dict[str, Any]) -> str | None:
    now = dt_util.utcnow()
    ahead = [(when, rung) for rung, v in (_ladder(s).get("times") or {}).items() if (when := _time(v)) and when > now]
    return min(ahead)[1] if ahead else None


SENSORS = (
    BridgeSensorDescription(
        key="next_alarm",
        translation_key="next_alarm",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=lambda s: _time(s.get("alarm_time")),
        attributes=lambda s: {
            "alarm_times": s.get("alarm_times") or [],
            "alarm_cause": s.get("alarm_cause"),
            "label": s.get("label"),
            "alarm_style": s.get("alarm_style"),
            # v0.4.11 item 75.
            "duty_night": bool(s.get("duty_night")),
        },
    ),
    BridgeSensorDescription(
        key="wake_time",
        translation_key="wake_time",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=lambda s: _time(s.get("wake_time")),
    ),
    BridgeSensorDescription(
        key="alarm_cause",
        translation_key="alarm_cause",
        icon="mdi:alarm-note",
        value=lambda s: s.get("alarm_cause"),
    ),
    BridgeSensorDescription(
        key="reason",
        translation_key="reason",
        icon="mdi:text-short",
        value=lambda s: (s.get("reason") or "")[:255] or None,
        attributes=lambda s: {"warnings": s.get("warnings") or []},
    ),
    BridgeSensorDescription(
        key="leave_by",
        translation_key="leave_by",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=lambda s: _time(s.get("leave_by")),
    ),
    BridgeSensorDescription(
        key="drive_time",
        translation_key="drive_time",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        value=lambda s: s.get("drive_minutes"),
        # v0.6.0 item 0.5.6-14: Home Assistant's own Google requests per day.
        attributes=lambda s: {},
        bridge_attributes=lambda b: dtm.google_attributes(b.state.get("google_requests"), b.options.get(CONF_GOOGLE_BUDGET)),
    ),
    BridgeSensorDescription(
        key="weather_extra",
        translation_key="weather_extra",
        device_class=SensorDeviceClass.DURATION,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        value=lambda s: s.get("weather_extra_minutes") or 0,
    ),
    BridgeSensorDescription(
        key="snooze_count",
        translation_key="snooze_count",
        icon="mdi:sleep",
        state_class=SensorStateClass.MEASUREMENT,
        value=lambda s: s.get("snooze_count") or 0,
    ),
    BridgeSensorDescription(
        key="snoozes_last_morning",
        translation_key="snoozes_last_morning",
        icon="mdi:sleep",
        state_class=SensorStateClass.MEASUREMENT,
        value=lambda s: s.get("snoozes_last_morning"),
    ),
    BridgeSensorDescription(
        key="last_plan",
        translation_key="last_plan",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=lambda s: _time(s.get("last_plan")),
        attributes=lambda s: {"error": s.get("plan_error"), "undone_at": s.get("undone_at")},
    ),
    # The leave-by backstop ladder (item 6): unavailable whenever it isn't armed.
    *(
        BridgeSensorDescription(
            key=f"rung_{rung}",
            translation_key=f"rung_{rung}",
            device_class=SensorDeviceClass.TIMESTAMP,
            value=lambda s, rung=rung: _time((_ladder(s).get("times") or {}).get(rung)),
            attributes=_rung_attributes,
            available=lambda s: _ladder(s).get("status") == "armed",
        )
        for rung in ("early", "deadline", "late")
    ),
    BridgeSensorDescription(
        key="ladder_status",
        translation_key="ladder_status",
        device_class=SensorDeviceClass.ENUM,
        options=LADDER_STATUSES,
        icon="mdi:stairs",
        value=lambda s: _ladder(s).get("status") or "idle_no_shift",
        attributes=lambda s: {
            "reason": _ladder(s).get("reason"),
            "morning": _ladder(s).get("shift_start") or _ladder(s).get("appointment_start"),
            "next_rung": _next_rung(s),
        },
        # The house backstop's own times (the ladder's, or your own rung sensors') come from the bridge.
        bridge_attributes=lambda bridge: {"house_backstop": bridge.house_backstop()},
    ),
    # Wind-down (v0.4.3 item 5).
    BridgeSensorDescription(
        key="wind_down_status",
        translation_key="wind_down_status",
        device_class=SensorDeviceClass.ENUM,
        options=["scheduled", "winding_down", "bedtime", "cancelled", "off"],
        icon="mdi:weather-night",
        value=lambda s: _wind(s).get("status") or "off",
        attributes=lambda s: {
            "first_alarm": _wind(s).get("first_alarm"),
            "source": _wind(s).get("source"),
            "appointments_checked": _wind(s).get("checked", True),
            "reminders_sent": _wind(s).get("reminders_sent") or 0,
            "reminders_stopped": bool(_wind(s).get("reminders_stopped")),
        },
    ),
    BridgeSensorDescription(
        key="wind_down",
        translation_key="wind_down",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=lambda s: _time(_wind(s).get("wind_down")),
    ),
    BridgeSensorDescription(
        key="go_to_bed",
        translation_key="go_to_bed",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=lambda s: _time(_wind(s).get("go_to_bed")),
    ),
    BridgeSensorDescription(
        key="went_to_bed",
        translation_key="went_to_bed",
        device_class=SensorDeviceClass.TIMESTAMP,
        value=lambda s: _time(_last_night(s).get("went_to_bed")),
    ),
    BridgeSensorDescription(
        key="bed_off_target",
        translation_key="bed_off_target",
        device_class=SensorDeviceClass.DURATION,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfTime.MINUTES,
        value=lambda s: _last_night(s).get("minutes_off"),
    ),
    # v0.4.3 item 15: the week, sent Sunday evening (by default).
    BridgeSensorDescription(
        key="weekly_summary",
        translation_key="weekly_summary",
        icon="mdi:calendar-week",
        value=lambda s: ((s.get("weekly_summary") or {}).get("text") or "")[:255] or None,
        attributes=lambda s: {k: v for k, v in (s.get("weekly_summary") or {}).items() if k != "text"},
    ),
    # v0.4.3 item 9: free-team installs stop opening after 7 days.
    BridgeSensorDescription(
        key="app_expires",
        translation_key="app_expires",
        device_class=SensorDeviceClass.TIMESTAMP,
        icon="mdi:cellphone-key",
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda s: _time(s.get("app_expires")),
    ),
    # v0.5.4 items 27 and 28: the last briefing built here (the state, cut to 255 characters),
    # with both briefings in full as attributes, for an announcement to speak.
    BridgeSensorDescription(
        key="briefing",
        translation_key="briefing",
        icon="mdi:text-to-speech",
        value=lambda s: _briefing_text(s)[:255] or None,
        attributes=lambda s: {
            "text": _briefing_text(s) or None,
            "kind": (s.get("briefing") or {}).get("kind"),
            "morning": (s.get("briefing") or {}).get("morning"),
            "morning_at": (s.get("briefing") or {}).get("morning_at"),
            "bedtime": (s.get("briefing") or {}).get("bedtime"),
            "bedtime_at": (s.get("briefing") or {}).get("bedtime_at"),
            # Away: for the phone only, never home speakers.
            "away": (s.get("briefing") or {}).get("away", False),
            "quiet": (s.get("briefing") or {}).get("quiet", False),
        },
    ),
    BridgeSensorDescription(
        key="last_event",
        translation_key="last_event",
        icon="mdi:history",
        entity_category=EntityCategory.DIAGNOSTIC,
        value=lambda s: s.get("last_event"),
        attributes=lambda s: {
            "time": s.get("last_event_time"),
            "skipped_away": s.get("skipped_away", False),
            # The phone's last Report Shortcut Ran: which command, and "ran" or "already_done".
            "last_command": s.get("last_command"),
            # Item 3: the last morning change, with its reason, for tracking.
            "last_morning_change": s.get("last_morning_change"),
            # v0.4.1 item 1: how the last stop was decided, and alarms the phone couldn't set.
            "last_stop": s.get("last_stop"),
            "alarms_missing": s.get("alarms_missing"),
        },
    ),
)


async def async_setup_entry(
    hass: HomeAssistant, entry: BedtimeBridgeConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    async_add_entities(BridgeSensor(entry.runtime_data, description) for description in SENSORS)


# Pre-TestFlight review (L4): named "Backstops …" now, but new installs keep the entity IDs the
# blueprints and docs use (sensor.bedtime_bridge_ladder_*). Existing ones keep theirs anyway.
KEPT_ENTITY_IDS = {
    "rung_early": "sensor.bedtime_bridge_ladder_early",
    "rung_deadline": "sensor.bedtime_bridge_ladder_deadline",
    "rung_late": "sensor.bedtime_bridge_ladder_late",
    "ladder_status": "sensor.bedtime_bridge_ladder_status",
}


class BridgeSensor(BedtimeBridgeEntity, SensorEntity):
    entity_description: BridgeSensorDescription

    def __init__(self, bridge, description: BridgeSensorDescription) -> None:
        super().__init__(bridge, description.key)
        self.entity_description = description
        if kept := KEPT_ENTITY_IDS.get(description.key):
            self.entity_id = kept

    @property
    def available(self) -> bool:
        check = self.entity_description.available
        return check is None or check(self.bridge.state)

    @property
    def native_value(self) -> Any:
        return self.entity_description.value(self.bridge.state)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.entity_description.attributes is None:
            return None
        attributes = self.entity_description.attributes(self.bridge.state)
        if self.entity_description.bridge_attributes:
            attributes |= self.entity_description.bridge_attributes(self.bridge)
        return attributes
