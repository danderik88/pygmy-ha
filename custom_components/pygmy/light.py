"""Lights (default MQTT schema, on/off only) from Pygmy configs."""

from __future__ import annotations

from typing import Any

from homeassistant.components.light import ColorMode, LightEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import PygmyConfigEntry
from .entity import PygmyCommandEntity, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: PygmyConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    setup_platform(hass, entry, async_add_entities, "light", PygmyLight)


class PygmyLight(PygmyCommandEntity, LightEntity):
    _attr_color_mode = ColorMode.ONOFF
    _attr_supported_color_modes = {ColorMode.ONOFF}

    @property
    def is_on(self) -> bool | None:
        config = self.config
        value = self.render(config.get("state_value_template"), self.payload())
        if value == config.get("payload_on", "ON"):
            return True
        if value == config.get("payload_off", "OFF"):
            return False
        return None

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.async_send(self.config.get("payload_on", "ON"))

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.async_send(self.config.get("payload_off", "OFF"))
