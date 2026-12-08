"""Switches from Pygmy configs."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchDeviceClass, SwitchEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import PygmyConfigEntry
from .entity import PygmyCommandEntity, enum_or_none, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: PygmyConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    setup_platform(hass, entry, async_add_entities, "switch", PygmySwitch)


class PygmySwitch(PygmyCommandEntity, SwitchEntity):
    def __init__(self, coordinator, topic, config) -> None:
        super().__init__(coordinator, topic, config)
        self._attr_device_class = enum_or_none(SwitchDeviceClass, config.get("device_class"))

    @property
    def is_on(self) -> bool | None:
        config = self.config
        value = self.rendered_value()
        if value == config.get("state_on", config.get("payload_on", "ON")):
            return True
        if value == config.get("state_off", config.get("payload_off", "OFF")):
            return False
        return None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.async_send(self.config.get("payload_on", "ON"))

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.async_send(self.config.get("payload_off", "OFF"))
