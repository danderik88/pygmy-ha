import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.pygmy import accessories, dryer

FORBIDDEN = ("_fan", "_air_vent", "auto_dehumidify", "_target_humidity", "offset", "relay")
RECORDED = (
    ("climate", "set_temperature"), ("climate", "set_hvac_mode"), ("number", "set_value"),
    ("switch", "turn_on"), ("switch", "turn_off"), ("fan", "turn_on"), ("fan", "turn_off"),
    ("cover", "open_cover"), ("cover", "close_cover"),
)
ALL_CALLS: list = []


@pytest.fixture(autouse=True)
def _reset():
    ALL_CALLS.clear()
    yield
    for domain, service, data in ALL_CALLS:
        text = data["entity_id"]
        if (domain, service) == ("number", "set_value"):
            assert text.endswith(("_timer_hours", "_target_humidity")), text  # only timer and rh numbers
            continue
        assert not any(bad in text for bad in FORBIDDEN), (domain, service, text)
        assert text.endswith(("_heater", "_start_timer")), text


def _record(hass, fail=None):
    calls = []

    def reg(domain, service):
        async def handler(call):
            item = (domain, service, dict(call.data))
            calls.append(item)
            ALL_CALLS.append(item)
            if fail == (domain, service):
                raise HomeAssistantError("boom")

        hass.services.async_register(domain, service, handler)

    for domain, service in RECORDED:
        reg(domain, service)
    return calls


def _make_dryer(hass, bays=4, name="Haibos V2", prefix="haibos_pcb", tokens=True):
    entry = MockConfigEntry(domain="test", data={})
    entry.add_to_hass(hass)
    dev = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("test", prefix)}, name=name
    )
    reg = er.async_get(hass)

    def add(domain, object_id, state, **attrs):
        reg.async_get_or_create(domain, "test", object_id, device_id=dev.id, suggested_object_id=object_id)
        hass.states.async_set(f"{domain}.{object_id}", state, attrs)

    for n in range(1, bays + 1):
        p = f"{prefix}_bay_{n}" if tokens else prefix
        t = f"{name} Bay {n}"
        add("climate", f"{p}_heater", "heat" if n == 1 else "off", friendly_name=f"{t} Heater",
            current_temperature=54.5, temperature=55, min_temp=20, max_temp=70, hvac_modes=["off", "heat"])
        add("sensor", f"{p}_temperature", "54", device_class="temperature", unit_of_measurement="°C")
        add("sensor", f"{p}_humidity", str(10 + n), device_class="humidity", unit_of_measurement="%")
        add("number", f"{p}_timer_hours", "6", min=0.5, max=48)
        add("number", f"{p}_target_humidity", "30", min=10, max=60, unit_of_measurement="%")
        add("number", f"{p}_temperature_offset", "0", unit_of_measurement="°C")
        add("number", f"{p}_humidity_offset", "0", unit_of_measurement="%")
        add("switch", f"{p}_start_timer", "on" if n == 1 else "off")
        add("switch", f"{p}_fan", "off")
        add("switch", f"{p}_auto_dehumidify", "off")
        add("switch", f"{p}_heater_relay", "off")
        add("cover", f"{p}_air_vent", "closed")
        add("sensor", f"{p}_timer_remaining", "03:20:00" if n == 1 else "00:00:00")
    return dev


async def test_bays_resolved(hass):
    dev = _make_dryer(hass)
    bays = dryer.dryer_bays(hass, dev.id, "climate.haibos_pcb_bay_1_heater")
    assert [b["bay"] for b in bays] == [1, 2, 3, 4]
    for b in bays:
        p = f"haibos_pcb_bay_{b['bay']}"
        assert b == {
            "bay": b["bay"], "climate": f"climate.{p}_heater", "humidity": f"sensor.{p}_humidity",
            "timer": f"number.{p}_timer_hours", "target_humidity": f"number.{p}_target_humidity",
            "run": f"switch.{p}_start_timer", "left": f"sensor.{p}_timer_remaining",
        }


