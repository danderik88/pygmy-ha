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
    with patch("custom_components.pygmy.api.PygmyClient.snapshot", **kwargs) as mock:
        await entry.runtime_data.async_refresh()
        await hass.async_block_till_done()
    return mock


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
        if r.levelno >= logging.WARNING and r.name not in ("homeassistant.loader", "aiohttp_fast_zlib")
    ]
    assert not noisy, noisy


AMS_PREFIX = "homeassistant/sensor/pygmy_ams_00600a000008996/"


def _full_without_progress(snapshot_data, seq, epoch=None):
    full = copy.deepcopy(snapshot_data)
    full["seq"] = seq
    if epoch:
        full["epoch"] = epoch
    del full["configs"][PROGRESS_TOPIC]
    full["states"]["pygmy/a1/state"] = full["states"]["pygmy/a1/state"].replace(
        '"queue_count": 2', '"queue_count": 5'
    )
    return full


async def _check_resynced(hass, entry, mock, seq):
    assert mock.call_args_list[-1].kwargs == {"since": None}
    assert er.async_get(hass).async_get("sensor.pygmy_a1_progress") is None
    assert hass.states.get("sensor.pygmy_a1_progress") is None
    assert hass.states.get("sensor.pygmy_a1_queue").state == "5"
    assert entry.runtime_data.seq == seq
    assert entry.runtime_data.events_since == seq


async def test_epoch_change_full_resync(hass, snapshot_data):
    data = copy.deepcopy(snapshot_data)
    data["epoch"] = "aaaa"
    entry = await _setup(hass, data)
    assert entry.runtime_data.events_since == 261
    delta = {"epoch": "bbbb", "seq": 300, "configs": {}, "states": {}}
    mock = await _refresh(
        hass, entry, side_effect=[delta, _full_without_progress(snapshot_data, 300, "bbbb")]
    )
    assert mock.call_count == 2
    await _check_resynced(hass, entry, mock, 300)


async def test_seq_backwards_without_epoch_full_resync(hass, snapshot_data):
    entry = await _setup(hass, snapshot_data)
    delta = {"seq": 3, "configs": {}, "states": {}}
    mock = await _refresh(
        hass, entry, side_effect=[delta, _full_without_progress(snapshot_data, 4)]
    )
    await _check_resynced(hass, entry, mock, 4)


async def test_same_epoch_no_resync(hass, snapshot_data):
    data = copy.deepcopy(snapshot_data)
    data["epoch"] = "aaaa"
    entry = await _setup(hass, data)
    mock = await _refresh(
        hass, entry, return_value={"epoch": "aaaa", "seq": 262, "configs": {}, "states": {}}
    )
    assert mock.call_count == 1
    assert hass.states.get("sensor.pygmy_a1_progress").state == "35"


async def test_numeric_sensor_with_text_value(hass, snapshot_data, caplog):
    data = copy.deepcopy(snapshot_data)
    data["configs"][PROGRESS_TOPIC]["value_template"] = "{{ 'abc' }}"
    with caplog.at_level(logging.WARNING):
        await _setup(hass, data)
    assert hass.states.get("sensor.pygmy_a1_progress").state == "unknown"
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


async def test_numeric_sensor_float(hass, snapshot_data):
    data = copy.deepcopy(snapshot_data)
    data["configs"][PROGRESS_TOPIC]["value_template"] = "{{ '21.5' }}"
    await _setup(hass, data)
    assert hass.states.get("sensor.pygmy_a1_progress").state == "21.5"


def test_device_without_identifiers():
    from custom_components.pygmy.coordinator import device_info

    assert device_info({"name": "x"}) is None
    assert device_info({"identifiers": [], "name": "x"}) is None


async def test_config_without_unique_id_skipped(hass, snapshot_data):
    data = copy.deepcopy(snapshot_data)
    bad = copy.deepcopy(data["configs"][PROGRESS_TOPIC])
    del bad["unique_id"]
    bad["default_entity_id"] = "sensor.pygmy_a1_bad"
    data["configs"]["homeassistant/sensor/pygmy_a1/bad/config"] = bad
    entry = await _setup(hass, data)
    assert hass.states.get("sensor.pygmy_a1_bad") is None
    assert hass.states.get("sensor.pygmy_a1_progress").state == "35"
    delta = {"seq": 262, "configs": {"homeassistant/sensor/pygmy_a1/bad/config": None}, "states": {}}
    await _refresh(hass, entry, return_value=delta)


