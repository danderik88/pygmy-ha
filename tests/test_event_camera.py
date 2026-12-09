from unittest.mock import AsyncMock, patch

from homeassistant.components.camera import async_get_image, async_get_stream_source
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed
from datetime import timedelta

from .test_commands import _setup

EVENTS = "custom_components.pygmy.api.PygmyClient.events"
PHOTO = "custom_components.pygmy.api.PygmyClient.photo"
FFMPEG = "custom_components.pygmy.camera.ffmpeg_get_image"
SNAP = "custom_components.pygmy.api.PygmyClient.snapshot"


def _event(seq, alias, kind):
    return {"seq": seq, "alias": alias, "event_type": kind, "title": "T", "message": "M"}


async def _poll(hass, snapshot_data, reply):
    delta = {"epoch": snapshot_data["epoch"], "seq": snapshot_data["seq"], "configs": {}, "states": {}}
    with patch(SNAP, return_value=delta), patch(EVENTS, return_value=reply):
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=30))
        await hass.async_block_till_done()


async def _fire(hass, snapshot_data, entity_id, event):
    await _setup(hass, snapshot_data)
    before = hass.states.get(entity_id).state
    reply = {"epoch": snapshot_data["epoch"], "seq": 5, "events": [event]}
    await _poll(hass, snapshot_data, reply)
    state = hass.states.get(entity_id)
    return before, state


async def test_finished_event_fires(hass, snapshot_data):
    before, state = await _fire(
        hass, snapshot_data, "event.pygmy_a1_event", _event(3, "a1", "finished")
    )
    assert state.state != before
    assert state.attributes["event_type"] == "finished"
    assert state.attributes["title"] == "T" and state.attributes["message"] == "M"


async def test_spaghetti_event_fires(hass, snapshot_data):
    _, state = await _fire(
        hass, snapshot_data, "event.pygmy_p1s_event", _event(4, "p1s", "spaghetti")
    )
    assert state.attributes["event_type"] == "spaghetti"


async def test_event_for_other_printer_or_unlisted_type_skipped(hass, snapshot_data):
    await _setup(hass, snapshot_data)
    reply = {
        "epoch": snapshot_data["epoch"],
        "seq": 6,
        "events": [_event(5, "p1s", "finished"), _event(6, "a1", "bogus")],
    }
    await _poll(hass, snapshot_data, reply)
    assert hass.states.get("event.pygmy_a1_event").attributes["event_type"] is None
    assert hass.states.get("event.pygmy_p1s_event").attributes["event_type"] == "finished"


async def test_events_epoch_change_does_not_fire(hass, snapshot_data):
    await _setup(hass, snapshot_data)
    reply = {"epoch": "other", "seq": 1, "events": [_event(1, "a1", "finished")]}
    await _poll(hass, snapshot_data, reply)
    assert hass.states.get("event.pygmy_a1_event").attributes["event_type"] is None


async def test_live_camera_stream_source(hass, snapshot_data):
    await _setup(hass, snapshot_data)
    entity_id = "camera.pygmy_a1_live"
    assert hass.states.get(entity_id).attributes["friendly_name"].endswith("Live")
    assert await async_get_stream_source(hass, entity_id) == "rtsp://user:pass@pygmy.local:8554/a1"
    reg = er.async_get(hass)
    entry = reg.async_get(entity_id)
    assert entry.unique_id == "pygmy_a1_live"
    device = dr.async_get(hass).async_get(entry.device_id)
    assert (("pygmy", "pygmy_a1")) in device.identifiers


async def _live_delta(hass, snapshot_data, live, configs=None):
    delta = {"epoch": snapshot_data["epoch"], "seq": snapshot_data["seq"], "configs": configs or {}, "states": {}, "live": live}
    with patch(SNAP, return_value=delta), patch(EVENTS, return_value={"epoch": snapshot_data["epoch"], "seq": 1, "events": []}):
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=30))
        await hass.async_block_till_done()


def _a1_topics(snapshot_data):
    return [
        t for t, c in snapshot_data["configs"].items()
        if "pygmy_a1" in (c.get("device") or {}).get("identifiers", [])
    ]


async def test_live_camera_leaves_with_its_printer(hass, snapshot_data):
    await _setup(hass, snapshot_data)
    live = snapshot_data["live"]
    without = {k: v for k, v in live.items() if k != "a1"}
    await _live_delta(hass, snapshot_data, without, {t: None for t in _a1_topics(snapshot_data)})
    assert er.async_get(hass).async_get("camera.pygmy_a1_live") is None
    assert hass.states.get("camera.pygmy_a1_live") is None
    assert dr.async_get(hass).async_get_device(identifiers={("pygmy", "pygmy_a1")}) is None
    assert dr.async_get(hass).async_get_device(identifiers={("pygmy", "pygmy_p1s")}) is not None
    await _live_delta(hass, snapshot_data, live)
    entry = er.async_get(hass).async_get("camera.pygmy_a1_live")
    assert entry is not None and entry.unique_id == "pygmy_a1_live"
    assert hass.states.get("camera.pygmy_a1_live") is not None


async def test_live_camera_removed_on_later_config_clear(hass, snapshot_data):
    await _setup(hass, snapshot_data)
    live = snapshot_data["live"]
    without = {k: v for k, v in live.items() if k != "a1"}
    await _live_delta(hass, snapshot_data, without)
    assert er.async_get(hass).async_get("camera.pygmy_a1_live") is not None
    await _live_delta(hass, snapshot_data, without, {t: None for t in _a1_topics(snapshot_data)})
    assert er.async_get(hass).async_get("camera.pygmy_a1_live") is None