async def test_one_climate_and_bare(hass):
    dev = _make_dryer(hass, bays=1, name="Haibos", prefix="haibos", tokens=False)
    [bay] = dryer.dryer_bays(hass, dev.id, "climate.haibos_heater")
    assert bay["bay"] == 1 and bay["timer"] == "number.haibos_timer_hours"
    assert bay["run"] == "switch.haibos_start_timer" and bay["left"] == "sensor.haibos_timer_remaining"
    assert bay["target_humidity"] == "number.haibos_target_humidity"
    hass.states.async_set("climate.test_bare", "off")
    assert dryer.dryer_bays(hass, None, "climate.test_bare") == [
        {"bay": 1, "climate": "climate.test_bare", "humidity": None, "timer": None,
         "target_humidity": None, "run": None, "left": None}
    ]


async def test_ambiguous_part_dropped(hass):
    dev = _make_dryer(hass, bays=1, name="Haibos", prefix="haibos", tokens=False)
    reg = er.async_get(hass)
    reg.async_get_or_create("number", "test", "haibos_second_timer", device_id=dev.id,
                            suggested_object_id="haibos_second_timer")
    hass.states.async_set("number.haibos_second_timer", "3")
    [bay] = dryer.dryer_bays(hass, dev.id, "climate.haibos_heater")
    assert bay["timer"] is None
    assert bay["run"] == "switch.haibos_start_timer"


def test_parse_left():
    assert dryer.parse_left("03:20:00", None, None) == 12000
    assert dryer.parse_left("00:00:00", None, None) == 0
    assert dryer.parse_left("200", "min", None) == 12000
    assert dryer.parse_left("2", "h", "duration") == 7200
    assert dryer.parse_left("90", "s", None) == 90
    assert dryer.parse_left("soon", None, None) is None
    assert dryer.parse_left("unavailable", "min", None) is None
    assert dryer.parse_left("5", None, None) is None


async def test_dry_start_order(hass):
    dev = _make_dryer(hass)
    calls = _record(hass)
    d = {"entity_id": "climate.haibos_pcb_bay_1_heater", "device_id": dev.id}
    await dryer.run_dryer(hass, d, "dry", {"temp": 65, "hours": 12, "rh": 30, "bay": 2})
    assert calls == [
        ("number", "set_value", {"entity_id": "number.haibos_pcb_bay_2_target_humidity", "value": 30}),
        ("number", "set_value", {"entity_id": "number.haibos_pcb_bay_2_timer_hours", "value": 12}),
        ("climate", "set_temperature", {"entity_id": "climate.haibos_pcb_bay_2_heater", "temperature": 65}),
        ("climate", "set_hvac_mode", {"entity_id": "climate.haibos_pcb_bay_2_heater", "hvac_mode": "heat"}),
        ("switch", "turn_on", {"entity_id": "switch.haibos_pcb_bay_2_start_timer"}),
    ]


async def test_dry_without_rh_is_four_calls(hass):
    dev = _make_dryer(hass)
    calls = _record(hass)
    d = {"entity_id": "climate.haibos_pcb_bay_1_heater", "device_id": dev.id}
    await dryer.run_dryer(hass, d, "dry", {"temp": 50, "hours": 6, "bay": 2})
    assert [(c[0], c[1]) for c in calls] == [
        ("number", "set_value"), ("climate", "set_temperature"), ("climate", "set_hvac_mode"), ("switch", "turn_on"),
    ]
    assert calls[0][2]["entity_id"] == "number.haibos_pcb_bay_2_timer_hours"


async def test_dry_default_bay_is_one(hass):
    dev = _make_dryer(hass)
    calls = _record(hass)
    d = {"entity_id": "climate.haibos_pcb_bay_1_heater", "device_id": dev.id}
    await dryer.run_dryer(hass, d, "dry", {"temp": 50})
    assert [c[2]["entity_id"] for c in calls] == [
        "climate.haibos_pcb_bay_1_heater", "climate.haibos_pcb_bay_1_heater", "switch.haibos_pcb_bay_1_start_timer",
    ]


