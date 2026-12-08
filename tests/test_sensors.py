import copy
import logging
from unittest.mock import patch

import pytest
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.pygmy.api import PygmyConnectionError
from custom_components.pygmy.const import DOMAIN
from custom_components.pygmy.entity import SUPPORTED_KEYS

PROGRESS_TOPIC = "homeassistant/sensor/pygmy_a1/progress/config"


async def _setup(hass, snapshot_data):
    entry = MockConfigEntry(
        domain=DOMAIN, data={"url": "https://pygmy.example", "key": "k"}
    )
    entry.add_to_hass(hass)
    snap = patch(
        "custom_components.pygmy.api.PygmyClient.snapshot", return_value=snapshot_data
    )
    with snap:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


async def _refresh(hass, entry, **kwargs):
    with patch("custom_components.pygmy.api.PygmyClient.snapshot", **kwargs):
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()


def test_every_fixture_key_supported(snapshot_data):
    for topic, config in snapshot_data["configs"].items():
        if config is None:
            continue
        component = topic.split("/")[1]
        missing = set(config) - SUPPORTED_KEYS[component]
        assert not missing, f"{component}: {missing}"


async def test_progress_sensor_value(hass, snapshot_data):
    await _setup(hass, snapshot_data)
    state = hass.states.get("sensor.pygmy_a1_progress")
    assert state is not None
    assert state.state == "35"
    assert state.attributes["unit_of_measurement"] == "%"


async def test_entity_ids_kept(hass, snapshot_data):
    entry = await _setup(hass, snapshot_data)
    entries = er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    sensors = [e for e in entries if e.domain in ("sensor", "binary_sensor")]
    assert len(sensors) == sum(
        1
        for t, c in snapshot_data["configs"].items()
        if c and t.split("/")[1] in ("sensor", "binary_sensor")
    )
    for e in entries:
        assert e.entity_id.startswith(f"{e.domain}.pygmy_"), e.entity_id


async def test_spaghetti_and_extras_present(hass, snapshot_data):
    await _setup(hass, snapshot_data)
    assert hass.states.get("sensor.pygmy_a1_spaghetti").state == "off"
    assert hass.states.get("sensor.pygmy_a1_spaghetti_score").state == "unknown"
    assert hass.states.get("binary_sensor.pygmy_a1_plate_pending").state == "off"
    assert hass.states.get("binary_sensor.pygmy_a1_connected").state == "on"
    queue = hass.states.get("sensor.pygmy_a1_queue")
    assert queue.state == "2"
    assert queue.attributes["files"] == ["benchy.gcode.3mf", "cube.gcode.3mf"]
    ready = hass.states.get("sensor.pygmy_a1_ready_files")
    assert ready.state == "1"
    assert ready.attributes["files"] == ["clip.gcode.3mf"]
    assert hass.states.get("sensor.pygmy_a1_print_requests").state == "1"
    assert hass.states.get("sensor.pygmy_ams_00600a000008996_humidity").state == "D"


async def test_removed_config_removes_entity(hass, snapshot_data):
    entry = await _setup(hass, snapshot_data)
    registry = er.async_get(hass)
    assert registry.async_get("sensor.pygmy_a1_progress") is not None

    delta = {"seq": 262, "configs": {PROGRESS_TOPIC: None}, "states": {}}
    await _refresh(hass, entry, return_value=delta)
    assert registry.async_get("sensor.pygmy_a1_progress") is None
    assert hass.states.get("sensor.pygmy_a1_progress") is None

    back = {
        "seq": 263,
        "configs": {PROGRESS_TOPIC: snapshot_data["configs"][PROGRESS_TOPIC]},
        "states": {},
    }
    await _refresh(hass, entry, return_value=back)
    assert hass.states.get("sensor.pygmy_a1_progress").state == "35"


async def test_state_delta_updates_value(hass, snapshot_data):
    entry = await _setup(hass, snapshot_data)
    state = snapshot_data["states"]["pygmy/a1/state"].replace(
        '"progress": 35', '"progress": 80'
    )
    await _refresh(
        hass, entry, return_value={"seq": 262, "configs": {}, "states": {"pygmy/a1/state": state}}
    )
    assert hass.states.get("sensor.pygmy_a1_progress").state == "80"


async def test_bad_template_gives_unknown(hass, snapshot_data):
    data = copy.deepcopy(snapshot_data)
    data["configs"][PROGRESS_TOPIC]["value_template"] = "{{ value_json.progress | nofilter }}"
    await _setup(hass, data)
    assert hass.states.get("sensor.pygmy_a1_progress").state == "unknown"


async def test_unreachable_marks_unavailable(hass, snapshot_data, caplog):
    entry = await _setup(hass, snapshot_data)
    caplog.clear()
    with caplog.at_level(logging.DEBUG):
        await _refresh(hass, entry, side_effect=PygmyConnectionError("down"))
        await _refresh(hass, entry, side_effect=PygmyConnectionError("down"))
        assert hass.states.get("sensor.pygmy_a1_progress").state == STATE_UNAVAILABLE
        await _refresh(hass, entry, return_value={"seq": 262, "configs": {}, "states": {}})
    assert hass.states.get("sensor.pygmy_a1_progress").state == "35"
    loud = [
        r
        for r in caplog.records
        if r.levelno >= logging.WARNING and r.name.startswith("custom_components.pygmy")
    ]
    assert len(loud) == 1, [r.getMessage() for r in loud]


@pytest.mark.parametrize("availability", ["offline", "online"])
async def test_availability_topic(hass, snapshot_data, availability):
    data = copy.deepcopy(snapshot_data)
    data["states"]["pygmy/availability"] = availability
    await _setup(hass, data)
    state = hass.states.get("sensor.pygmy_a1_progress").state
    assert (state == STATE_UNAVAILABLE) is (availability == "offline")


async def test_devices_linked_and_log_quiet(hass, snapshot_data, caplog):
    from homeassistant.helpers import device_registry as dr

    with caplog.at_level(logging.WARNING):
        await _setup(hass, snapshot_data)
    devices = dr.async_get(hass)
    a1 = devices.async_get_device(identifiers={(DOMAIN, "pygmy_a1")})
    ams = devices.async_get_device(identifiers={(DOMAIN, "pygmy_ams_00600a000008996")})
    assert ams.via_device_id == a1.id
    noisy = [
        r.getMessage()
        for r in caplog.records
        if r.levelno >= logging.WARNING and r.name != "homeassistant.loader"
    ]
    assert not noisy, noisy
