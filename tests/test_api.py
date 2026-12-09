import pytest

from custom_components.pygmy.api import (
    PygmyAuthError,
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


async def test_command_503_keeps_reason(hass, aioclient_mock):
    aioclient_mock.post(f"{URL}/ha/command", status=503, json={"error": "Home Assistant is set to MQTT"})
    with pytest.raises(PygmyCommandError) as err:
        await _client(hass).command("t", "p")
    assert err.value.reason == "Home Assistant is set to MQTT"


async def test_timeout_reason_is_not_empty(hass, aioclient_mock):
    aioclient_mock.get(f"{URL}/ha/snapshot", exc=TimeoutError())
    with pytest.raises(PygmyConnectionError) as exc:
        await _client(hass).snapshot()
    assert str(exc.value) == "TimeoutError"


async def test_request_pairing(hass, aioclient_mock):
    aioclient_mock.post(f"{URL}/pair/request", json={"request": "r1"})
    client = PygmyClient(async_get_clientsession(hass), URL)
    assert await client.request_pairing() == "r1"
    assert aioclient_mock.mock_calls[0][2] == {"name": "Home Assistant"}


async def test_request_pairing_refused_has_reason(hass, aioclient_mock):
    aioclient_mock.post(f"{URL}/pair/request", status=429, json={"error": "too many"})
    client = PygmyClient(async_get_clientsession(hass), URL)
    with pytest.raises(PygmyConnectionError, match="too many"):
        await client.request_pairing()


async def test_pairing_state_and_404(hass, aioclient_mock):
    aioclient_mock.get(f"{URL}/pair/request/r1", json={"state": "pending"})
    aioclient_mock.get(f"{URL}/pair/request/r2", status=404, json={"error": "unknown request"})
    client = PygmyClient(async_get_clientsession(hass), URL)
    assert await client.pairing_state("r1") == {"state": "pending"}
    with pytest.raises(PygmyAuthError, match="restarted or the request expired"):
        await client.pairing_state("r2")