async def test_dry_refusals_say_why(hass):
    dev = _make_dryer(hass)
    calls = _record(hass)
    d = {"entity_id": "climate.haibos_pcb_bay_1_heater", "device_id": dev.id}
    for value, text in (
        ({"temp": 90, "bay": 2}, "Haibos V2 bay 2 takes 20–70 °C"),
        ({"temp": 50, "hours": 99, "bay": 3}, "Haibos V2 bay 3's timer takes 0.5–48 h"),
        ({"temp": 50, "rh": 80, "bay": 4}, "Haibos V2 bay 4's target humidity takes 10–60 %"),
        ({"temp": 50, "bay": 7}, "Haibos V2 has bays 1–4"),
    ):
        with pytest.raises(ValueError, match=text):
            await dryer.run_dryer(hass, d, "dry", value)
    assert calls == []
    solo = _make_dryer(hass, bays=1, name="Solo", prefix="solo", tokens=False)
    er.async_get(hass).async_remove("number.solo_timer_hours")
    hass.states.async_remove("number.solo_timer_hours")
    with pytest.raises(ValueError, match="Solo has no timer in Home Assistant: it dries until you press Stop"):
        await dryer.run_dryer(hass, {"entity_id": "climate.solo_heater", "device_id": solo.id}, "dry",
                              {"temp": 50, "hours": 6})
    assert calls == []


async def test_start_stops_at_failing_step(hass):
    dev = _make_dryer(hass)
    calls = _record(hass, fail=("climate", "set_temperature"))
    d = {"entity_id": "climate.haibos_pcb_bay_1_heater", "device_id": dev.id}
    with pytest.raises(RuntimeError, match="Home Assistant refused: temperature failed: boom"):
        await dryer.run_dryer(hass, d, "dry", {"temp": 50, "hours": 6, "bay": 2})
    assert [(c[0], c[1]) for c in calls] == [("number", "set_value"), ("climate", "set_temperature")]


async def test_stop_order_never_fans(hass):
    dev = _make_dryer(hass)
    calls = _record(hass)
    d = {"entity_id": "climate.haibos_pcb_bay_1_heater", "device_id": dev.id}
    await dryer.run_dryer(hass, d, "off", {"bay": 2})
    assert calls == [
        ("switch", "turn_off", {"entity_id": "switch.haibos_pcb_bay_2_start_timer"}),
        ("climate", "set_hvac_mode", {"entity_id": "climate.haibos_pcb_bay_2_heater", "hvac_mode": "off"}),
    ]


async def test_stop_failing_switch_still_turns_hvac_off(hass):
    dev = _make_dryer(hass)
    calls = _record(hass, fail=("switch", "turn_off"))
    d = {"entity_id": "climate.haibos_pcb_bay_1_heater", "device_id": dev.id}
    with pytest.raises(RuntimeError, match="Home Assistant refused: start switch failed: boom"):
        await dryer.run_dryer(hass, d, "off", {"bay": 1})
    assert [(c[0], c[1]) for c in calls] == [("switch", "turn_off"), ("climate", "set_hvac_mode")]


async def test_refuses_dryer_members(hass):
    dev = _make_dryer(hass)
    calls = _record(hass)
    dryers = [{"entity_id": "climate.haibos_pcb_bay_1_heater", "device_id": dev.id}]
    for entity, action in (
        ("switch.haibos_pcb_bay_1_fan", "on"),
        ("climate.haibos_pcb_bay_2_heater", "heat"),
        ("climate.haibos_pcb_bay_1_heater", "heat"),
    ):
        cmd = {"id": "x", "entity_id": entity, "action": action, "value": 50}
        res = await accessories.run_command(hass, cmd, [entity], [], dryers)
        assert res == {
            "id": "x",
            "error": f"{entity} is part of a filament dryer: Pygmy drives only its heater, timer and start switch",
        }
    assert calls == []
    cmd = {"id": "d", "entity_id": "climate.haibos_pcb_bay_1_heater", "action": "dry",
           "value": {"temp": 50, "hours": 6, "bay": 3}}
    assert await accessories.run_command(hass, cmd, [], [], dryers) == {"id": "d", "error": None}
    assert len(calls) == 4


