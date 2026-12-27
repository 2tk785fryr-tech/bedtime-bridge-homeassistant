"""v0.6.2 item 25: the app's Home overview. Lists the devices the phone can pick from, reports the
picked ones' states, and carries out the few changes the screen offers.

Off until "Home overview in the app" is turned on in Configure → You and home: the webhook address
is the only key, so an update alone must never let it unlock a door or disarm the alarm. What it can
do is a fixed list per kind of device; a garage door or gate can only be closed."""

from __future__ import annotations

import asyncio
import logging
import math
from typing import Any

import voluptuous as vol
from homeassistant.core import HomeAssistant, State
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import area_registry as ar
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er

from .const import CONF_HOME_OVERVIEW

_LOGGER = logging.getLogger(__name__)

# domain -> action -> service. Nothing outside this list can be run.
ACTIONS: dict[str, dict[str, str]] = {
    "alarm_control_panel": {"arm_stay": "alarm_arm_home", "arm_away": "alarm_arm_away", "disarm": "alarm_disarm"},
    "lock": {"lock": "lock", "unlock": "unlock"},
    "cover": {"open": "open_cover", "close": "close_cover"},
    "light": {"on": "turn_on", "off": "turn_off"},
    "switch": {"on": "turn_on", "off": "turn_off"},
    "input_boolean": {"on": "turn_on", "off": "turn_off"},
    "fan": {"off": "turn_off", "speed": "set_percentage", "on": "turn_on"},
}
READ_ONLY = {"binary_sensor", "sensor"}
CLOSE_ONLY = {"garage", "gate", "door"}
# Moon Phase sensors only: other sensors have no place on the screen.
MOON_PHASES = {
    "new_moon", "waxing_crescent", "first_quarter", "waxing_gibbous",
    "full_moon", "waning_gibbous", "last_quarter", "waning_crescent",
}
ATTRIBUTES = ("device_class", "percentage", "percentage_step", "current_position", "code_format", "code_arm_required", "supported_features")
MAX_ENTITIES = 60
# Commands remembered, so a repeat of one (the phone tries its second address) never runs twice.
COMMAND_MEMORY = 20
# The app gives up after 10 seconds; a slow device's answer comes with the next states.
COMMAND_WAIT = 7


def is_moon(state: State) -> bool:
    return state.state in MOON_PHASES or set(state.attributes.get("options") or ()) == MOON_PHASES


def close_only(state: State) -> bool:
    """A garage door or gate, or a cover with no kind whose name says garage."""
    kind = state.attributes.get("device_class")
    if kind is None:
        name = f"{state.entity_id} {state.attributes.get('friendly_name') or ''}".casefold()
        return "garage" in name
    return kind in CLOSE_ONLY


def allowed(state: State | None) -> bool:
    if state is None:
        return False
    domain = state.domain
    return domain in ACTIONS or domain == "binary_sensor" or (domain == "sensor" and is_moon(state))


def describe(state: State) -> dict[str, Any]:
    """What the app needs of one device; numbers and text only."""
    attributes = {
        key: value for key in ATTRIBUTES
        if isinstance(value := state.attributes.get(key), (str, int, float, bool))
        and not (isinstance(value, float) and not math.isfinite(value))
    }
    return {"state": state.state, "name": str(state.attributes.get("friendly_name") or state.entity_id), **attributes}


