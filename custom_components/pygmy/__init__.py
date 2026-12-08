"""The Pygmy integration."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import PygmyClient
from .const import CONF_KEY, CONF_URL

type PygmyConfigEntry = ConfigEntry[PygmyClient]


async def async_setup_entry(hass: HomeAssistant, entry: PygmyConfigEntry) -> bool:
    """Set up Pygmy from a config entry (platforms come in later tasks)."""
    entry.runtime_data = PygmyClient(
        async_get_clientsession(hass), entry.data[CONF_URL], entry.data[CONF_KEY]
    )
    return True


async def async_unload_entry(hass: HomeAssistant, entry: PygmyConfigEntry) -> bool:
    return True
