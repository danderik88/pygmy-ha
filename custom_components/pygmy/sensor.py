"""Sensors from Pygmy configs."""

from __future__ import annotations

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import PygmyConfigEntry
from .entity import PygmyEntity, enum_or_none, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: PygmyConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    setup_platform(hass, entry, async_add_entities, "sensor", PygmySensor)


class PygmySensor(PygmyEntity, SensorEntity):
    def __init__(self, coordinator, topic, config) -> None:
        super().__init__(coordinator, topic, config)
        self._attr_device_class = enum_or_none(SensorDeviceClass, config.get("device_class"))
        self._attr_state_class = enum_or_none(SensorStateClass, config.get("state_class"))
        self._attr_native_unit_of_measurement = config.get("unit_of_measurement")
        self._attr_suggested_display_precision = config.get("suggested_display_precision")

    @property
    def native_value(self) -> str | None:
        value = self.rendered_value()
        return None if value in (None, "", "None") else value
