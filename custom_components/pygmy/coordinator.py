"""Polls Pygmy's /ha/snapshot and keeps the merged configs and states."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import PygmyClient, PygmyError
from .const import DOMAIN, UPDATE_INTERVAL, signal_new_config

_LOGGER = logging.getLogger(__name__)


def component_of(topic: str) -> str:
    """'homeassistant/sensor/<node>/<object>/config' -> 'sensor'."""
    return topic.split("/")[1]


_DEVICE_KEYS = (
    "name",
    "model",
    "manufacturer",
    "sw_version",
    "hw_version",
    "serial_number",
    "suggested_area",
    "configuration_url",
)


def device_info(device: dict[str, Any] | None) -> DeviceInfo | None:
    """Map an MQTT-discovery device block to DeviceInfo."""
    if not device:
        return None
    ids = device.get("identifiers") or []
    if isinstance(ids, str):
        ids = [ids]
    info = DeviceInfo(identifiers={(DOMAIN, i) for i in ids})
    for key in _DEVICE_KEYS:
        if device.get(key) is not None:
            info[key] = device[key]
    if via := device.get("via_device"):
        info["via_device"] = (DOMAIN, via)
    return info


class PygmyCoordinator(DataUpdateCoordinator[int]):
    """Merges snapshot deltas; data is the last seq."""

    def __init__(
        self, hass: HomeAssistant, entry: ConfigEntry, client: PygmyClient
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(seconds=UPDATE_INTERVAL),
        )
        self.client = client
        self.seq: int | None = None
        self.configs: dict[str, dict[str, Any]] = {}
        self.states: dict[str, str] = {}

    def topics_for(self, component: str) -> list[str]:
        return [t for t in self.configs if component_of(t) == component]

    def _create_devices(self, topics) -> None:
        """Register devices, parents first, so via_device always resolves."""
        infos = [device_info(self.configs[t].get("device")) for t in topics]
        registry = dr.async_get(self.hass)
        for info in sorted(filter(None, infos), key=lambda i: "via_device" in i):
            registry.async_get_or_create(config_entry_id=self.config_entry.entry_id, **info)

    async def _async_update_data(self) -> int:
        try:
            snap = await self.client.snapshot(since=self.seq)
        except PygmyError as err:
            raise UpdateFailed(str(err)) from err

        for topic, state in (snap.get("states") or {}).items():
            if state is None:
                self.states.pop(topic, None)
            else:
                self.states[topic] = state

        new: dict[str, list[str]] = {}
        registry = er.async_get(self.hass)
        for topic, config in (snap.get("configs") or {}).items():
            component = component_of(topic)
            if config is None:
                old = self.configs.pop(topic, None)
                if old and (
                    entity_id := registry.async_get_entity_id(
                        component, DOMAIN, old["unique_id"]
                    )
                ):
                    registry.async_remove(entity_id)
                continue
            if topic not in self.configs:
                new.setdefault(component, []).append(topic)
            self.configs[topic] = config

        self._create_devices(t for topics in new.values() for t in topics)
        self.seq = snap.get("seq", self.seq)
        for component, topics in new.items():
            async_dispatcher_send(
                self.hass, signal_new_config(self.config_entry.entry_id, component), topics
            )
        return self.seq
