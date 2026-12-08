# Pygmy for Home Assistant

Custom integration that connects Home Assistant to a [Pygmy](https://github.com/danderik88/pygmy) server (LAN control of 3D printers).

## Install

Add this repository to HACS as a custom repository (type: Integration), install **Pygmy**, restart Home Assistant.

## Set up

1. In Pygmy open Settings, Devices and make a pairing link.
2. In Home Assistant: Settings, Devices & services, Add integration, Pygmy.
3. Paste the link. If you only have the server address, add the code in the second field.

One entry per Pygmy server. Once connected, Pygmy stops publishing its own MQTT discovery.

## Development

Tests need Python 3.13 and `requirements_test.txt`. `tools/test.sh` runs them on a remote machine over ssh.
