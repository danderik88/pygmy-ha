"""Filament dryers: resolve a device's bays and drive only heater, timer, target humidity and start switch."""

from __future__ import annotations

import math
import re
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .accessories import _call, _device_entities, _name, _number
from .const import DOMAIN

BAY_RE = re.compile(r"bay ?(\d+)")
CLOCK_RE = re.compile(r"^(\d+):(\d{2}):(\d{2})$")
UNIT_SECONDS = {"s": 1, "min": 60, "h": 3600}
NOT_PARTS = ("offset", "calibration")
PARTS = ("humidity", "timer", "target_humidity", "run", "left")


def _text(hass: HomeAssistant, entry: er.RegistryEntry) -> str:
    state = hass.states.get(entry.entity_id)
    name = (state.attributes.get("friendly_name") if state else None) or ""
    raw = " ".join([entry.entity_id, entry.name or "", entry.original_name or "", name])
    return raw.lower().replace("_", " ")


def _attr(hass: HomeAssistant, entry: er.RegistryEntry, key: str, fallback: Any = None) -> Any:
    state = hass.states.get(entry.entity_id)
    return (state.attributes.get(key) if state else None) or fallback


def _unit(hass: HomeAssistant, entry: er.RegistryEntry) -> str | None:
    return _attr(hass, entry, "unit_of_measurement", entry.unit_of_measurement)


def _is_humidity(hass: HomeAssistant, entry: er.RegistryEntry, text: str) -> bool:
    if entry.domain != "sensor" or any(w in text for w in (*NOT_PARTS, "target", "voltage")):
        return False
    cls = _attr(hass, entry, "device_class", entry.device_class or entry.original_device_class)
    return cls == "humidity" or (_unit(hass, entry) == "%" and "humid" in text)


def _is_timer(hass: HomeAssistant, entry: er.RegistryEntry, text: str) -> bool:
    if entry.domain != "number" or any(w in text for w in (*NOT_PARTS, "target", "fan", "vent", "cool")):
        return False
    return ("timer" in text or "hours" in text) and _unit(hass, entry) not in ("°C", "%")


def _is_target_humidity(entry: er.RegistryEntry, text: str) -> bool:
    return entry.domain == "number" and "target humidity" in text and not any(w in text for w in NOT_PARTS)


def _is_run(entry: er.RegistryEntry, text: str) -> bool:
    if entry.domain != "switch" or any(w in text for w in ("fan", "vent", "auto", "dehumid", "heater", "light")):
        return False
    return "timer" in text or "start" in text


def _is_left(entry: er.RegistryEntry, text: str) -> bool:
    return entry.domain == "sensor" and ("remaining" in text or "left" in text)


MATCHERS = {
    "humidity": lambda h, e, t: _is_humidity(h, e, t),
    "timer": lambda h, e, t: _is_timer(h, e, t),
    "target_humidity": lambda h, e, t: _is_target_humidity(e, t),
    "run": lambda h, e, t: _is_run(e, t),
    "left": lambda h, e, t: _is_left(e, t),
}


def _bay_number(hass: HomeAssistant, entry: er.RegistryEntry) -> int | None:
    found = BAY_RE.search(_text(hass, entry))
    return int(found.group(1)) if found else None


def dryer_bays(hass: HomeAssistant, device_id: str | None, climate: str) -> list[dict[str, Any]]:
    """Bays of a dryer sorted by number; a part with two candidates is None (climate-only, never a guess)."""
    empty = {p: None for p in PARTS}
    if device_id is None:
        return [{"bay": 1, "climate": climate, **empty}]
    entries = sorted(
        (e for e in _device_entities(hass, device_id) if e.platform != DOMAIN), key=lambda e: e.entity_id
    )
    climates = [e for e in entries if e.domain == "climate"]
    if not climates:
        return [{"bay": 1, "climate": climate, **empty}]
    if len(climates) == 1:
        groups = {1: (climates[0], entries)}
    else:
        numbers = [_bay_number(hass, e) for e in climates]
        groups = {
            n: (e, [m for m in entries if _bay_number(hass, m) == n])
            for e, n in zip(climates, numbers)
            if n is not None and numbers.count(n) == 1  # two climates on one bay: never driven
        }
    bays = []
    for n in sorted(groups):
        entry, members = groups[n]
        bay: dict[str, Any] = {"bay": n, "climate": entry.entity_id}
        for part in PARTS:
            hits = [e.entity_id for e in members if MATCHERS[part](hass, e, _text(hass, e))]
            bay[part] = hits[0] if len(hits) == 1 else None
        bays.append(bay)
    return bays


