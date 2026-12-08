"""Config flow for Pygmy."""

from __future__ import annotations

import logging
from typing import Any
from urllib.parse import urlsplit

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import PygmyAuthError, PygmyClient, PygmyConnectionError, PygmyError, parse_link
from .const import CONF_KEY, CONF_URL, DOMAIN

_LOGGER = logging.getLogger(__name__)


class PygmyConfigFlow(ConfigFlow, domain=DOMAIN):
    """Pair with a Pygmy server using the link from the app."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        placeholders = {"url": "", "reason": ""}
        if user_input is not None:
            url, code = parse_link(user_input["link"])
            code = code or (user_input.get("code") or "").strip() or None
            placeholders["url"] = url
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.netloc:
                errors["link"] = "invalid_link"
            elif code is None:
                errors["code"] = "invalid_code"
            else:
                await self.async_set_unique_id(url)
                self._abort_if_unique_id_configured()
                session = async_get_clientsession(self.hass)
                try:
                    key = await PygmyClient(session, url).pair(code)
                except PygmyAuthError:
                    errors["code"] = "invalid_code"
                except PygmyConnectionError as err:
                    errors["base"] = "cannot_connect"
                    placeholders["reason"] = str(err) or type(err.__cause__).__name__
                else:
                    # Best effort: the first snapshot makes Pygmy clear its own
                    # MQTT configs. The code is already spent, so never fail here.
                    try:
                        await PygmyClient(session, url, key).snapshot()
                    except PygmyError as err:
                        _LOGGER.warning("First snapshot from %s failed: %s", url, err)
                    return self.async_create_entry(
                        title="Pygmy", data={CONF_URL: url, CONF_KEY: key}
                    )
        schema = vol.Schema(
            {
                vol.Required("link", default=(user_input or {}).get("link", "")): str,
                vol.Optional("code"): str,
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=schema,
            errors=errors,
            description_placeholders=placeholders,
        )
