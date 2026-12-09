import logging
from ipaddress import ip_address
from unittest.mock import patch

import pytest

from pytest_homeassistant_custom_component.common import MockConfigEntry
from homeassistant.helpers.service_info.zeroconf import ZeroconfServiceInfo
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
    assert result["result"].unique_id == "abcd"
    assert aioclient_mock.mock_calls[-1][3]["Authorization"] == "Bearer k"


async def test_flow_bad_code(hass, aioclient_mock):
    aioclient_mock.post(f"{URL}/pair", status=400, json={"errore": "code not valid"})
    result = await _start(hass, {"link": f"{URL}/app#p=000000"})
    assert result["type"] is FlowResultType.FORM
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


ZURL = "http://192.0.2.10:8765"


def _info(host="192.0.2.10"):
    return ZeroconfServiceInfo(
        ip_address=ip_address(host),
        ip_addresses=[ip_address(host)],
        hostname="pygmy.local.",
        name="Pygmy._pygmy._tcp.local.",
        port=8765,
        properties={"id": "abcd", "path": "/"},
        type="_pygmy._tcp.local.",
    )


async def _discover(hass, host="192.0.2.10"):
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": "zeroconf"}, data=_info(host)
    )


async def _approve_through(hass):
    result = await _discover(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    if result["type"] is not FlowResultType.SHOW_PROGRESS:
        return result  # the answer came so fast that HA already moved on
    assert result["progress_action"] == "approve"
    await hass.async_block_till_done()
    return await hass.config_entries.flow.async_configure(result["flow_id"])


@pytest.fixture(autouse=True)
def fast_polls(monkeypatch):
    monkeypatch.setattr(config_flow, "MQTT_CLEAR_POLL", 0.01)
    monkeypatch.setattr(config_flow, "APPROVE_POLL", 0.01)


async def test_zeroconf_allowed_creates_entry(hass, aioclient_mock, snapshot_data):
    aioclient_mock.post(f"{ZURL}/pair/request", json={"request": "r1"})
    aioclient_mock.get(
        f"{ZURL}/pair/request/r1", json={"state": "allowed", "key": "k"}
    )
    aioclient_mock.get(f"{ZURL}/ha/snapshot", json=snapshot_data)
    result = await _approve_through(hass)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"url": ZURL, "key": "k"}
    assert result["result"].unique_id == "abcd"
    assert aioclient_mock.mock_calls[0][2] == {"name": "Home Assistant"}


