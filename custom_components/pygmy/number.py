"""Numbers from Pygmy configs."""

from __future__ import annotations

from homeassistant.components.number import NumberDeviceClass, NumberEntity, NumberMode
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from . import PygmyConfigEntry
from .entity import PygmyCommandEntity, enum_or_none, setup_platform


async def async_setup_entry(
    hass: HomeAssistant, entry: PygmyConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    setup_platform(hass, entry, async_add_entities, "number", PygmyNumber)


class PygmyNumber(PygmyCommandEntity, NumberEntity):
    def __init__(self, coordinator, topic, config) -> None:
        super().__init__(coordinator, topic, config)
        self._attr_device_class = enum_or_none(NumberDeviceClass, config.get("device_class"))
        self._attr_native_unit_of_measurement = config.get("unit_of_measurement")
        self._attr_native_min_value = config.get("min", 1)
        self._attr_native_max_value = config.get("max", 100)
        self._attr_native_step = config.get("step", 1)
        self._attr_mode = enum_or_none(NumberMode, config.get("mode")) or NumberMode.AUTO

    @property
    def native_value(self) -> float | None:
        value = self.rendered_value()
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    async def async_set_native_value(self, value: float) -> None:
        step = float(self._attr_native_step)
        if step.is_integer() and float(value).is_integer():
            value = int(value)
        await self.async_send(str(value))
