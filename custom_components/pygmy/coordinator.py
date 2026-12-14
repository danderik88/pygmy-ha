"""Polls Pygmy's /ha/snapshot and keeps the merged configs and states."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.template import Template
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from . import accessories
from .api import PygmyAuthError, PygmyClient, PygmyError, reason
from .const import DOMAIN, UPDATE_INTERVAL, signal_event, signal_new_config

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


def device_fields(device: dict[str, Any] | None) -> dict[str, Any] | None:
    """Map an MQTT-discovery device block to device registry fields (no parent link)."""
    if not device:
        return None
    ids = device.get("identifiers") or []
    if isinstance(ids, str):
        ids = [ids]
    if not ids:
        return None
    fields: dict[str, Any] = {"identifiers": {(DOMAIN, i) for i in ids}}
    for key in _DEVICE_KEYS:
        if device.get(key) is not None:
            fields[key] = device[key]
    return fields


def device_info(device: dict[str, Any] | None) -> DeviceInfo | None:
    """DeviceInfo for an entity; the parent link goes through the registry instead."""
    fields = device_fields(device)
    return DeviceInfo(**fields) if fields else None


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
        self.epoch: str | None = None
        self.instance: str | None = None
        self.seq: int | None = None
        # Cursor for /ha/events; events share the snapshot seq counter.
        self.events_since: int | None = None
        self.configs: dict[str, dict[str, Any]] = {}
        self.states: dict[str, str] = {}
        # alias -> {"stream_source", "name"}; stream_source holds credentials, never log it.
        self.photo_failing = False
        self.live: dict[str, dict[str, Any]] = {}
        self.live_cameras: set[str] = set()  # aliases with a live camera entity added
        # Compiled value templates, shared by every entity (one compile per distinct string).
        self.templates: dict[str, Template] = {}
        self._acc_posted: dict[str, Any] | None = None
        self._acc_last_error: str | None = None

    def topics_for(self, component: str) -> list[str]:
        return [t for t in self.configs if component_of(t) == component]

    def _create_devices(self, topics) -> None:
        """Register devices, then link each to its parent by registry id."""
        registry = dr.async_get(self.hass)
        links: list[tuple[str, str]] = []
        for topic in topics:
            device = self.configs[topic].get("device")
            fields = device_fields(device)
            if fields is None:
                continue
            entry = registry.async_get_or_create(
                config_entry_id=self.config_entry.entry_id, **fields
            )
            if parent := device.get("via_device"):
                links.append((entry.id, parent))
        for device_id, parent in links:
            parent_entry = self._find_device(registry, (DOMAIN, parent))
            if parent_entry is not None and parent_entry.id != device_id:
                registry.async_update_device(device_id, via_device_id=parent_entry.id)

    def _find_device(self, registry: dr.DeviceRegistry, identifier: tuple[str, str]):
        """Look a device up by identifier, owned by this entry (identifiers are per entry)."""
        lookup = getattr(registry, "async_get_device_by_identifier", None)
        if lookup is None:  # HA before the per-entry lookup existed
            return registry.async_get_device(identifiers={identifier})
        return lookup(identifier, self.config_entry.entry_id)

    def _restarted(self, snap: dict) -> bool:
        """True when Pygmy restarted since the last reply (new epoch or seq went back)."""
        if self.seq is None:
            return False
        epoch = snap.get("epoch")
        if epoch is not None and self.epoch is not None and epoch != self.epoch:
            return True
        return snap.get("seq", self.seq) < self.seq

    async def _async_update_data(self) -> int:
        try:
            snap = await self.client.snapshot(since=self.seq)
            full = self.seq is None
            event_cursor = self.events_since
            if self._restarted(snap):
                _LOGGER.debug("Pygmy restarted: full resync")
                snap = await self.client.snapshot(since=None)
                full = True
            if full:
                event_cursor = None
        except PygmyAuthError as err:
            raise ConfigEntryAuthFailed(reason(err)) from err
        except PygmyError as err:
            raise UpdateFailed(reason(err)) from err

        configs = dict(snap.get("configs") or {})
        states = dict(snap.get("states") or {})
        if full:
            # A full reply is the whole truth: whatever it lacks is gone.
            configs.update(dict.fromkeys(set(self.configs) - set(configs)))
            states.update(dict.fromkeys(set(self.states) - set(states)))
            self.events_since = snap.get("seq")

        for topic, state in states.items():
            if state is None:
                self.states.pop(topic, None)
            else:
                self.states[topic] = state

        new: dict[str, list[str]] = {}
        for topic, config in configs.items():
            if config is None:
                self._remove(topic)
                continue
            if not config.get("unique_id"):
                _LOGGER.debug("Skipping %s: no unique_id", topic)
                continue
            if topic not in self.configs:
                new.setdefault(component_of(topic), []).append(topic)
            self.configs[topic] = config

        self._update_live(snap.get("live"))
        self._create_devices(t for topics in new.values() for t in topics)
        self.epoch = snap.get("epoch")
        self.instance = snap.get("instance") or self.instance
        self.seq = snap.get("seq", self.seq)
        for component, topics in new.items():
            async_dispatcher_send(
                self.hass, signal_new_config(self.config_entry.entry_id, component), topics
            )
        if event_cursor is not None:
            await self._poll_events(event_cursor)
        try:
            await self._relay_accessories(snap.get("accessories"), full)
        except Exception as err:  # accessories never fail the update
            msg = reason(err)
            if msg != self._acc_last_error:
                self._acc_last_error = msg
                _LOGGER.warning("Accessories relay failed: %s", msg)
            else:
                _LOGGER.debug("Accessories relay failed: %s", msg)
        return self.seq

    async def _relay_accessories(self, acc: dict[str, Any] | None, full: bool) -> None:
        """Run Pygmy's accessory commands and report states, lists and results back."""
        if not acc:
            self._acc_posted = None
            return
        watch = list(acc.get("watch") or [])
        controllers = list(acc.get("controllers") or [])
        dryers = list(acc.get("dryers") or [])
        results = [
            await accessories.run_command(self.hass, cmd, watch, controllers, dryers)
            for cmd in acc.get("commands") or []
        ]
        states = accessories.collect_states(self.hass, watch, controllers, dryers)
        domains = list(acc.get("list") or [])
        if not (full or domains or results or states != self._acc_posted):
            return
        body: dict[str, Any] = {
            "unit": self.hass.config.units.temperature_unit,
            "states": states,
            "results": results,
        }
        if domains:
            body["entities"] = accessories.list_entities(self.hass, domains)
        await self.client.post_accessories(body)
        self._acc_posted = states

    def _update_live(self, live: dict[str, Any] | None) -> None:
        """Track live streams; a reply carrying "live" is the full list."""
        if live is None:
            return
        added = [a for a in live if a not in self.live_cameras]
        self.live = dict(live)
        self._prune_live()
        if added:
            async_dispatcher_send(
                self.hass, signal_new_config(self.config_entry.entry_id, "live"), added
            )

    def _printer_present(self, alias: str) -> bool:
        """True while a config still references the printer's device."""
        ident = (DOMAIN, f"pygmy_{alias}")
        return any(
            (f := device_fields(c.get("device"))) and ident in f["identifiers"]
            for c in self.configs.values()
        )

    def _prune_live(self) -> None:
        """Remove live cameras whose printer left HA (not just a missing stream)."""
        for alias in list(self.live_cameras):
            if alias not in self.live and not self._printer_present(alias):
                self.live_cameras.discard(alias)
                self._remove_entity("camera", f"pygmy_{alias}_live")

    async def _poll_events(self, since: int) -> None:
        try:
            reply = await self.client.events(since)
        except PygmyError as err:
            _LOGGER.debug("Events poll failed: %s", reason(err))
            return
        epoch = reply.get("epoch")
        restarted = epoch is not None and self.epoch is not None and epoch != self.epoch
        if not restarted:
            for event in reply.get("events") or []:
                async_dispatcher_send(
                    self.hass, signal_event(self.config_entry.entry_id), event
                )
        if (seq := reply.get("seq")) is not None:
            self.events_since = seq

    def _remove(self, topic: str) -> None:
        """Drop a config, its registry entity and, when left empty, its device."""
        old = self.configs.pop(topic, None)
        if not old:
            return
        self._remove_entity(component_of(topic), old["unique_id"])
        self._prune_live()

    def _remove_entity(self, component: str, unique_id: str) -> None:
        """Drop a registry entity and, when left empty, its device."""
        entities = er.async_get(self.hass)
        entity_id = entities.async_get_entity_id(component, DOMAIN, unique_id)
        if entity_id is None:
            return
        device_id = entities.async_get(entity_id).device_id
        entities.async_remove(entity_id)
        if device_id is None or er.async_entries_for_device(
            entities, device_id, include_disabled_entities=True
        ):
            return
        devices = dr.async_get(self.hass)
        device = devices.async_get(device_id)
        if device is None:
            return
        # Keep it while a config not yet backed by an entity (later platforms) still uses it.
        for config in self.configs.values():
            fields = device_fields(config.get("device"))
            if fields and fields["identifiers"] & device.identifiers:
                return
        devices.async_remove_device(device_id)
