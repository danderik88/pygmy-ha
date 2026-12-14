"""Async client for the Pygmy HTTP API."""

from __future__ import annotations

import asyncio
import json
from typing import Any
from urllib.parse import parse_qs, urlsplit

import aiohttp

from .const import REQUEST_TIMEOUT


class PygmyError(Exception):
    """Base error."""


class PygmyConnectionError(PygmyError):
    """Network error, timeout or server unavailable."""


class PygmyAuthError(PygmyError):
    """Bad pairing code or bad key."""


class PygmyRefusedError(PygmyError):
    """Pygmy answered with an error and said why (pairing refused)."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class PygmyCommandError(PygmyError):
    """Pygmy refused a command."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def reason(err: BaseException) -> str:
    """Why an exception happened, never empty (a TimeoutError has no message)."""
    return str(err) or type(err).__name__


def parse_link(text: str) -> tuple[str, str | None]:
    """Split a pairing link into (origin, code); a bare URL gives code None."""
    parts = urlsplit(text.strip())
    base = f"{parts.scheme}://{parts.netloc}"
    code = parse_qs(parts.fragment).get("p", [None])[0]
    return base, code


class PygmyClient:
    """Talks to one Pygmy server."""

    def __init__(
        self, session: aiohttp.ClientSession, base_url: str, key: str | None = None
    ) -> None:
        self._session = session
        self._base = base_url.rstrip("/")
        self._key = key

    async def _request(
        self, method: str, path: str, *, ok_404: bool = False, decode: bool = True,
        keep_5xx: bool = False, **kwargs: Any
    ) -> tuple[int, Any, bytes]:
        headers = {"Authorization": f"Bearer {self._key}"} if self._key else {}
        try:
            async with asyncio.timeout(REQUEST_TIMEOUT):
                async with self._session.request(
                    method, self._base + path, headers=headers, **kwargs
                ) as resp:
                    raw = await resp.read()
                    status = resp.status
                    data = None
                    if decode:
                        try:
                            data = json.loads(raw)
                        except ValueError:
                            pass
        except (aiohttp.ClientError, TimeoutError) as err:
            raise PygmyConnectionError(reason(err)) from err
        if status == 401:
            raise PygmyAuthError("unauthorized")
        if status == 404 and ok_404:
            return status, data, raw
        if status >= 500 and not (keep_5xx and _reason(data)):
            raise PygmyConnectionError(_reason(data) or f"HTTP {status}")
        return status, data, raw

    async def pair(self, code: str) -> str:
        """Exchange a pairing code for a key."""
        status, data, _ = await self._request("POST", "/pair", json={"code": code})
        if status == 400:
            raise PygmyAuthError(_reason(data) or "code not valid")
        if status != 200 or not isinstance(data, dict):
            raise PygmyConnectionError(f"unexpected pair reply ({status})")
        if not data.get("key"):
            raise PygmyAuthError("Pygmy did not return a key")
        return data["key"]

    async def request_pairing(self, name: str = "Home Assistant") -> str:
        """Ask Pygmy for approval in its app; returns the request id."""
        status, data, _ = await self._request(
            "POST", "/pair/request", json={"name": name}, keep_5xx=True
        )
        if status >= 500 and _reason(data):
            raise PygmyRefusedError(_reason(data))
        if status != 200 or not isinstance(data, dict) or not data.get("request"):
            raise PygmyConnectionError(_reason(data) or f"unexpected reply ({status})")
        return str(data["request"])

    async def pairing_state(self, rid: str) -> dict:
        """State of a pairing request: pending, denied, expired or allowed (with key)."""
        status, data, _ = await self._request(
            "GET", f"/pair/request/{rid}", ok_404=True
        )
        if status == 404:
            raise PygmyAuthError("Pygmy restarted or the request expired: try again")
        return self._ok(status, data)

    async def snapshot(self, since: int | None = None) -> dict:
        params = {"since": since} if since is not None else None
        status, data, _ = await self._request("GET", "/ha/snapshot", params=params)
        return self._ok(status, data)

    async def events(self, since: int) -> dict:
        status, data, _ = await self._request(
            "GET", "/ha/events", params={"since": since}
        )
        return self._ok(status, data)

    async def photo(self, alias: str) -> bytes | None:
        status, _, raw = await self._request(
            "GET", f"/ha/photo/{alias}", ok_404=True, decode=False
        )
        return raw if status == 200 else None

    async def command(self, topic: str, payload: str) -> None:
        status, data, _ = await self._request(
            "POST", "/ha/command", json={"topic": topic, "payload": payload}, keep_5xx=True
        )
        if status == 400 or (status >= 500 and _reason(data)):
            raise PygmyCommandError(_reason(data) or "refused")
        if status != 200:
            raise PygmyConnectionError(f"unexpected reply ({status})")

    async def post_accessories(self, body: dict) -> None:
        status, data, _ = await self._request(
            "POST", "/ha/accessories", json=body, keep_5xx=True
        )
        if status == 400 or (status >= 500 and _reason(data)):
            raise PygmyCommandError(_reason(data) or "refused")
        if status != 200:
            raise PygmyConnectionError(f"unexpected reply ({status})")

    @staticmethod
    def _ok(status: int, data: Any) -> dict:
        if status != 200 or not isinstance(data, dict):
            raise PygmyConnectionError(f"unexpected reply ({status})")
        return data


def _reason(data: Any) -> str | None:
    if isinstance(data, dict):
        return data.get("error") or data.get("errore")
    return None