def parse_left(state: Any, unit: str | None, device_class: str | None) -> int | None:
    """Seconds left from "HH:MM:SS" or a number with unit s/min/h; anything else is None."""
    text = str(state).strip()
    clock = CLOCK_RE.match(text)
    if clock:
        h, m, s = (int(x) for x in clock.groups())
        return h * 3600 + m * 60 + s
    factor = UNIT_SECONDS.get(unit or "")
    if factor is None:
        return None
    try:
        return int(round(float(text) * factor))
    except ValueError:
        return None


def _device_name(hass: HomeAssistant, device_id: str | None, fallback: str) -> str:
    device = dr.async_get(hass).async_get(device_id) if device_id else None
    return (device and (device.name_by_user or device.name)) or fallback


def _bay_state(hass: HomeAssistant, bay: dict[str, Any]) -> dict[str, Any]:
    def get(part: str):
        return hass.states.get(bay[part]) if bay[part] else None

    climate, hum, timer = hass.states.get(bay["climate"]), get("humidity"), get("timer")
    target, run, left = get("target_humidity"), get("run"), get("left")
    attrs = climate.attributes if climate else {}
    return {
        "bay": bay["bay"],
        "state": climate.state if climate else None,
        "temp": _number(attrs.get("current_temperature")),
        "target": _number(attrs.get("temperature")),
        "min": _number(attrs.get("min_temp")),
        "max": _number(attrs.get("max_temp")),
        "humidity": _number(hum.state) if hum else None,
        "hours": _number(timer.state) if timer else None,
        "hours_min": _number(timer.attributes.get("min")) if timer else None,
        "hours_max": _number(timer.attributes.get("max")) if timer else None,
        "rh": _number(target.state) if target else None,
        "rh_min": _number(target.attributes.get("min")) if target else None,
        "rh_max": _number(target.attributes.get("max")) if target else None,
        "left_s": parse_left(left.state, left.attributes.get("unit_of_measurement"), left.attributes.get("device_class"))
        if left else None,
        "running": (run.state == "on") if run else None,
    }


def dryer_state(hass: HomeAssistant, key: str, device_id: str | None) -> dict[str, Any] | None:
    """The block Pygmy reads for a dryer; None when its bay-1 climate is gone."""
    state = hass.states.get(key)
    if state is None:
        return None
    return {
        "state": state.state,
        "name": _device_name(hass, device_id, _name(hass, key)),
        "dryer": {"bays": [_bay_state(hass, b) for b in dryer_bays(hass, device_id, key)]},
    }


