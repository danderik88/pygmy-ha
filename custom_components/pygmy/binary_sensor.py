"""Binary sensors from Pygmy configs."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import PygmyConfigEntry
from .entity import PygmyEntity, enum_or_none, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: PygmyConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    setup_platform(hass, entry, async_add_entities, "binary_sensor", PygmyBinarySensor)


class PygmyBinarySensor(PygmyEntity, BinarySensorEntity):
    def __init__(self, coordinator, topic, config) -> None:
        super().__init__(coordinator, topic, config)
        self._attr_device_class = enum_or_none(
            BinarySensorDeviceClass, config.get("device_class")
        )

    @property
    def is_on(self) -> bool | None:
        value = self.rendered_value()
        if value == self.config.get("payload_on", "ON"):
            return True
        if value == self.config.get("payload_off", "OFF"):
            return False
        return None
