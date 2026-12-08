import json
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
def snapshot_data():
    return json.loads((Path(__file__).parent / "fixtures" / "snapshot.json").read_text())
