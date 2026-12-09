"""Generic entity built from a Pygmy MQTT-discovery config."""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError, TemplateError
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.template import Template
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import PygmyAuthError, PygmyCommandError, PygmyError, reason
from .const import DOMAIN, signal_new_config
from .coordinator import PygmyCoordinator, device_info

_LOGGER = logging.getLogger(__name__)

_COMMON = frozenset(
    {
        "unique_id",
        "default_entity_id",
        "name",
        "device",
        "availability_topic",
        "entity_category",
        "icon",
    }
)
_STATE = frozenset({"state_topic", "value_template"})
_ATTRS = frozenset({"json_attributes_topic", "json_attributes_template"})

# Config keys each component understands; the test fails if Pygmy sends a new one.
SUPPORTED_KEYS: dict[str, frozenset[str]] = {
    "sensor": _COMMON
    | _STATE
    | _ATTRS
    | {"device_class", "state_class", "unit_of_measurement", "suggested_display_precision"},
    "binary_sensor": _COMMON | _STATE | _ATTRS | {"device_class", "payload_on", "payload_off"},
    "number": _COMMON
    | _STATE
    | {"command_topic", "min", "max", "step", "mode", "unit_of_measurement", "device_class"},
    "button": _COMMON | {"command_topic", "payload_press", "device_class"},
    "event": _COMMON | {"state_topic", "event_types", "device_class"},
    "light": _COMMON
    | {"command_topic", "state_topic", "state_value_template", "payload_on", "payload_off"},
    "select": _COMMON | _STATE | {"command_topic", "options"},
    "switch": _COMMON
    | _STATE
    | {
        "command_topic",
        "payload_on",
        "payload_off",
        "state_on",
        "state_off",
        "device_class",
    },
    "camera": _COMMON | {"topic"},
}

def alias_from_topic(topic: str | None) -> str | None:
    """'pygmy/<alias>/...' -> alias; None when the topic is missing or malformed."""
    parts = (topic or "").split("/")
    return parts[1] if len(parts) >= 3 and parts[1] else None


def enum_or_none(enum: Callable[[str], Any], value: str | None) -> Any:
    if value is None:
        return None
    try:
        return enum(value)
    except ValueError:
        return None


def setup_platform(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
    component: str,
    factory: Callable[[PygmyCoordinator, str, dict[str, Any]], PygmyEntity],
) -> None:
    """Add entities for known configs now and for new ones as they arrive."""
    coordinator: PygmyCoordinator = entry.runtime_data

    @callback
    def add(topics: list[str]) -> None:
        entities = (
            factory(coordinator, t, coordinator.configs[t])
            for t in topics
            if t in coordinator.configs
        )
        async_add_entities(e for e in entities if e is not None)

    add(coordinator.topics_for(component))
    entry.async_on_unload(
        async_dispatcher_connect(hass, signal_new_config(entry.entry_id, component), add)
    )


class PygmyEntity(CoordinatorEntity[PygmyCoordinator]):
    """Entity whose behaviour comes from a discovery config."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: PygmyCoordinator, topic: str, config: dict[str, Any]
    ) -> None:
        super().__init__(coordinator)
        self._topic = topic
        self._config = config
        self._templates: dict[str, Template] = {}
        self._attr_unique_id = config.get("unique_id")
        self._attr_name = config.get("name")
        self._attr_device_info = device_info(config.get("device"))
        self._attr_icon = config.get("icon")
        self._attr_entity_category = enum_or_none(
            EntityCategory, config.get("entity_category")
        )
        if default_entity_id := config.get("default_entity_id"):
            self.entity_id = default_entity_id

    @property
    def config(self) -> dict[str, Any]:
        """Latest config for this topic (templates may change live)."""
        return self.coordinator.configs.get(self._topic, self._config)

    @property
    def available(self) -> bool:
        if not super().available:
            return False
        topic = self.config.get("availability_topic")
        return topic is None or self.coordinator.states.get(topic, "online") == "online"

    def payload(self, key: str = "state_topic") -> str | None:
        topic = self.config.get(key)
        return self.coordinator.states.get(topic) if topic else None

    def render(self, template_str: str | None, payload: str | None) -> str | None:
        """Render a value template against a raw payload; None on any failure."""
        if payload is None:
            return None
        if not template_str:
            return payload
        try:
            value_json = json.loads(payload)
        except ValueError:
            value_json = None
        template = self._templates.get(template_str)
        if template is None:
            template = self._templates[template_str] = Template(template_str, self.hass)
        try:
            return template.async_render(
                variables={"value": payload, "value_json": value_json},
                parse_result=False,
                log_fn=self._log_template,
            )
        except TemplateError as err:
            _LOGGER.debug("%s: template failed: %s", self.entity_id, err)
            return None

    def _log_template(self, level: int, message: str) -> None:
        # Missing keys are normal (e.g. empty AMS slots): keep them out of the log.
        _LOGGER.debug("%s: %s", self.entity_id, message)

    def rendered_value(self) -> str | None:
        return self.render(self.config.get("value_template"), self.payload())

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        payload = self.payload("json_attributes_topic")
        rendered = self.render(self.config.get("json_attributes_template"), payload)
        if rendered is None:
            return None
        try:
            attrs = json.loads(rendered)
        except ValueError:
            _LOGGER.debug("%s: attributes are not JSON", self.entity_id)
            return None
        return attrs if isinstance(attrs, dict) else None


class PygmyCommandEntity(PygmyEntity):
    """Entity that sends its payloads to Pygmy's command endpoint."""

    async def async_send(self, payload: str) -> None:
        try:
            await self.coordinator.client.command(self.config["command_topic"], payload)
        except PygmyCommandError as err:
            raise HomeAssistantError(err.reason) from err
        except PygmyAuthError as err:
            raise HomeAssistantError(
                "Pygmy refused the key: pair Home Assistant again in Pygmy, Settings, Devices"
            ) from err
        except PygmyError as err:
            raise HomeAssistantError(f"Pygmy did not answer: {reason(err)}") from err
        await self.coordinator.async_request_refresh()
