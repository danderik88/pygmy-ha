import pytest

from custom_components.pygmy.api import (
    PygmyClient,
    PygmyCommandError,
    PygmyConnectionError,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession

URL = "https://pygmy.example"


def _client(hass):
    return PygmyClient(async_get_clientsession(hass), URL, "k")


async def test_events(hass, aioclient_mock):
    aioclient_mock.get(f"{URL}/ha/events", json={"seq": 3, "events": []})
    assert (await _client(hass).events(2))["seq"] == 3
    assert aioclient_mock.mock_calls[0][1].query["since"] == "2"


async def test_photo_ok_binary(hass, aioclient_mock):
    aioclient_mock.get(f"{URL}/ha/photo/a", content=b"\xff\xd8\xffjpeg")
    assert await _client(hass).photo("a") == b"\xff\xd8\xffjpeg"


async def test_photo_404(hass, aioclient_mock):
    aioclient_mock.get(f"{URL}/ha/photo/a", status=404)
    assert await _client(hass).photo("a") is None


async def test_command_ok(hass, aioclient_mock):
    aioclient_mock.post(f"{URL}/ha/command", json={"ok": True})
    await _client(hass).command("t", "p")
    assert aioclient_mock.mock_calls[0][2] == {"topic": "t", "payload": "p"}


async def test_command_refused(hass, aioclient_mock):
    aioclient_mock.post(f"{URL}/ha/command", status=400, json={"error": "nope"})
    with pytest.raises(PygmyCommandError) as err:
        await _client(hass).command("t", "p")
    assert err.value.reason == "nope"


async def test_timeout_reason_is_not_empty(hass, aioclient_mock):
    aioclient_mock.get(f"{URL}/ha/snapshot", exc=TimeoutError())
    with pytest.raises(PygmyConnectionError) as exc:
        await _client(hass).snapshot()
    assert str(exc.value) == "TimeoutError"
