"""Config flow for Pygmy."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

import voluptuous as vol

from homeassistant.config_entries import SOURCE_REAUTH, ConfigFlow, ConfigFlowResult
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import (
    PygmyAuthError,
    PygmyClient,
    PygmyConnectionError,
    PygmyError,
    PygmyRefusedError,
    parse_link,
    reason,
)
from .const import (
    APPROVE_POLL,
    APPROVE_TIMEOUT,
    CONF_KEY,
    CONF_URL,
    DOMAIN,
    MQTT_CLEAR_POLL,
    MQTT_CLEAR_WAIT,
)

_LOGGER = logging.getLogger(__name__)

MAX_POLL_ERRORS = 3


class ApprovalEnded(Exception):
    """Pairing by approval ended without a key; abort_reason is the flow abort reason."""

    def __init__(self, abort_reason: str) -> None:
        super().__init__(abort_reason)
        self.abort_reason = abort_reason


class PygmyConfigFlow(ConfigFlow, domain=DOMAIN):
    """Pair with a Pygmy server by approval in the app, or with a pairing link."""

    VERSION = 1

    def __init__(self) -> None:
        self._url = ""
        self._approve_task: asyncio.Task[str] | None = None

    async def _approve(self, url: str) -> str:
        """Ask Pygmy for approval and wait for Allow in its app; returns the key."""
        client = PygmyClient(async_get_clientsession(self.hass), url)
        rid = await client.request_pairing()
        errors = 0
        try:
            async with asyncio.timeout(APPROVE_TIMEOUT):
                while True:
                    try:
                        state = await client.pairing_state(rid)
                    except PygmyConnectionError:
                        # A blip while the user is deciding must not lose the request.
                        errors += 1
                        if errors > MAX_POLL_ERRORS:
                            raise
                        await asyncio.sleep(APPROVE_POLL)
                        continue
                    errors = 0
                    if state.get("state") == "allowed" and state.get("key"):
                        return state["key"]
                    if state.get("state") == "denied":
                        raise ApprovalEnded("denied")
                    if state.get("state") == "expired":
                        raise ApprovalEnded("timeout")
                    await asyncio.sleep(APPROVE_POLL)
        except TimeoutError:
            raise ApprovalEnded("timeout") from None

    async def async_step_zeroconf(
        self, discovery_info: ZeroconfServiceInfo
    ) -> ConfigFlowResult:
        instance = discovery_info.properties.get("id")
        if not instance:
            return self.async_abort(
                reason="cannot_connect",
                description_placeholders={"reason": "Pygmy announced no instance id"},
            )
        host = discovery_info.host
        if ":" in host:
            host = f"[{host}]"
        self._url = f"http://{host}:{discovery_info.port}"
        await self.async_set_unique_id(instance)
        self._abort_if_unique_id_configured(updates={CONF_URL: self._url})
        self.context["title_placeholders"] = {"name": "Pygmy"}
        return await self.async_step_confirm()

    async def async_step_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(
                step_id="confirm", description_placeholders={"url": self._url}
            )
        return await self.async_step_approve()

    async def async_step_approve(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if self._approve_task is None:
            self._approve_task = self.hass.async_create_task(self._approve(self._url))
        if not self._approve_task.done():
            return self.async_show_progress(
                step_id="approve",
                progress_action="approve",
                progress_task=self._approve_task,
            )
        return self.async_show_progress_done(next_step_id="finish")

    async def async_step_finish(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        task, self._approve_task = self._approve_task, None
        try:
            key = task.result()
        except ApprovalEnded as err:
            return self.async_abort(reason=err.abort_reason)
        except PygmyRefusedError as err:
            return self.async_abort(
                reason="refused", description_placeholders={"reason": err.reason}
            )
        except PygmyError as err:
            return self.async_abort(
                reason="cannot_connect", description_placeholders={"reason": reason(err)}
            )
        if self.source == SOURCE_REAUTH:
            entry = self._get_reauth_entry()
            if await self._answers_as_another(entry, key):
                return self.async_abort(reason="wrong_pygmy")
            return self.async_update_reload_and_abort(entry, data_updates={CONF_KEY: key})
        return await self._create_entry(self._url, key)

    async def _answers_as_another(self, entry, key: str) -> bool:
        """True when the address now answers with another Pygmy's instance id."""
        if entry.unique_id in (None, entry.data.get(CONF_URL)):
            return False  # legacy entry: the unique id is not an instance id
        try:
            snap = await PygmyClient(
                async_get_clientsession(self.hass), self._url, key
            ).snapshot()
        except PygmyError as err:
            _LOGGER.warning("Reauth snapshot from %s failed: %s", self._url, reason(err))
            return False
        instance = snap.get("instance")
        return bool(instance) and instance != entry.unique_id

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        self._url = entry_data[CONF_URL]
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        if user_input is None:
            return self.async_show_form(
                step_id="reauth_confirm", description_placeholders={"url": self._url}
            )
        return await self.async_step_approve()

    @callback
    def async_remove(self) -> None:
        if self._approve_task and not self._approve_task.done():
            self._approve_task.cancel()

    async def _create_entry(self, url: str, key: str) -> ConfigFlowResult:
        # Best effort: the first snapshot makes Pygmy clear its own MQTT configs
        # and tells us the instance id. The key is already issued, so never fail here.
        session = async_get_clientsession(self.hass)
        try:
            snap = await PygmyClient(session, url, key).snapshot()
        except PygmyError as err:
            _LOGGER.warning("First snapshot from %s failed: %s", url, reason(err))
        else:
            if snap.get("instance") and snap["instance"] != self.unique_id:
                await self.async_set_unique_id(snap["instance"])
                # The key is already issued and replaced the old one: keep the entry's current.
                self._abort_if_unique_id_configured(updates={CONF_URL: url, CONF_KEY: key})
            await self._wait_mqtt_cleared(snap)
        return self.async_create_entry(title="Pygmy", data={CONF_URL: url, CONF_KEY: key})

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
            else:
                self._async_abort_entries_match({CONF_URL: url})
                if code is None:
                    # No code: ask for approval in the Pygmy app instead.
                    self._url = url
                    return await self.async_step_approve()
                session = async_get_clientsession(self.hass)
                try:
                    key = await PygmyClient(session, url).pair(code)
                except PygmyAuthError:
                    errors["code"] = "invalid_code"
                except PygmyConnectionError as err:
                    errors["base"] = "cannot_connect"
                    placeholders["reason"] = reason(err)
                else:
                    return await self._create_entry(url, key)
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

    async def _wait_mqtt_cleared(self, snap: dict) -> None:
        """Wait until HA dropped Pygmy's MQTT entities, so ours keep the same entity ids (no "_2")."""
        ids = {
            config.get("unique_id")
            for config in (snap.get("configs") or {}).values()
            if isinstance(config, dict) and config.get("unique_id")
        }
        if not ids:
            return
        registry = er.async_get(self.hass)
        loop = asyncio.get_running_loop()
        deadline = loop.time() + MQTT_CLEAR_WAIT
        while True:
            left = sum(
                1
                for entry in registry.entities.values()
                if entry.platform == "mqtt" and entry.unique_id in ids
            )
            if not left:
                return
            if loop.time() >= deadline:
                _LOGGER.warning(
                    "%s MQTT entities from Pygmy still exist after %s s; "
                    "the new entity ids may get a suffix such as _2",
                    left,
                    MQTT_CLEAR_WAIT,
                )
                return
            await asyncio.sleep(MQTT_CLEAR_POLL)