async def test_run_command_reports_dryer_error(hass):
    dev = _make_dryer(hass)
    _record(hass)
    dryers = [{"entity_id": "climate.haibos_pcb_bay_1_heater", "device_id": dev.id}]
    cmd = {"id": "d", "entity_id": "climate.haibos_pcb_bay_1_heater", "action": "dry", "value": {"temp": 99}}
    assert (await accessories.run_command(hass, cmd, [], [], dryers))["error"] == "Haibos V2 bay 1 takes 20–70 °C"


async def test_list_dryers_and_device_ids(hass):
    dev = _make_dryer(hass)
    hass.states.async_set("climate.test_bare", "off", {"friendly_name": "Bare"})
    hass.states.async_set("fan.test_lab", "off", {"friendly_name": "Lab"})
    out = accessories.list_entities(hass, ["dryer", "fan"])
    haibos = next(d for d in out["dryer"] if d["device_id"] == dev.id)
    assert haibos["entity_id"] == "climate.haibos_pcb_bay_1_heater" and haibos["name"] == "Haibos V2"
    assert haibos["bays"] == 4
    assert "switch.haibos_pcb_bay_1_fan" in haibos["members"] and len(haibos["members"]) == 4 * 13
    assert {"entity_id": "climate.test_bare", "device_id": None, "name": "Bare", "bays": 1,
            "members": ["climate.test_bare"]} in out["dryer"]
    assert out["fan"] == [{"entity_id": "fan.test_lab", "name": "Lab", "device_id": None}]


async def test_dryer_state_shape(hass):
    dev = _make_dryer(hass)
    out = accessories.collect_states(
        hass, [], [], [{"entity_id": "climate.haibos_pcb_bay_1_heater", "device_id": dev.id}]
    )
    block = out["climate.haibos_pcb_bay_1_heater"]
    assert block["state"] == "heat" and block["name"] == "Haibos V2"
    bays = block["dryer"]["bays"]
    assert len(bays) == 4
    assert bays[0] == {
        "bay": 1, "state": "heat", "temp": 54.5, "target": 55, "min": 20, "max": 70, "humidity": 11,
        "hours": 6, "hours_min": 0.5, "hours_max": 48, "rh": 30, "rh_min": 10, "rh_max": 60,
        "left_s": 12000, "running": True,
    }
    assert bays[1]["left_s"] == 0 and bays[1]["running"] is False
    hass.states.async_remove("climate.haibos_pcb_bay_1_heater")
    gone = accessories.collect_states(
        hass, [], [], [{"entity_id": "climate.haibos_pcb_bay_1_heater", "device_id": dev.id}]
    )
    assert gone == {"climate.haibos_pcb_bay_1_heater": None}


async def test_duplicate_bay_number_is_dropped(hass):
    dev = _make_dryer(hass, bays=2)
    reg = er.async_get(hass)
    reg.async_get_or_create("climate", "test", "haibos_pcb_bay_1_ambient", device_id=dev.id,
                            suggested_object_id="haibos_pcb_bay_1_ambient")
    hass.states.async_set("climate.haibos_pcb_bay_1_ambient", "off")
    bays = dryer.dryer_bays(hass, dev.id, "climate.haibos_pcb_bay_1_heater")
    assert [b["bay"] for b in bays] == [2]
    calls = _record(hass)
    d = {"entity_id": "climate.haibos_pcb_bay_1_heater", "device_id": dev.id}
    with pytest.raises(ValueError, match="has bays 2–2"):
        await dryer.run_dryer(hass, d, "dry", {"temp": 50, "bay": 1})
    assert calls == []


