# Pygmy for Home Assistant

## What it is

This integration brings every [Pygmy](https://github.com/danderik88/pygmy) printer into Home Assistant, with sensors, controls, a camera showing the last print photo and a live camera. No MQTT broker is needed.

Requires Home Assistant 2026.11 or newer. In the Pygmy app, set the integration mode to Integration (Settings, Home Assistant).

## Install

1. HACS, Custom repositories. Add `https://github.com/danderik88/pygmy-ha` as an Integration. Once the repository is in the HACS default store, install it from there instead.
2. Or copy `custom_components/pygmy` into the `custom_components` folder of your configuration directory.
3. Restart Home Assistant.

## Pairing

1. Settings, Devices & services shows "Discovered: Pygmy".
2. Click Add and confirm.
3. Tap Allow in the Pygmy app within 2 minutes.

If you deny the request or do not answer, the flow stops and says why. Try again from the start.

## Manual pairing (fallback)

1. Add integration and choose Pygmy.
2. Paste the pairing link from the Pygmy app (Settings, Devices). You can also paste just the address.
3. Tap Allow in the Pygmy app.

## Re-pairing

If Pygmy stops accepting the key (for example, because the device was removed in the app), Home Assistant asks you to re-authenticate. Follow the steps and tap Allow again.

## Troubleshooting

- **"Discovered" does not appear.** Home Assistant and Pygmy are on different networks or VLANs, or mDNS (multicast) is blocked. Use manual pairing.
- **"This address now answers as another Pygmy."** The address belongs to a different Pygmy installation. Add it as a new integration.
- **Commands are refused.** The message says why, for example the printer is busy or offline.

## Accessories

With accessories enabled in Pygmy (integration 0.2.6 or newer, and a Pygmy version that supports accessories), this integration relays the states of your climate, fan, light and switch entities to Pygmy and runs the commands Pygmy sends for them. It never switches the relays of a heater controller directly: add the controller itself as a Chamber heater.

## Remove

1. Delete the integration in Home Assistant.
2. Remove the "Home Assistant" device in the Pygmy app.

## Development

Tests need Python 3.13 and `requirements_test.txt`. `tools/test.sh` runs them locally, or over ssh on the machine named in `tools/.test-host` (user@host, not committed).
