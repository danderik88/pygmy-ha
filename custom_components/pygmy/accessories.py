"""Relay printer accessories (climate, fan, light, switch) between Home Assistant and Pygmy."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er

from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

DOMAINS = ("climate", "fan", "light", "switch")
ATTRS = (
    "current_temperature",
    "temperature",
    "min_temp",
    "max_temp",
    "hvac_action",
    "hvac_modes",
    "percentage",
    "supported_features",
)
CELSIUS = "°C"


def _name(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    return (state.attributes.get("friendly_name") if state else None) or entity_id


def _number(value: Any) -> float | int | None:
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return int(num) if num == int(num) else num


def _device_entities(hass: HomeAssistant, device_id: str) -> list[er.RegistryEntry]:
    return [
        e for e in er.async_entries_for_device(er.async_get(hass), device_id) if not e.disabled_by
    ]


def _controller_device_ids(hass: HomeAssistant) -> set[str]:
    return {c["device_id"] for c in find_controllers(hass)}


def _on_controller(hass: HomeAssistant, entity_id: str) -> bool:
    entry = er.async_get(hass).async_get(entity_id)
    return bool(entry and entry.device_id and entry.device_id in _controller_device_ids(hass))


def _is_auto(hass: HomeAssistant, entry: er.RegistryEntry) -> bool:
    if entry.domain != "switch":
        return False
    text = " ".join(
        [entry.entity_id, entry.name or "", entry.original_name or "", _name(hass, entry.entity_id)]
    )
    return "auto" in text.lower()


def _text(hass: HomeAssistant, entry: er.RegistryEntry) -> str:
    return " ".join(
        [entry.entity_id, entry.name or "", entry.original_name or "", _name(hass, entry.entity_id)]
    ).lower()


def _is_calibration(text: str) -> bool:
    return "offset" in text or "calibration" in text


def _is_celsius_number(hass: HomeAssistant, entry: er.RegistryEntry) -> bool:
    if entry.domain != "number":
        return False
    text = _text(hass, entry)
    if _is_calibration(text) or not ("setpoint" in text or "target" in text):
        return False
    state = hass.states.get(entry.entity_id)
    unit = (state.attributes.get("unit_of_measurement") if state else None) or entry.unit_of_measurement
    return unit == CELSIUS


def _is_temperature_sensor(hass: HomeAssistant, entry: er.RegistryEntry) -> bool:
    if entry.domain != "sensor":
        return False
    state = hass.states.get(entry.entity_id)
    cls = (state.attributes.get("device_class") if state else None) or (
        entry.device_class or entry.original_device_class
    )
    return cls == "temperature"


def controller_parts(hass: HomeAssistant, device_id: str) -> dict[str, str | None]:
    """The entity ids of a controller device's auto switch, target number, temperature sensor, select."""
    parts: dict[str, str | None] = {"auto": None, "number": None, "sensor": None, "select": None}
    for entry in sorted(_device_entities(hass, device_id), key=lambda e: e.entity_id):
        if parts["auto"] is None and _is_auto(hass, entry):
            parts["auto"] = entry.entity_id
        elif parts["number"] is None and _is_celsius_number(hass, entry):
            parts["number"] = entry.entity_id
        elif parts["sensor"] is None and _is_temperature_sensor(hass, entry):
            parts["sensor"] = entry.entity_id
        elif parts["select"] is None and entry.domain == "select":
            parts["select"] = entry.entity_id
    return parts


def controller_state(hass: HomeAssistant, device_id: str) -> dict[str, Any]:
    """One normalized heater block; fields of a missing sibling are None."""
    parts = controller_parts(hass, device_id)
    sensor = hass.states.get(parts["sensor"]) if parts["sensor"] else None
    number = hass.states.get(parts["number"]) if parts["number"] else None
    select = hass.states.get(parts["select"]) if parts["select"] else None
    auto = hass.states.get(parts["auto"]) if parts["auto"] else None
    return {
        "temp": _number(sensor.state) if sensor else None,
        "target": _number(number.state) if number else None,
        "heating": bool(auto and auto.state == "on"),
        "min": _number(number.attributes.get("min")) if number else None,
        "max": _number(number.attributes.get("max")) if number else None,
        "presets": list(select.attributes.get("options") or []) if select else [],
    }


def find_controllers(hass: HomeAssistant) -> list[dict[str, str]]:
    """Devices with a °C number and an auto switch: [{entity_id (auto), device_id, name}]."""
    devices = dr.async_get(hass)
    found = []
    seen: set[str] = set()
    for entry in er.async_get(hass).entities.values():
        if entry.device_id is None or entry.device_id in seen or entry.platform == DOMAIN:
            continue
        seen.add(entry.device_id)
        if any(e.domain == "climate" for e in _device_entities(hass, entry.device_id)):
            continue  # a dryer or other climate device is never a chamber heater controller
        parts = controller_parts(hass, entry.device_id)
        if parts["auto"] is None or parts["number"] is None:
            continue
        device = devices.async_get(entry.device_id)
        name = (device and (device.name_by_user or device.name)) or _name(hass, parts["auto"])
        found.append({"entity_id": parts["auto"], "device_id": entry.device_id, "name": name})
    return sorted(found, key=lambda c: c["entity_id"])


