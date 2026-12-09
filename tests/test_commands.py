import copy
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.exceptions import HomeAssistantError
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.pygmy.api import PygmyAuthError, PygmyCommandError, PygmyConnectionError
from custom_components.pygmy.const import DOMAIN

CMD = "custom_components.pygmy.api.PygmyClient.command"


async def _setup(hass, snapshot_data):
    entry = MockConfigEntry(domain=DOMAIN, data={"url": "https://pygmy.example", "key": "k"})
    entry.add_to_hass(hass)
    with patch("custom_components.pygmy.api.PygmyClient.snapshot", return_value=snapshot_data):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


async def _call(hass, domain, service, entity_id, **data):
    # The refresh asked for after a command polls the snapshot; keep it harmless.
    delta = {"seq": 999, "configs": {}, "states": {}}
    with patch("custom_components.pygmy.api.PygmyClient.snapshot", return_value=delta):
        await hass.services.async_call(
            domain, service, {"entity_id": entity_id, **data}, blocking=True
        )
        await hass.async_block_till_done()


async def test_pause_button_sends_payload(hass, snapshot_data):
    await _setup(hass, snapshot_data)
    with patch(CMD, new=AsyncMock()) as cmd:
        await _call(hass, "button", "press", "button.pygmy_a1_pause")
    cmd.assert_awaited_once_with("pygmy/a1/cmd/pause", "PRESS")


async def test_light_on_off(hass, snapshot_data):
    await _setup(hass, snapshot_data)
    assert hass.states.get("light.pygmy_a1_light").state == "on"
    with patch(CMD, new=AsyncMock()) as cmd:
        await _call(hass, "light", "turn_off", "light.pygmy_a1_light")
        await _call(hass, "light", "turn_on", "light.pygmy_a1_light")
    assert [c.args for c in cmd.await_args_list] == [
        ("pygmy/a1/cmd/light", "OFF"),
        ("pygmy/a1/cmd/light", "ON"),
    ]


async def test_number_and_select(hass, snapshot_data):
    await _setup(hass, snapshot_data)
    fan = hass.states.get("number.pygmy_a1_set_fan_part")
    assert fan.attributes["step"] == 10 and fan.attributes["max"] == 100
    assert fan.attributes["mode"] == "slider"
    speed = hass.states.get("select.pygmy_a1_speed")
    assert speed.state == "standard"
    assert speed.attributes["options"] == ["silent", "standard", "sport", "ludicrous"]
    with patch(CMD, new=AsyncMock()) as cmd:
        await _call(hass, "number", "set_value", "number.pygmy_a1_set_fan_part", value=70)
        await _call(hass, "select", "select_option", "select.pygmy_a1_speed", option="sport")
    assert [c.args for c in cmd.await_args_list] == [
        ("pygmy/a1/cmd/fan_part", "70"),
        ("pygmy/a1/cmd/speed", "sport"),
    ]


async def test_command_error_reason(hass, snapshot_data):
    await _setup(hass, snapshot_data)
    with patch(CMD, new=AsyncMock(side_effect=PygmyCommandError("printer is printing"))):
        with pytest.raises(HomeAssistantError, match="printer is printing"):
            await _call(hass, "button", "press", "button.pygmy_a1_pause")


async def test_spaghetti_controls(hass, snapshot_data):
    await _setup(hass, snapshot_data)
    sw = "switch.pygmy_a1_opt_pygmy_spaghetti"
    assert hass.states.get(sw).state == "off"
    with patch(CMD, new=AsyncMock()) as cmd:
        await _call(hass, "switch", "turn_on", sw)
        await _call(hass, "switch", "turn_off", sw)
        await _call(hass, "button", "press", "button.pygmy_a1_dismiss_spaghetti")
    assert [c.args for c in cmd.await_args_list] == [
        ("pygmy/a1/cmd/opt_pygmy_spaghetti", "ON"),
        ("pygmy/a1/cmd/opt_pygmy_spaghetti", "OFF"),
        ("pygmy/a1/cmd/dismiss_spaghetti", "PRESS"),
    ]


async def test_switch_state_on(hass, snapshot_data):
    data = copy.deepcopy(snapshot_data)
    data["states"]["pygmy/a1/state"] = data["states"]["pygmy/a1/state"].replace(
        '"options": {}', '"options": {"pygmy_spaghetti": true}'
    )
    await _setup(hass, data)
    assert hass.states.get("switch.pygmy_a1_opt_pygmy_spaghetti").state == "on"


async def test_stop_button_sends_payload(hass, snapshot_data):
    await _setup(hass, snapshot_data)
    with patch(CMD, new=AsyncMock()) as cmd:
        await _call(hass, "button", "press", "button.pygmy_a1_stop")
    cmd.assert_awaited_once_with("pygmy/a1/cmd/stop", "PRESS")


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (PygmyConnectionError("boom"), "Pygmy did not answer: boom"),
        (PygmyConnectionError(""), "Pygmy did not answer: PygmyConnectionError"),
        (
            PygmyAuthError("unauthorized"),
            "Pygmy refused the key: pair Home Assistant again in Pygmy, Settings, Devices",
        ),
    ],
)
async def test_other_errors_are_readable(hass, snapshot_data, error, message):
    await _setup(hass, snapshot_data)
    with patch(CMD, new=AsyncMock(side_effect=error)):
        with pytest.raises(HomeAssistantError) as exc:
            await _call(hass, "button", "press", "button.pygmy_a1_pause")
    assert str(exc.value) == message
