"""Last-photo and live cameras."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.components.camera import Camera, CameraEntityFeature
from homeassistant.components.ffmpeg import async_get_image as ffmpeg_get_image
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from . import PygmyConfigEntry
from .api import PygmyError, reason
from .const import DOMAIN, signal_new_config
from .coordinator import PygmyCoordinator
from .entity import PygmyEntity, alias_from_topic, setup_platform

_LOGGER = logging.getLogger(__name__)


async def async_setup_entry(
    hass: HomeAssistant, entry: PygmyConfigEntry, async_add_entities: AddEntitiesCallback
) -> None:
    setup_platform(hass, entry, async_add_entities, "camera", _make_photo)
    coordinator = entry.runtime_data

    @callback
    def add_live(aliases: list[str]) -> None:
        new = [a for a in aliases if a in coordinator.live and a not in coordinator.live_cameras]
        coordinator.live_cameras.update(new)
        async_add_entities(PygmyLiveCamera(coordinator, a) for a in new)

    add_live(list(coordinator.live))
    entry.async_on_unload(
        async_dispatcher_connect(hass, signal_new_config(entry.entry_id, "live"), add_live)
    )


def _make_photo(coordinator, topic, config) -> PygmyPhotoCamera | None:
    alias = alias_from_topic(config.get("topic"))
    if alias is None:
        _LOGGER.debug("Skipping %s: no alias in topic", topic)
        return None
    return PygmyPhotoCamera(coordinator, topic, config, alias)


async def _photo(coordinator: PygmyCoordinator, alias: str) -> bytes | None:
    """Fetch a photo; warn once (until a fetch works again) when Pygmy fails."""
    try:
        image = await coordinator.client.photo(alias)
    except PygmyError as err:
        if not coordinator.photo_failing:
            coordinator.photo_failing = True
            _LOGGER.warning("Could not fetch the photo of %s: %s", alias, reason(err))
        return None
    coordinator.photo_failing = False
    return image


class PygmyPhotoCamera(PygmyEntity, Camera):
    """Last print photo, refetched only when its photo:<seq> state changes."""

    def __init__(self, coordinator, topic, config, alias: str) -> None:
        PygmyEntity.__init__(self, coordinator, topic, config)
        Camera.__init__(self)
        self._alias = alias
        self._cached: tuple[str | None, bytes] | None = None

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        marker = self.payload("topic")
        if self._cached and marker is not None and self._cached[0] == marker:
            return self._cached[1]
        image = await _photo(self.coordinator, self._alias)
        if image is not None:
            self._cached = (marker, image)
        return image


class PygmyLiveCamera(CoordinatorEntity[PygmyCoordinator], Camera):
    """Live RTSP stream of one printer."""

    _attr_has_entity_name = True
    _attr_name = "Live"
    _attr_supported_features = CameraEntityFeature.STREAM

    def __init__(self, coordinator: PygmyCoordinator, alias: str) -> None:
        CoordinatorEntity.__init__(self, coordinator)
        Camera.__init__(self)
        self._alias = alias
        self._attr_unique_id = f"pygmy_{alias}_live"
        self.entity_id = f"camera.pygmy_{alias}_live"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, f"pygmy_{alias}")})

    async def stream_source(self) -> str | None:
        live: dict[str, Any] = self.coordinator.live.get(self._alias) or {}
        return live.get("stream_source")

    async def async_camera_image(
        self, width: int | None = None, height: int | None = None
    ) -> bytes | None:
        source = await self.stream_source()
        if source:
            try:
                frame = await ffmpeg_get_image(
                    self.hass, source, extra_cmd="-rtsp_transport tcp", width=width, height=height
                )
            except Exception:  # noqa: BLE001 - any ffmpeg failure falls back to the photo
                _LOGGER.debug("Frame grab failed for %s", self._alias)
                frame = None
            if frame:
                return frame
        return await _photo(self.coordinator, self._alias)
