# Pygmy for Home Assistant

Custom integration that connects Home Assistant to a [Pygmy](https://github.com/danderik88/pygmy) server (LAN control of 3D printers).

## Install

Add this repository to HACS as a custom repository (type: Integration), install **Pygmy**, restart Home Assistant.

## Set up

1. Pygmy shows up under Discovered (Settings, Devices & services). Click Add, then tap Allow in the Pygmy app.
2. Fallback, if it does not show up: Add integration, Pygmy, and paste a pairing link (Settings, Devices in Pygmy). With only the server address, leave the code empty and tap Allow in the app.
3. If Pygmy later refuses the key, Home Assistant asks to re-pair: tap Repair, then Allow in the app.

One entry per Pygmy server. Once connected, Pygmy stops publishing its own MQTT discovery.

## Development

Tests need Python 3.13 and `requirements_test.txt`. `tools/test.sh` runs them on a remote machine over ssh.
