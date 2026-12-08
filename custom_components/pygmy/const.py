"""Constants for the Pygmy integration."""

DOMAIN = "pygmy"
CONF_URL = "url"
CONF_KEY = "key"
REQUEST_TIMEOUT = 10
UPDATE_INTERVAL = 2


def signal_new_config(entry_id: str, component: str) -> str:
    """Dispatcher signal sent with the list of newly seen config topics."""
    return f"pygmy_new_config_{entry_id}_{component}"
