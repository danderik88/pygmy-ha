# CLAUDE.md

Integrazione Home Assistant privata per **Pygmy** (server LAN per stampanti 3D, repo `pygmy-dev`). Custom component in `custom_components/pygmy/`, HACS-compatibile.

- Test: `tools/test.sh [args pytest]` — sincronizza il repo sul Mac mini ed esegue pytest nel suo `.venv` (Python 3.13). L'iMac non ha Python >= 3.13; mai installare nel Python di sistema.
- Mappa delle entita': vive in `ha_mqtt.py` di Pygmy. Non duplicarla qui.
- Regole: nessun segreto (niente seriali, IP, access code veri; fixture solo con dati finti); codice e UI in inglese, output all'utente in italiano; solo API documentate di HA e di Pygmy; TDD.