async def test_no_tokens_is_a_reason_not_indexerror(hass):
    dev = _make_dryer(hass, bays=1, tokens=False)
    hass.states.async_set("climate.haibos_pcb_heater", "off", {"friendly_name": "Heater"})
    reg = er.async_get(hass)
    reg.async_get_or_create("climate", "test", "other_heater", device_id=dev.id, suggested_object_id="other_heater")
    hass.states.async_set("climate.other_heater", "off")
    d = {"entity_id": "climate.haibos_pcb_heater", "device_id": dev.id}
    with pytest.raises(ValueError, match="no bays Home Assistant can tell apart"):
        await dryer.run_dryer(hass, d, "dry", {"temp": 50})


async def test_untyped_values_refused(hass):
    dev = _make_dryer(hass)
    calls = _record(hass)
    d = {"entity_id": "climate.haibos_pcb_bay_1_heater", "device_id": dev.id}
    for value, text in (
        ({"temp": "hot", "bay": 2}, "Haibos V2 bay 2: temperature must be a number"),
        ({"temp": True, "bay": 2}, "Haibos V2 bay 2: temperature must be a number"),
        ({"bay": 2}, "Haibos V2 bay 2: temperature must be a number"),
        ({"temp": 50, "hours": "6", "bay": 2}, "Haibos V2 bay 2: timer hours must be a number"),
        ({"temp": 50, "rh": [1], "bay": 2}, "Haibos V2 bay 2: target humidity must be a number"),
        ({"temp": 50, "bay": "2"}, "bay must be a whole number"),
    ):
        with pytest.raises(ValueError, match=text):
            await dryer.run_dryer(hass, d, "dry", value)
    assert calls == []


async def test_non_finite_and_bay_zero_refused(hass):
    dev = _make_dryer(hass)
    calls = _record(hass)
    d = {"entity_id": "climate.haibos_pcb_bay_1_heater", "device_id": dev.id}
    for value, text in (
        ({"temp": float("nan"), "bay": 2}, "Haibos V2 bay 2: temperature must be a number"),
        ({"temp": float("inf"), "bay": 2}, "Haibos V2 bay 2: temperature must be a number"),
        ({"temp": 50, "hours": float("nan"), "bay": 2}, "Haibos V2 bay 2: timer hours must be a number"),
        ({"temp": 50, "rh": float("-inf"), "bay": 2}, "Haibos V2 bay 2: target humidity must be a number"),
        ({"temp": 50, "bay": 0}, "Haibos V2 has bays 1–4"),
        ({"temp": 50, "bay": False}, "bay must be a whole number"),
    ):
        with pytest.raises(ValueError, match=text):
            await dryer.run_dryer(hass, d, "dry", value)
    assert calls == []


async def test_fan_timer_is_never_the_timer(hass):
    dev = _make_dryer(hass)
    reg = er.async_get(hass)
    reg.async_get_or_create("number", "test", "haibos_pcb_bay_1_fan_timer", device_id=dev.id,
                            suggested_object_id="haibos_pcb_bay_1_fan_timer")
    hass.states.async_set("number.haibos_pcb_bay_1_fan_timer", "3", {"friendly_name": "Haibos V2 Bay 1 Fan Timer"})
    bays = dryer.dryer_bays(hass, dev.id, "climate.haibos_pcb_bay_1_heater")
    assert bays[0]["timer"] == "number.haibos_pcb_bay_1_timer_hours"


async def test_device_mismatch_refused(hass):
    dev = _make_dryer(hass)
    other = _make_dryer(hass, bays=1, name="Other", prefix="other", tokens=False)
    calls = _record(hass)
    d = {"entity_id": "climate.haibos_pcb_bay_1_heater", "device_id": other.id}
    for action in ("dry", "off"):
        with pytest.raises(ValueError, match="climate.haibos_pcb_bay_1_heater is not on the dryer device Pygmy knows: re-add the dryer"):
            await dryer.run_dryer(hass, d, action, {"temp": 50, "bay": 1})
    assert calls == []
    await dryer.run_dryer(hass, {**d, "device_id": dev.id}, "off", {"bay": 1})
    assert calls
