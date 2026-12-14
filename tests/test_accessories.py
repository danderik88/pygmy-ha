import copy
from unittest.mock import AsyncMock, patch

from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_mock_service

from custom_components.pygmy import accessories
from custom_components.pygmy.const import DOMAIN

POST = "custom_components.pygmy.api.PygmyClient.post_accessories"


def _make_controller(hass, with_auto=True):
    """Fake shape (b) device: temperature sensor, °C number, auto switch, relay switch, select."""
    entry = MockConfigEntry(domain="test", data={})
    entry.add_to_hass(hass)
    dev = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", "chamber")}, name="Test Chamber"
    )
    reg = er.async_get(hass)

    def add(domain, object_id, state, **attrs):
        reg.async_get_or_create(domain, "test", object_id, device_id=dev.id, suggested_object_id=object_id)
        hass.states.async_set(f"{domain}.{object_id}", state, attrs)

    add("sensor", "test_chamber_temp", "38.5", device_class="temperature", unit_of_measurement="°C")
    add("number", "test_chamber_target", "45", unit_of_measurement="°C", min=20, max=60)
    add("switch", "test_chamber_heater", "off", friendly_name="Test Chamber Heater")
    add("select", "test_chamber_preset", "PLA", options=["PLA", "ABS"])
    if with_auto:
        add("switch", "test_chamber_auto", "on", friendly_name="Test Chamber Auto")
    return dev


def test_collect_states_whitelist(hass):
    hass.states.async_set(
        "climate.test_chamber", "heat",
        {"current_temperature": 38.5, "temperature": 45, "friendly_name": "Chamber", "secret": 1},
    )
    out = accessories.collect_states(hass, ["climate.test_chamber", "fan.gone"], [])
    assert out["climate.test_chamber"] == {
        "state": "heat", "name": "Chamber",
        "attributes": {"current_temperature": 38.5, "temperature": 45},
    }
    assert out["fan.gone"] is None


async def test_list_excludes_pygmy(hass):
    reg = er.async_get(hass)
    reg.async_get_or_create("switch", DOMAIN, "pygmy_x", suggested_object_id="pygmy_x")
    hass.states.async_set("switch.test_plug", "on", {"friendly_name": "Plug"})
    out = accessories.list_entities(hass, ["switch"])
    assert out == {"switch": [{"entity_id": "switch.test_plug", "name": "Plug", "device_id": None}]}


async def test_heat_calls_set_temperature(hass):
    calls = async_mock_service(hass, "climate", "set_temperature")
    hass.states.async_set("climate.test_chamber", "off", {"hvac_modes": ["off", "heat"]})
    cmd = {"id": "a", "entity_id": "climate.test_chamber", "action": "heat", "value": 45}
    res = await accessories.run_command(hass, cmd, ["climate.test_chamber"], [])
    assert res == {"id": "a", "error": None}
    assert calls[0].data == {"entity_id": "climate.test_chamber", "temperature": 45, "hvac_mode": "heat"}


async def test_controller_found_and_state(hass):
    dev = _make_controller(hass)
    other = MockConfigEntry(domain="test", data={})
    other.add_to_hass(hass)
    plain = dr.async_get(hass).async_get_or_create(
        config_entry_id=other.entry_id, identifiers={("test", "plain")}, name="Plain"
    )
    er.async_get(hass).async_get_or_create("switch", "test", "plain_sw", device_id=plain.id)
    found = accessories.find_controllers(hass)
    assert found == [{"entity_id": "switch.test_chamber_auto", "device_id": dev.id, "name": "Test Chamber"}]
    assert accessories.controller_state(hass, dev.id) == {
        "temp": 38.5, "target": 45, "heating": True, "min": 20, "max": 60, "presets": ["PLA", "ABS"],
    }
    states = accessories.collect_states(hass, [], found)
    assert states["switch.test_chamber_auto"]["heater"]["heating"] is True


async def test_controller_without_auto_not_listed(hass):
    _make_controller(hass, with_auto=False)
    assert accessories.find_controllers(hass) == []


