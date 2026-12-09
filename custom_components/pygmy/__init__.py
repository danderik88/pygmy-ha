"""The Pygmy integration."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import PygmyClient
from .const import CONF_KEY, CONF_URL, DOMAIN
from .coordinator import PygmyCoordinator

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.CAMERA,
    Platform.EVENT,
    Platform.LIGHT,
    Platform.NUMBER,
    Platform.SELECT,
    Platform.SENSOR,
    Platform.SWITCH,
]

type PygmyConfigEntry = ConfigEntry[PygmyCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: PygmyConfigEntry) -> bool:
    """Set up Pygmy from a config entry."""
    client = PygmyClient(
        async_get_clientsession(hass), entry.data[CONF_URL], entry.data[CONF_KEY]
    )
    coordinator = PygmyCoordinator(hass, entry, client)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    # Version 0.1.0 used the URL as unique id; discovery matches by instance id.
    instance = coordinator.instance
    if instance and entry.unique_id != instance:
        if any(
            other.unique_id == instance and other.entry_id != entry.entry_id
            for other in hass.config_entries.async_entries(DOMAIN)
        ):
            _LOGGER.warning(
                "Not migrating the unique id of %s: another Pygmy entry already "
                "uses instance %s; remove the duplicate entry",
                entry.title,
                instance,
            )
        else:
            hass.config_entries.async_update_entry(entry, unique_id=instance)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: PygmyConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
