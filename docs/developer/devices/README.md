# Devices

Start in `devices/reader.py` for identification and live read selection.
Use the [mask reader map](../source-structure.md#mask-driven-device-reading)
to locate the active registry, mask family and read implementation.
`devices/profile_store.py` owns the persisted device profile.

- [Device identity API](identity-api.md) describes the route that reads the serial number and stores it in the project.
- [Mask selection](../downloads/compiler.md#mask-selection) explains how the management model selects the executor family.

Code: `src/knxplain/devices/`. Tests: `tests/devices/`.