async def test_controller_heat_and_stop(hass):
    dev = _make_controller(hass)
    ctl = [{"entity_id": "switch.test_chamber_auto", "device_id": dev.id}]
    calls = []

    def record(domain, service):
        async def handler(call):
            calls.append((domain, service, dict(call.data)))

        hass.services.async_register(domain, service, handler)

    for dom, svc in (("number", "set_value"), ("switch", "turn_on"), ("switch", "turn_off"), ("select", "select_option")):
        record(dom, svc)
    for cid, action, value in (("h", "heat", 45), ("o", "off", None), ("p", "preset", "ABS")):
        cmd = {"id": cid, "entity_id": "switch.test_chamber_auto", "action": action, "value": value}
        assert (await accessories.run_command(hass, cmd, [], ctl))["error"] is None
    assert calls == [
        ("number", "set_value", {"entity_id": "number.test_chamber_target", "value": 45}),
        ("switch", "turn_on", {"entity_id": "switch.test_chamber_auto"}),
        ("switch", "turn_off", {"entity_id": "switch.test_chamber_auto"}),
        ("select", "select_option", {"entity_id": "select.test_chamber_preset", "option": "ABS"}),
    ]
    assert not any(c[2]["entity_id"] == "switch.test_chamber_heater" for c in calls)


async def test_speed_and_toggle(hass):
    pct = async_mock_service(hass, "fan", "set_percentage")
    on = async_mock_service(hass, "light", "turn_on")
    off = async_mock_service(hass, "switch", "turn_off")
    watch = ["fan.test_fan", "light.test_lamp", "switch.test_plug"]
    await accessories.run_command(hass, {"id": "1", "entity_id": "fan.test_fan", "action": "speed", "value": 60}, watch, [])
    await accessories.run_command(hass, {"id": "2", "entity_id": "light.test_lamp", "action": "on"}, watch, [])
    await accessories.run_command(hass, {"id": "3", "entity_id": "switch.test_plug", "action": "off"}, watch, [])
    assert pct[0].data == {"entity_id": "fan.test_fan", "percentage": 60}
    assert on[0].data == {"entity_id": "light.test_lamp"}
    assert off[0].data == {"entity_id": "switch.test_plug"}


async def test_refuses_unwatched(hass):
    calls = async_mock_service(hass, "switch", "turn_off")
    locks = async_mock_service(hass, "lock", "unlock")
    res = await accessories.run_command(hass, {"id": "1", "entity_id": "switch.test_plug", "action": "off"}, [], [])
    assert res["error"]
    res = await accessories.run_command(hass, {"id": "2", "entity_id": "lock.test_door", "action": "on"}, ["lock.test_door"], [])
    assert res["error"]
    assert not calls and not locks


async def test_service_error_is_text(hass):
    res = await accessories.run_command(hass, {"id": "1", "entity_id": "switch.test_plug", "action": "off"}, ["switch.test_plug"], [])
    assert res["id"] == "1" and res["error"]


async def _setup(hass, snap):
    entry = MockConfigEntry(domain=DOMAIN, data={"url": "https://pygmy.example", "key": "k"})
    entry.add_to_hass(hass)
    with patch("custom_components.pygmy.api.PygmyClient.snapshot", return_value=snap), patch(
        POST, new=AsyncMock()
    ) as post:
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return entry, post


async def test_posts_only_on_change(hass, snapshot_data):
    hass.states.async_set("switch.test_plug", "on")
    snap = copy.deepcopy(snapshot_data)
    snap["accessories"] = {"watch": ["switch.test_plug"]}
    entry, post = await _setup(hass, snap)
    assert post.await_count == 1  # first poll is a full sync
    body = post.await_args.args[0]
    assert body["states"]["switch.test_plug"]["state"] == "on" and body["results"] == []
    coord = entry.runtime_data if hasattr(entry, "runtime_data") and entry.runtime_data else hass.data[DOMAIN][entry.entry_id]
    delta = {"seq": snap["seq"] + 1, "configs": {}, "states": {}, "accessories": snap["accessories"]}
    with patch("custom_components.pygmy.api.PygmyClient.snapshot", return_value=delta), patch(POST, new=AsyncMock()) as post2:
        await coord.async_refresh()
        await coord.async_refresh()
        assert post2.await_count == 0
        hass.states.async_set("switch.test_plug", "off")
        await coord.async_refresh()
        assert post2.await_count == 1