async def test_empty_device_removed(hass, snapshot_data):
    from homeassistant.helpers import device_registry as dr

    entry = await _setup(hass, snapshot_data)
    devices = dr.async_get(hass)
    ams_id = {(DOMAIN, "pygmy_ams_00600a000008996")}
    ams_topics = [
        t for t, c in snapshot_data["configs"].items()
        if c and c["device"]["identifiers"] == ["pygmy_ams_00600a000008996"]
    ]
    first, rest = ams_topics[:1], ams_topics[1:]
    await _refresh(hass, entry, return_value={"seq": 262, "configs": dict.fromkeys(first), "states": {}})
    assert devices.async_get_device(identifiers=ams_id) is not None
    await _refresh(hass, entry, return_value={"seq": 263, "configs": dict.fromkeys(rest), "states": {}})
    assert devices.async_get_device(identifiers=ams_id) is None
    assert devices.async_get_device(identifiers={(DOMAIN, "pygmy_a1")}) is not None


async def test_auth_failure_starts_reauth(hass, aioclient_mock):
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id="abcd", data={"url": "https://pygmy.example", "key": "k"}
    )
    entry.add_to_hass(hass)
    aioclient_mock.get("https://pygmy.example/ha/snapshot", status=401)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress_by_handler(DOMAIN)
    assert [f["context"]["source"] for f in flows] == ["reauth"]


async def test_legacy_url_unique_id_migrates(hass, snapshot_data):
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="https://pygmy.example",
        data={"url": "https://pygmy.example", "key": "k"},
    )
    entry.add_to_hass(hass)
    with patch(
        "custom_components.pygmy.api.PygmyClient.snapshot", return_value=snapshot_data
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.unique_id == "abcd"


async def test_legacy_migration_skipped_when_instance_taken(hass, snapshot_data, caplog):
    owner = MockConfigEntry(domain=DOMAIN, unique_id="abcd", data={"url": "https://a.example", "key": "k"})
    owner.add_to_hass(hass)
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id="https://pygmy.example",
        data={"url": "https://pygmy.example", "key": "k"},
    )
    entry.add_to_hass(hass)
    with (
        patch("custom_components.pygmy.api.PygmyClient.snapshot", return_value=snapshot_data),
        caplog.at_level(logging.WARNING),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    assert entry.unique_id == "https://pygmy.example"
    assert "Not migrating the unique id" in caplog.text


# The device_info deprecations only fire on HA 2026.12+ (this test HA is older, so it
# cannot fail here); verified live on HA 2026.12.1.
async def test_no_deprecated_device_info(hass, snapshot_data, caplog):
    with caplog.at_level(logging.DEBUG):
        await _setup(hass, snapshot_data)
    bad = [
        r.getMessage()
        for r in caplog.records
        if "deprecated" in r.getMessage().lower() and "pygmy" in (r.pathname + r.getMessage()).lower()
    ]
    assert not bad, bad


async def test_templates_compiled_once(hass, snapshot_data):
    from homeassistant.helpers.template import Template

    compiled = []
    original = Template.__init__

    def spy(self, template, *args, **kwargs):
        compiled.append(template)
        original(self, template, *args, **kwargs)

    with patch.object(Template, "__init__", spy):
        entry = await _setup(hass, snapshot_data)
        first = len(compiled)
        for seq in (262, 263, 264):
            await _refresh(hass, entry, return_value={"seq": seq, "configs": {}, "states": {}})
    assert len(compiled) == first
    assert len(compiled) == len(set(compiled))


async def test_device_lookup_new_and_old_api(hass, snapshot_data):
    from homeassistant.helpers import device_registry as dr

    entry = await _setup(hass, snapshot_data)
    coordinator = entry.runtime_data
    registry = dr.async_get(hass)
    ident = (DOMAIN, "pygmy_a1")
    expected = registry.async_get_device(identifiers={ident})

    # Old HA: no async_get_device_by_identifier.
    assert coordinator._find_device(registry, ident).id == expected.id

    class New:
        def __init__(self, result):
            self.result = result

        def async_get_device_by_identifier(self, identifier, config_entry_id):
            assert identifier == ident
            assert config_entry_id == entry.entry_id
            return self.result

    assert coordinator._find_device(New(expected), ident) is expected
    assert coordinator._find_device(New(None), ident) is None
