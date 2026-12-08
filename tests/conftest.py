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
