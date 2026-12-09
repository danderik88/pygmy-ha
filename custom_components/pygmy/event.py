"""Event entities from Pygmy configs."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import PygmyConfigEntry
from .const import signal_event
from .entity import PygmyEntity, alias_from_topic, setup_platform

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: PygmyConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    setup_platform(hass, entry, async_add_entities, "event", _make)


def _make(coordinator, topic, config) -> PygmyEvent | None:
    alias = alias_from_topic(config.get("state_topic"))
    if alias is None:
        _LOGGER.debug("Skipping %s: no alias in state_topic", topic)
        return None
    return PygmyEvent(coordinator, topic, config, alias)


class PygmyEvent(PygmyEntity, EventEntity):
    def __init__(self, coordinator, topic, config, alias: str) -> None:
        super().__init__(coordinator, topic, config)
        self._attr_event_types = list(config.get("event_types") or [])
        self._alias = alias

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(
            async_dispatcher_connect(
                self.hass, signal_event(self.coordinator.config_entry.entry_id), self._handle
            )
        )

    @callback
    def _handle(self, event: dict[str, Any]) -> None:
        if event.get("alias") != self._alias:
            return
        event_type = event.get("event_type")
        if event_type not in self._attr_event_types:
            _LOGGER.debug("%s: event type %s not listed, skipped", self.entity_id, event_type)
            return
        self._trigger_event(
            event_type, {"title": event.get("title"), "message": event.get("message")}
        )
        self.async_write_ha_state()