async def test_old_pygmy_no_key(hass, snapshot_data):
    _, post = await _setup(hass, snapshot_data)
    assert post.await_count == 0


async def test_relay_not_listed_or_commandable(hass):
    _make_controller(hass)
    hass.states.async_set("switch.test_plug", "on", {})
    out = accessories.list_entities(hass, ["switch"])
    assert [i["entity_id"] for i in out["switch"]] == ["switch.test_plug"]
    calls = async_mock_service(hass, "switch", "turn_on")
    cmd = {"id": "r", "entity_id": "switch.test_chamber_heater", "action": "on"}
    res = await accessories.run_command(hass, cmd, ["switch.test_chamber_heater"], [])
    assert res["error"] == (
        "switch.test_chamber_heater is a relay of a heater controller: "
        "add the controller as a Chamber heater"
    )
    assert calls == []


async def test_controller_command_must_target_auto(hass):
    dev = _make_controller(hass)
    calls = async_mock_service(hass, "switch", "turn_on")
    ctl = {"entity_id": "switch.test_chamber_heater", "device_id": dev.id, "name": "x"}
    cmd = {"id": "r", "entity_id": "switch.test_chamber_heater", "action": "on"}
    res = await accessories.run_command(hass, cmd, [], [ctl])
    assert res["error"] and "not the auto switch" in res["error"]
    assert calls == []


async def test_disabled_auto_switch_not_picked(hass):
    dev = _make_controller(hass)
    reg = er.async_get(hass)
    reg.async_update_entity("switch.test_chamber_auto", disabled_by=er.RegistryEntryDisabler.USER)
    assert accessories.controller_parts(hass, dev.id)["auto"] is None
    assert accessories.find_controllers(hass) == []


def _make_device(hass, ident, entities):
    entry = MockConfigEntry(domain="test", data={})
    entry.add_to_hass(hass)
    dev = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", ident)}, name=ident
    )
    reg = er.async_get(hass)
    for domain, object_id, state, attrs in entities:
        reg.async_get_or_create(domain, "test", object_id, device_id=dev.id, suggested_object_id=object_id)
        hass.states.async_set(f"{domain}.{object_id}", state, attrs)
    return dev


async def test_dryer_is_not_a_controller(hass):
    _make_device(hass, "dryer", [
        ("climate", "haibos_heater", "heat", {}),
        ("number", "haibos_temperature_offset", "0", {"unit_of_measurement": "°C"}),
        ("switch", "haibos_auto_dehumidify_enable", "off", {}),
        ("number", "haibos_timer_hours", "4", {"unit_of_measurement": "h"}),
        ("switch", "haibos_fan", "off", {}),
        ("cover", "haibos_air_vent", "closed", {}),
    ])
    assert accessories.find_controllers(hass) == []


async def test_setpoint_shaped_controller_is_listed(hass):
    dev = _make_device(hass, "tommaso", [
        ("sensor", "tom_temperature", "30", {"device_class": "temperature", "unit_of_measurement": "°C"}),
        ("number", "tom_setpoint", "40", {"unit_of_measurement": "°C"}),
        ("select", "tom_preset", "PLA", {"options": ["PLA"]}),
        ("switch", "tom_auto", "off", {}),
    ])
    assert [c["device_id"] for c in accessories.find_controllers(hass)] == [dev.id]


async def test_offset_number_never_a_setpoint_and_refused(hass):
    dev = _make_device(hass, "odd", [
        ("number", "odd_target_offset", "0", {"unit_of_measurement": "°C"}),
        ("switch", "odd_auto", "off", {}),
    ])
    assert accessories.controller_parts(hass, dev.id)["number"] is None
    assert accessories.find_controllers(hass) == []
    cmd = {"id": "x", "entity_id": "number.odd_target_offset", "action": "heat", "value": 5}
    res = await accessories.run_command(hass, cmd, ["number.odd_target_offset"], [])
    assert "calibration" in res["error"]
