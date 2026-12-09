import json
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
def snapshot_data():
    return json.loads((Path(__file__).parent / "fixtures" / "snapshot.json").read_text())


@pytest.fixture(autouse=True)
def quiet_events(request):
    """Every refresh also polls /ha/events; keep it empty unless a test patches it."""
    from unittest.mock import patch

    if request.module.__name__.endswith("test_api"):
        yield
        return
    with patch(
        "custom_components.pygmy.api.PygmyClient.events",
        return_value={"epoch": None, "seq": 0, "events": []},
    ):
        yield


@pytest.fixture(autouse=True)
def no_real_ffmpeg():
    """Never spawn ffmpeg in tests; a grab that yields nothing falls back to the photo."""
    from unittest.mock import AsyncMock, patch

    with (
        patch("custom_components.pygmy.camera.ffmpeg_get_image", new=AsyncMock(return_value=None)),
        patch(
            "homeassistant.components.ffmpeg.FFmpegManager.async_get_version",
            new=AsyncMock(return_value=("7.0", 7)),
        ),
    ):
        yield