async def test_zeroconf_pending_then_allowed(hass, aioclient_mock, snapshot_data):
    aioclient_mock.post(f"{ZURL}/pair/request", json={"request": "r1"})
    aioclient_mock.get(f"{ZURL}/pair/request/r1", json={"state": "pending"})
    aioclient_mock.get(f"{ZURL}/ha/snapshot", json=snapshot_data)
    hass.loop.call_later(
        0.05,
        lambda: (
            aioclient_mock.clear_requests(),
            aioclient_mock.get(
                f"{ZURL}/pair/request/r1", json={"state": "allowed", "key": "k"}
            ),
            aioclient_mock.get(f"{ZURL}/ha/snapshot", json=snapshot_data),
        ),
    )
    result = await _discover(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    await hass.async_block_till_done()
    result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_zeroconf_denied_aborts(hass, aioclient_mock):
    aioclient_mock.post(f"{ZURL}/pair/request", json={"request": "r1"})
    aioclient_mock.get(f"{ZURL}/pair/request/r1", json={"state": "denied"})
    result = await _approve_through(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "denied"


async def test_zeroconf_timeout_aborts(hass, aioclient_mock, monkeypatch):
    monkeypatch.setattr(config_flow, "APPROVE_TIMEOUT", 0.05)
    aioclient_mock.post(f"{ZURL}/pair/request", json={"request": "r1"})
    aioclient_mock.get(f"{ZURL}/pair/request/r1", json={"state": "pending"})
    result = await _approve_through(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "timeout"


async def test_zeroconf_request_lost_aborts(hass, aioclient_mock):
    aioclient_mock.post(f"{ZURL}/pair/request", json={"request": "r1"})
    aioclient_mock.get(
        f"{ZURL}/pair/request/r1", status=404, json={"error": "unknown request"}
    )
    result = await _approve_through(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"
    assert (
        result["description_placeholders"]["reason"]
        == "Pygmy restarted or the request expired: try again"
    )


async def test_zeroconf_refused_by_mode(hass, aioclient_mock):
    msg = "Home Assistant is set to MQTT in Pygmy settings"
    aioclient_mock.post(f"{ZURL}/pair/request", status=503, json={"error": msg})
    result = await _approve_through(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"
    assert result["description_placeholders"]["reason"] == msg


async def test_zeroconf_known_instance_updates_url(hass):
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="abcd",
        data={"url": ZURL, "key": "k"},
    )
    entry.add_to_hass(hass)
    with patch("custom_components.pygmy.async_setup_entry", return_value=True):
        result = await _discover(hass, "192.0.2.11")
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data["url"] == "http://192.0.2.11:8765"


async def test_manual_link_sets_instance_unique_id(hass, aioclient_mock, snapshot_data):
    aioclient_mock.post(f"{URL}/pair", json={"key": "k"})
    aioclient_mock.get(f"{URL}/ha/snapshot", json=snapshot_data)
    result = await _start(hass, {"link": f"{URL}/app#p=123456"})
    assert result["result"].unique_id == snapshot_data["instance"]


async def test_manual_address_without_code_uses_approval(hass, aioclient_mock, snapshot_data):
    aioclient_mock.post(f"{ZURL}/pair/request", json={"request": "r1"})
    aioclient_mock.get(f"{ZURL}/pair/request/r1", json={"state": "allowed", "key": "k"})
    aioclient_mock.get(f"{ZURL}/ha/snapshot", json=snapshot_data)
    result = await _start(hass, {"link": ZURL})
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        await hass.async_block_till_done()
        result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"url": ZURL, "key": "k"}


async def test_reauth_allowed_updates_key(hass, aioclient_mock, snapshot_data):
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="abcd", data={"url": ZURL, "key": "old"}
    )
    entry.add_to_hass(hass)
    aioclient_mock.post(f"{ZURL}/pair/request", json={"request": "r1"})
    aioclient_mock.get(f"{ZURL}/pair/request/r1", json={"state": "allowed", "key": "new"})
    aioclient_mock.get(f"{ZURL}/ha/snapshot", json=snapshot_data)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        await hass.async_block_till_done()
        result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data["key"] == "new"


async def test_repair_existing_instance_updates_key(hass, aioclient_mock, snapshot_data):
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="abcd", data={"url": "http://192.0.2.99:8765", "key": "old"}
    )
    entry.add_to_hass(hass)
    aioclient_mock.post(f"{ZURL}/pair/request", json={"request": "r1"})
    aioclient_mock.get(f"{ZURL}/pair/request/r1", json={"state": "allowed", "key": "new"})
    aioclient_mock.get(f"{ZURL}/ha/snapshot", json={**snapshot_data, "instance": "abcd"})
    with patch("custom_components.pygmy.async_setup_entry", return_value=True):
        result = await _start(hass, {"link": ZURL})
        if result["type"] is FlowResultType.SHOW_PROGRESS:
            await hass.async_block_till_done()
            result = await hass.config_entries.flow.async_configure(result["flow_id"])
        await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data["key"] == "new"
    assert entry.data["url"] == ZURL


async def test_approve_survives_two_poll_errors(hass, aioclient_mock, snapshot_data):
    from custom_components.pygmy.api import PygmyConnectionError

    aioclient_mock.post(f"{ZURL}/pair/request", json={"request": "r1"})
    aioclient_mock.get(f"{ZURL}/ha/snapshot", json=snapshot_data)
    states = [
        PygmyConnectionError("blip"),
        PygmyConnectionError("blip"),
        {"state": "allowed", "key": "k"},
    ]
    with patch("custom_components.pygmy.api.PygmyClient.pairing_state", side_effect=states):
        result = await _approve_through(hass)
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_approve_aborts_after_four_poll_errors(hass, aioclient_mock):
    from custom_components.pygmy.api import PygmyConnectionError

    aioclient_mock.post(f"{ZURL}/pair/request", json={"request": "r1"})
    with patch(
        "custom_components.pygmy.api.PygmyClient.pairing_state",
        side_effect=PygmyConnectionError("down"),
    ):
        result = await _approve_through(hass)
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "cannot_connect"


async def test_zeroconf_ipv6_host_is_bracketed(hass):
    result = await _discover(hass, "fe80::1")
    assert result["description_placeholders"]["url"] == "http://[fe80::1]:8765"


async def test_reauth_aborts_when_address_answers_as_another_pygmy(
    hass, aioclient_mock, snapshot_data
):
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="abcd", data={"url": ZURL, "key": "old"}
    )
    entry.add_to_hass(hass)
    aioclient_mock.post(f"{ZURL}/pair/request", json={"request": "r1"})
    aioclient_mock.get(f"{ZURL}/pair/request/r1", json={"state": "allowed", "key": "new"})
    aioclient_mock.get(f"{ZURL}/ha/snapshot", json={**snapshot_data, "instance": "other"})
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    if result["type"] is FlowResultType.SHOW_PROGRESS:
        await hass.async_block_till_done()
        result = await hass.config_entries.flow.async_configure(result["flow_id"])
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_pygmy"
    assert entry.data["key"] == "old"