class HomeOverview:
    def __init__(self, bridge: Any) -> None:
        self.bridge = bridge
        self._commands: dict[str, asyncio.Task[dict[str, Any]]] = {}

    @property
    def hass(self) -> HomeAssistant:
        return self.bridge.hass

    @property
    def on(self) -> bool:
        return self.bridge.raw_options.get(CONF_HOME_OVERVIEW) is True

    def devices(self) -> dict[str, Any]:
        """Everything the phone can pick from, with its area."""
        entities, devices, areas = er.async_get(self.hass), dr.async_get(self.hass), ar.async_get(self.hass)
        found = []
        for state in self.hass.states.async_all([*ACTIONS, *READ_ONLY]):
            if not allowed(state):
                continue
            entry = entities.async_get(state.entity_id)
            if entry is not None and (entry.hidden_by is not None or entry.entity_category is not None):
                continue
            area_id = entry.area_id if entry else None
            if area_id is None and entry is not None and entry.device_id and (device := devices.async_get(entry.device_id)):
                area_id = device.area_id
            area = areas.async_get_area(area_id) if area_id else None
            item = {"id": state.entity_id, "area": area.name if area else None, **describe(state)}
            if state.domain == "sensor":
                item["moon"] = True
            found.append(item)
        return {"home_devices": sorted(found, key=lambda d: d["name"].casefold())}

    def states(self, data: dict[str, Any]) -> dict[str, Any]:
        wanted = data.get("entities")
        ids = [e for e in wanted if isinstance(e, str)][:MAX_ENTITIES] if isinstance(wanted, list) else []
        states = {}
        for entity_id in ids:
            state = self.hass.states.get(entity_id)
            if allowed(state):
                states[entity_id] = describe(state)
                # With a default code set in Home Assistant, there's nothing to ask for.
                entry = er.async_get(self.hass).async_get(entity_id)
                if entry is not None and (entry.options.get(state.domain) or {}).get("default_code"):
                    states[entity_id].pop("code_format", None)
        return {"home_states": states}

    async def command(self, data: dict[str, Any]) -> dict[str, Any]:
        entity_id, action = data.get("entity"), data.get("action")
        state = self.hass.states.get(entity_id) if isinstance(entity_id, str) else None
        service = ACTIONS.get(state.domain, {}).get(action) if state is not None and isinstance(action, str) else None
        if state is None:
            return {"home_command_error": "missing"}
        if service is None or (
            state.domain == "cover" and action != "close"
            and (close_only(state) or data.get("garage") is True)
        ):
            return {"home_command_error": "not_allowed"}
        fields: dict[str, Any] = {"entity_id": state.entity_id}
        if action == "speed":
            value = data.get("value")
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not 0 < value <= 100:
                return {"home_command_error": "not_allowed"}
            fields["percentage"] = round(value)
        code = data.get("code")
        if state.domain == "alarm_control_panel" and isinstance(code, str) and code:
            fields["code"] = code  # only passed on: never kept or logged
        call = self.hass.async_create_task(self.hass.services.async_call(state.domain, service, fields, blocking=True))
        try:
            await asyncio.wait_for(asyncio.shield(call), COMMAND_WAIT)
        except TimeoutError:
            call.add_done_callback(lambda task: task.cancelled() or task.exception())
        except (ServiceValidationError, vol.Invalid) as err:
            # What Home Assistant raises for a wrong or missing code.
            _LOGGER.warning("Home overview: %s on %s was refused (%s)", service, state.entity_id, type(err).__name__)
            error = "code" if state.domain in ("alarm_control_panel", "lock") else "failed"
            return {"home_command_error": error, **self.states({"entities": [entity_id]})}
        except Exception as err:  # noqa: BLE001 - any device integration's error is only "it didn't work"
            _LOGGER.warning("Home overview couldn't run %s on %s (%s)", service, state.entity_id, type(err).__name__)
            return {"home_command_error": "failed", **self.states({"entities": [entity_id]})}
        return {"home_command_ok": True, **self.states({"entities": [entity_id]})}

    async def _once(self, data: dict[str, Any]) -> dict[str, Any]:
        """Runs a command, or gives a repeat of one the same answer, even while it's running."""
        message_id = data.get("message_id")
        if not isinstance(message_id, str) or not message_id:
            return await self.command(data)
        if (task := self._commands.get(message_id)) is not None:
            return {**await asyncio.shield(task), "duplicate": True}
        task = self._commands[message_id] = self.hass.async_create_task(self.command(data))
        while len(self._commands) > COMMAND_MEMORY:
            self._commands.pop(next(iter(self._commands)))
        return await asyncio.shield(task)

    async def handle(self, kind: str, data: dict[str, Any]) -> dict[str, Any]:
        if not self.on:
            return {"home_overview": False}
        if kind == "home_devices":
            return {"home_overview": True, **self.devices()}
        if kind == "home_command":
            return {"home_overview": True, **await self._once(data)}
        return {"home_overview": True, **self.states(data)}
