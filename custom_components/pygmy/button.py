"""Buttons from Pygmy configs."""

from __future__ import annotations

from homeassistant.components.button import ButtonDeviceClass, ButtonEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import PygmyConfigEntry
from .entity import PygmyCommandEntity, enum_or_none, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: PygmyConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    setup_platform(hass, entry, async_add_entities, "button", PygmyButton)


class PygmyButton(PygmyCommandEntity, ButtonEntity):
    def __init__(self, coordinator, topic, config) -> None:
        super().__init__(coordinator, topic, config)
        self._attr_device_class = enum_or_none(ButtonDeviceClass, config.get("device_class"))

    async def async_press(self) -> None:
        await self.async_send(self.config.get("payload_press", "PRESS"))