def collect_states(
    hass: HomeAssistant,
    watch: list[str],
    controllers: list[dict[str, str]],
    dryers: list[dict[str, Any]] | tuple = (),
) -> dict[str, dict | None]:
    """State of every watched entity (None when Home Assistant lacks it)."""
    from . import dryer

    out: dict[str, dict | None] = {}
    for d in dryers:
        out[d["entity_id"]] = dryer.dryer_state(hass, d["entity_id"], d.get("device_id"))
    for entity_id in watch:
        state = hass.states.get(entity_id)
        if state is None:
            out[entity_id] = None
            continue
        out[entity_id] = {
            "state": state.state,
            "name": state.attributes.get("friendly_name") or entity_id,
            "attributes": {k: state.attributes[k] for k in ATTRS if k in state.attributes},
        }
    devices = dr.async_get(hass)
    for ctl in controllers:
        auto = hass.states.get(ctl["entity_id"])
        if auto is None:
            out[ctl["entity_id"]] = None
            continue
        device = devices.async_get(ctl["device_id"])
        out[ctl["entity_id"]] = {
            "state": auto.state,
            "name": (device and (device.name_by_user or device.name)) or _name(hass, ctl["entity_id"]),
            "heater": controller_state(hass, ctl["device_id"]),
        }
    return out


def list_entities(hass: HomeAssistant, domains: list[str]) -> dict[str, list[dict[str, Any]]]:
    """What the picker asked for; entities of the pygmy platform are left out (no loops)."""
    registry = er.async_get(hass)
    from . import dryer

    out: dict[str, list[dict[str, Any]]] = {}
    relay_devices = _controller_device_ids(hass)
    for domain in domains:
        if domain == "controller":
            out[domain] = find_controllers(hass)
        elif domain == "dryer":
            out[domain] = dryer.list_dryers(hass)
        elif domain in DOMAINS:
            items = []
            for state in hass.states.async_all(domain):
                entry = registry.async_get(state.entity_id)
                if entry and (entry.platform == DOMAIN or entry.device_id in relay_devices):
                    continue
                items.append(
                    {
                        "entity_id": state.entity_id,
                        "name": state.attributes.get("friendly_name") or state.entity_id,
                        "device_id": entry.device_id if entry else None,
                    }
                )
            out[domain] = sorted(items, key=lambda i: i["entity_id"])
    return out


async def _call(hass: HomeAssistant, domain: str, service: str, data: dict[str, Any]) -> None:
    await hass.services.async_call(domain, service, data, blocking=True)


async def run_command(
    hass: HomeAssistant,
    cmd: dict[str, Any],
    watch: list[str],
    controllers: list[dict[str, str]],
    dryers: list[dict[str, Any]] | tuple = (),
) -> dict[str, Any]:
    """Run one command from Pygmy; the answer is {"id", "error"}, never an exception."""
    from . import dryer

    cid = cmd.get("id")
    try:
        entity_id, action, value = cmd.get("entity_id"), cmd.get("action"), cmd.get("value")
        own = next((d for d in dryers if d["entity_id"] == entity_id), None)
        if own is not None and action in ("dry", "off"):
            await dryer.run_dryer(hass, own, action, value)
            return {"id": cid, "error": None}
        if dryer.is_member(hass, list(dryers), str(entity_id)):
            return {
                "id": cid,
                "error": f"{entity_id} is part of a filament dryer: Pygmy drives only its heater, timer and start switch",
            }
        ctl = next((c for c in controllers if c["entity_id"] == entity_id), None)
        if ctl is None and entity_id not in watch:
            return {"id": cid, "error": f"{entity_id} isn't an accessory Pygmy watches"}
        domain = str(entity_id).split(".")[0]
        if domain == "number" and _is_calibration(str(entity_id).lower()):
            return {"id": cid, "error": f"{entity_id} is a calibration setting: Pygmy never writes it"}
        if ctl is None and domain not in DOMAINS:
            return {"id": cid, "error": f"{domain} entities can't be controlled from Pygmy"}
        if ctl is None and _on_controller(hass, str(entity_id)):
            return {
                "id": cid,
                "error": f"{entity_id} is a relay of a heater controller: add the controller as a Chamber heater",
            }
        if ctl is not None:
            await _run_controller(hass, ctl, action, value)
        elif action == "heat":
            data: dict[str, Any] = {"entity_id": entity_id, "temperature": value}
            state = hass.states.get(entity_id)
            if domain == "climate" and state and "heat" in (state.attributes.get("hvac_modes") or []):
                data["hvac_mode"] = "heat"
            await _call(hass, "climate", "set_temperature", data)
        elif action == "speed" and domain == "fan":
            await _call(hass, "fan", "set_percentage", {"entity_id": entity_id, "percentage": value})
        elif action in ("on", "off"):
            await _call(hass, domain, f"turn_{action}", {"entity_id": entity_id})
        else:
            return {"id": cid, "error": f"{action} isn't supported for {entity_id}"}
    except Exception as err:  # reported to Pygmy as text, never raised
        return {"id": cid, "error": str(err) or type(err).__name__}
    return {"id": cid, "error": None}


async def _run_controller(hass: HomeAssistant, ctl: dict[str, str], action: Any, value: Any) -> None:
    parts = controller_parts(hass, ctl["device_id"])
    auto = ctl["entity_id"]
    if auto != parts["auto"]:
        raise ValueError(f"{auto} is not the auto switch of its heater controller")
    if action == "heat":
        if parts["number"] is None:
            raise ValueError("this heater has no temperature setting in Home Assistant")
        await _call(hass, "number", "set_value", {"entity_id": parts["number"], "value": value})
        await _call(hass, "switch", "turn_on", {"entity_id": auto})
    elif action == "off":
        await _call(hass, "switch", "turn_off", {"entity_id": auto})
    elif action == "on":
        await _call(hass, "switch", "turn_on", {"entity_id": auto})
    elif action == "preset":
        if parts["select"] is None:
            raise ValueError("this heater has no presets in Home Assistant")
        await _call(hass, "select", "select_option", {"entity_id": parts["select"], "option": value})
    else:
        raise ValueError(f"{action} isn't supported for this heater")
