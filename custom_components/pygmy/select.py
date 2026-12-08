"""Selects from Pygmy configs."""

from __future__ import annotations

from homeassistant.components.select import SelectEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import PygmyConfigEntry
from .entity import PygmyCommandEntity, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: PygmyConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    setup_platform(hass, entry, async_add_entities, "select", PygmySelect)


class PygmySelect(PygmyCommandEntity, SelectEntity):
    @property
    def options(self) -> list[str]:
        return list(self.config.get("options") or [])

    @property
    def current_option(self) -> str | None:
        value = self.rendered_value()
        return value if value in self.options else None

    async def async_select_option(self, option: str) -> None:
        await self.async_send(option)