def list_dryers(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Every climate grouped by device: [{entity_id (bay 1), device_id, name, bays, members}]."""
    registry = er.async_get(hass)
    seen: set[str] = set()
    out = []
    for state in sorted(hass.states.async_all("climate"), key=lambda s: s.entity_id):
        entry = registry.async_get(state.entity_id)
        if entry and entry.platform == DOMAIN:
            continue
        device_id = entry.device_id if entry else None
        if device_id in seen:
            continue
        if device_id:
            seen.add(device_id)
        bays = dryer_bays(hass, device_id, state.entity_id)
        if not bays:
            continue
        members = (
            sorted(e.entity_id for e in _device_entities(hass, device_id) if e.platform != DOMAIN)
            if device_id
            else [state.entity_id]
        )
        out.append(
            {
                "entity_id": bays[0]["climate"],
                "device_id": device_id,
                "name": _device_name(hass, device_id, _name(hass, bays[0]["climate"])),
                "bays": len(bays),
                "members": members,
            }
        )
    return out


def is_member(hass: HomeAssistant, dryers: list[dict[str, Any]], entity_id: str) -> bool:
    entry = er.async_get(hass).async_get(entity_id)
    return any(
        d["entity_id"] == entity_id or (d.get("device_id") and entry and entry.device_id == d["device_id"])
        for d in dryers
    )


def _is_num(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _range(value: Any, low: Any, high: Any) -> bool:
    return not ((low is not None and value < low) or (high is not None and value > high))


def _bounds(low: Any, high: Any) -> str:
    return f"{_number(low) if low is not None else '?'}–{_number(high) if high is not None else '?'}"


def _find_bay(hass: HomeAssistant, dryer: dict[str, Any], value: dict[str, Any]) -> tuple[dict, str, str]:
    bays = dryer_bays(hass, dryer.get("device_id"), dryer["entity_id"])
    name = _device_name(hass, dryer.get("device_id"), _name(hass, dryer["entity_id"]))
    entry = er.async_get(hass).async_get(dryer["entity_id"])
    if (entry.device_id if entry else None) != dryer.get("device_id"):
        raise ValueError(f"{dryer['entity_id']} is not on the dryer device Pygmy knows: re-add the dryer")
    if not bays:
        raise ValueError(f"{name} has no bays Home Assistant can tell apart (no 'bay N' in its heater names)")
    n = value.get("bay")
    n = 1 if n is None else n
    if not isinstance(n, int) or isinstance(n, bool):
        raise ValueError(f"{name}: bay must be a whole number")
    bay = next((b for b in bays if b["bay"] == n), None)
    if bay is None:
        raise ValueError(f"{name} has bays {bays[0]['bay']}–{bays[-1]['bay']}")
    return bay, name, (f"{name} bay {n}" if len(bays) > 1 else name)


async def _step(step: str, hass: HomeAssistant, domain: str, service: str, data: dict[str, Any]) -> None:
    try:
        await _call(hass, domain, service, data)
    except Exception as err:
        raise RuntimeError(f"Home Assistant refused: {step} failed: {str(err) or type(err).__name__}") from err


async def run_dryer(hass: HomeAssistant, dryer: dict[str, Any], action: str, value: Any) -> None:
    """dry: rh, timer, temperature, heat, start (stops at the first failure); off: start off, hvac off (both tried)."""
    value = value if isinstance(value, dict) else {}
    bay, name, label = _find_bay(hass, dryer, value)
    climate = bay["climate"]
    if action == "dry":
        state = hass.states.get(climate)
        if state is None or state.state == "unavailable":
            raise ValueError(f"{label} is unavailable in Home Assistant")
        temp, hours, rh = value.get("temp"), value.get("hours"), value.get("rh")
        for what, item, optional in (("temperature", temp, False), ("timer hours", hours, True), ("target humidity", rh, True)):
            if not (_is_num(item) or (item is None and optional)):
                raise ValueError(f"{label}: {what} must be a number")
        if temp is None or not _range(temp, state.attributes.get("min_temp"), state.attributes.get("max_temp")):
            raise ValueError(
                f"{label} takes {_bounds(state.attributes.get('min_temp'), state.attributes.get('max_temp'))} °C"
            )
        timer = hass.states.get(bay["timer"]) if bay["timer"] else None
        if hours is not None:
            if timer is None:
                raise ValueError(f"{name} has no timer in Home Assistant: it dries until you press Stop")
            if not _range(hours, _number(timer.attributes.get("min")), _number(timer.attributes.get("max"))):
                raise ValueError(
                    f"{label}'s timer takes {_bounds(timer.attributes.get('min'), timer.attributes.get('max'))} h"
                )
        target = hass.states.get(bay["target_humidity"]) if bay["target_humidity"] else None
        if rh is not None and target is not None:
            if not _range(rh, _number(target.attributes.get("min")), _number(target.attributes.get("max"))):
                raise ValueError(
                    f"{label}'s target humidity takes "
                    f"{_bounds(target.attributes.get('min'), target.attributes.get('max'))} %"
                )
        if rh is not None and target is not None:
            await _step("target humidity", hass, "number", "set_value", {"entity_id": bay["target_humidity"], "value": rh})
        if hours is not None:
            await _step("timer", hass, "number", "set_value", {"entity_id": bay["timer"], "value": hours})
        await _step("temperature", hass, "climate", "set_temperature", {"entity_id": climate, "temperature": temp})
        await _step("mode", hass, "climate", "set_hvac_mode", {"entity_id": climate, "hvac_mode": "heat"})
        if bay["run"]:
            await _step("start switch", hass, "switch", "turn_on", {"entity_id": bay["run"]})
    elif action == "off":
        errors = []
        if bay["run"]:
            try:
                await _step("start switch", hass, "switch", "turn_off", {"entity_id": bay["run"]})
            except RuntimeError as err:
                errors.append(str(err))
        try:
            await _step("mode", hass, "climate", "set_hvac_mode", {"entity_id": climate, "hvac_mode": "off"})
        except RuntimeError as err:
            errors.append(str(err))
        if errors:
            raise RuntimeError("; ".join(errors))
    else:
        raise ValueError(f"{action} isn't supported for {label}")