async def test_live_camera_kept_while_printer_configs_remain(hass, snapshot_data):
    await _setup(hass, snapshot_data)
    live = snapshot_data["live"]
    without = {k: v for k, v in live.items() if k != "a1"}
    await _live_delta(hass, snapshot_data, without)
    assert er.async_get(hass).async_get("camera.pygmy_a1_live") is not None
    await _live_delta(hass, snapshot_data, live)  # returns without a duplicate add
    assert hass.states.get("camera.pygmy_a1_live") is not None


async def test_snapshot_without_live_key_removes_nothing(hass, snapshot_data):
    await _setup(hass, snapshot_data)
    delta = {"epoch": snapshot_data["epoch"], "seq": snapshot_data["seq"], "configs": {}, "states": {}}
    with patch(SNAP, return_value=delta), patch(EVENTS, return_value={"epoch": snapshot_data["epoch"], "seq": 1, "events": []}):
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=30))
        await hass.async_block_till_done()
    assert er.async_get(hass).async_get("camera.pygmy_a1_live") is not None
    assert er.async_get(hass).async_get("camera.pygmy_p1s_live") is not None


async def test_last_photo_bytes(hass, snapshot_data):
    await _setup(hass, snapshot_data)
    with patch(PHOTO, new=AsyncMock(return_value=b"JPEG1")) as photo:
        image = await async_get_image(hass, "camera.pygmy_a1_last_photo")
        assert image.content == b"JPEG1"
        await async_get_image(hass, "camera.pygmy_a1_last_photo")
    photo.assert_awaited_once_with("a1")


async def test_events_fire_once_and_cursor_advances(hass, snapshot_data):
    await _setup(hass, snapshot_data)
    reply = {"epoch": snapshot_data["epoch"], "seq": 7, "events": [_event(7, "a1", "finished")]}
    delta = {"epoch": snapshot_data["epoch"], "seq": snapshot_data["seq"], "configs": {}, "states": {}}
    seen = []
    with patch(SNAP, return_value=delta), patch(EVENTS, return_value=reply) as ev:
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=30))
        await hass.async_block_till_done()
        first = hass.states.get("event.pygmy_a1_event").state
        ev.return_value = {"epoch": snapshot_data["epoch"], "seq": 7, "events": []}
        async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=60))
        await hass.async_block_till_done()
        seen = [c.args[0] for c in ev.await_args_list]
    assert seen == [snapshot_data["seq"], 7]
    assert hass.states.get("event.pygmy_a1_event").state == first


async def test_rtsp_url_never_leaks(hass, snapshot_data, caplog):
    import logging

    with caplog.at_level(logging.DEBUG):
        await _setup(hass, snapshot_data)
        await async_get_stream_source(hass, "camera.pygmy_a1_live")
        with patch(FFMPEG, new=AsyncMock(return_value=b"x")):
            await async_get_image(hass, "camera.pygmy_a1_live")
    assert "user:pass" not in caplog.text and "rtsp://" not in caplog.text
    attrs = hass.states.get("camera.pygmy_a1_live").attributes
    assert "user:pass" not in repr(dict(attrs))


async def test_photo_cache_refetches_on_new_seq(hass, snapshot_data):
    entry = await _setup(hass, snapshot_data)
    with patch(PHOTO, new=AsyncMock(side_effect=[b"one", b"two"])) as photo:
        assert (await async_get_image(hass, "camera.pygmy_a1_last_photo")).content == b"one"
        entry.runtime_data.states["pygmy/a1/photo"] = "photo:262"
        assert (await async_get_image(hass, "camera.pygmy_a1_last_photo")).content == b"two"
    assert photo.await_count == 2


async def test_photo_failure_warns_once(hass, snapshot_data, caplog):
    import logging

    from custom_components.pygmy.api import PygmyConnectionError

    await _setup(hass, snapshot_data)
    with patch(PHOTO, new=AsyncMock(side_effect=PygmyConnectionError("boom"))):
        for _ in range(2):
            try:
                await async_get_image(hass, "camera.pygmy_a1_last_photo")
            except Exception:
                pass
    warns = [r for r in caplog.records if r.levelno == logging.WARNING and "boom" in r.getMessage()]
    assert len(warns) == 1


async def test_malformed_topics_skipped(hass, snapshot_data):
    from custom_components.pygmy.camera import PygmyPhotoCamera
    from custom_components.pygmy.entity import alias_from_topic

    assert alias_from_topic("pygmy/a1/event") == "a1"
    assert alias_from_topic(None) is None and alias_from_topic("pygmy") is None
    assert alias_from_topic("pygmy//x") is None


async def test_live_camera_image_from_stream(hass, snapshot_data):
    await _setup(hass, snapshot_data)
    with patch(FFMPEG, new=AsyncMock(return_value=b"jpeg")) as grab, patch(PHOTO, new=AsyncMock()) as photo:
        image = await async_get_image(hass, "camera.pygmy_a1_live")
    assert image.content == b"jpeg"
    assert grab.await_args.kwargs["extra_cmd"] == "-rtsp_transport tcp"
    photo.assert_not_awaited()


async def test_live_camera_falls_back_to_photo(hass, snapshot_data):
    await _setup(hass, snapshot_data)
    with patch(FFMPEG, new=AsyncMock(return_value=None)), patch(PHOTO, new=AsyncMock(return_value=b"photo")):
        image = await async_get_image(hass, "camera.pygmy_a1_live")
    assert image.content == b"photo"
