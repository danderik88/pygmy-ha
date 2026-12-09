import logging

from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er

from custom_components.pygmy import config_flow

from custom_components.pygmy.api import parse_link
from custom_components.pygmy.const import DOMAIN

URL = "https://pygmy.example"


def test_parse_link():
    assert parse_link("https://h.example/app#p=123456") == ("https://h.example", "123456")
    assert parse_link("http://10.0.0.1:8080") == ("http://10.0.0.1:8080", None)


async def _start(hass, user_input):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input
    )


async def test_flow_ok(hass, aioclient_mock, snapshot_data):
    aioclient_mock.post(f"{URL}/pair", json={"key": "k"})
    aioclient_mock.get(f"{URL}/ha/snapshot", json=snapshot_data)
    result = await _start(hass, {"link": f"{URL}/app#p=123456"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Pygmy"
    assert result["data"] == {"url": URL, "key": "k"}
    assert result["result"].unique_id == URL
    assert aioclient_mock.mock_calls[-1][3]["Authorization"] == "Bearer k"


async def test_flow_bad_code(hass, aioclient_mock):
    aioclient_mock.post(f"{URL}/pair", status=400, json={"errore": "code not valid"})
    result = await _start(hass, {"link": f"{URL}/app#p=000000"})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"code": "invalid_code"}


async def test_flow_missing_code(hass):
    result = await _start(hass, {"link": URL})
    assert result["errors"] == {"code": "invalid_code"}


async def test_flow_code_field(hass, aioclient_mock, snapshot_data):
    aioclient_mock.post(f"{URL}/pair", json={"key": "k2"})
    aioclient_mock.get(f"{URL}/ha/snapshot", json=snapshot_data)
    result = await _start(hass, {"link": URL, "code": "654321"})
    assert result["data"]["key"] == "k2"


async def test_flow_unreachable(hass, aioclient_mock):
    import aiohttp

    aioclient_mock.post(f"{URL}/pair", exc=aiohttp.ClientConnectionError())
    result = await _start(hass, {"link": f"{URL}/app#p=123456"})
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "cannot_connect"}


async def test_flow_duplicate_aborts(hass, aioclient_mock, snapshot_data):
    aioclient_mock.post(f"{URL}/pair", json={"key": "k"})
    aioclient_mock.get(f"{URL}/ha/snapshot", json=snapshot_data)
    await _start(hass, {"link": f"{URL}/app#p=123456"})
    result = await _start(hass, {"link": f"{URL}/app#p=654321"})
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_flow_snapshot_failure_still_creates_entry(hass, aioclient_mock):
    aioclient_mock.post(f"{URL}/pair", json={"key": "k"})
    aioclient_mock.get(f"{URL}/ha/snapshot", status=503, json={"error": "starting"})
    result = await _start(hass, {"link": f"{URL}/app#p=123456"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"]["key"] == "k"


async def test_flow_invalid_link(hass):
    for bad in ("foo", "httpx://h", "https://"):
        result = await _start(hass, {"link": bad})
        assert result["type"] is FlowResultType.FORM
        assert result["errors"] == {"link": "invalid_link"}, bad


async def test_flow_unreachable_reason(hass, aioclient_mock):
    import aiohttp

    aioclient_mock.post(f"{URL}/pair", exc=aiohttp.ClientConnectionError("boom"))
    result = await _start(hass, {"link": f"{URL}/app#p=123456"})
    assert "boom" in result["description_placeholders"]["reason"]
    assert result["description_placeholders"]["url"] == URL


async def test_flow_pair_empty_key(hass, aioclient_mock):
    aioclient_mock.post(f"{URL}/pair", json={"key": ""})
    result = await _start(hass, {"link": f"{URL}/app#p=123456"})
    assert result["errors"] == {"code": "invalid_code"}


async def test_flow_unreachable_timeout_has_reason(hass, aioclient_mock):
    aioclient_mock.post(f"{URL}/pair", exc=TimeoutError())
    result = await _start(hass, {"link": f"{URL}/app#p=123456"})
    assert result["errors"] == {"base": "cannot_connect"}
    assert result["description_placeholders"]["reason"] == "TimeoutError"


def _mqtt_entity(hass, snapshot_data):
    uid = next(iter(snapshot_data["configs"].values()))["unique_id"]
    registry = er.async_get(hass)
    return registry, registry.async_get_or_create("sensor", "mqtt", uid).entity_id


async def test_flow_waits_for_mqtt_entities_to_go(
    hass, aioclient_mock, snapshot_data, monkeypatch, caplog
):
    monkeypatch.setattr(config_flow, "MQTT_CLEAR_POLL", 0.01)
    aioclient_mock.post(f"{URL}/pair", json={"key": "k"})
    aioclient_mock.get(f"{URL}/ha/snapshot", json=snapshot_data)
    registry, entity_id = _mqtt_entity(hass, snapshot_data)
    hass.loop.call_later(0.05, registry.async_remove, entity_id)
    with caplog.at_level(logging.WARNING):
        result = await _start(hass, {"link": f"{URL}/app#p=123456"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert registry.async_get(entity_id) is None
    assert "suffix" not in caplog.text


async def test_flow_mqtt_wait_times_out_and_warns(
    hass, aioclient_mock, snapshot_data, monkeypatch, caplog
):
    monkeypatch.setattr(config_flow, "MQTT_CLEAR_POLL", 0.01)
    monkeypatch.setattr(config_flow, "MQTT_CLEAR_WAIT", 0.05)
    aioclient_mock.post(f"{URL}/pair", json={"key": "k"})
    aioclient_mock.get(f"{URL}/ha/snapshot", json=snapshot_data)
    _mqtt_entity(hass, snapshot_data)
    with caplog.at_level(logging.WARNING):
        result = await _start(hass, {"link": f"{URL}/app#p=123456"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert "MQTT entities from Pygmy still exist" in caplog.text
    assert "_2" in caplog.text
