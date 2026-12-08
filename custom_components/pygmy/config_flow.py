"""Config flow for Pygmy."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import PygmyAuthError, PygmyClient, PygmyConnectionError, parse_link
from .const import CONF_KEY, CONF_URL, DOMAIN


class PygmyConfigFlow(ConfigFlow, domain=DOMAIN):
    """Pair with a Pygmy server using the link from the app."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        placeholders = {"url": ""}
        if user_input is not None:
            url, code = parse_link(user_input["link"])
            code = code or (user_input.get("code") or "").strip() or None
            placeholders["url"] = url
            if not url.startswith("http") or "://" not in url:
                errors["link"] = "cannot_connect"
            elif code is None:
                errors["code"] = "invalid_code"
            else:
                await self.async_set_unique_id(url)
                self._abort_if_unique_id_configured()
                client = PygmyClient(async_get_clientsession(self.hass), url)
                try:
                    key = await client.pair(code)
                    # First snapshot makes Pygmy clear its own MQTT configs.
                    await PygmyClient(
                        async_get_clientsession(self.hass), url, key
                    ).snapshot()
                except PygmyAuthError:
                    errors["code"] = "invalid_code"
                except PygmyConnectionError:
                    errors["base"] = "cannot_connect"
                else:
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
