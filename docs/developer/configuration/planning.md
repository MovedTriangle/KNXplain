# Configuration reference

[Developer documentation](../README.md) · [Programming service](../programming/service.md)

`ConfigurationDraft` in
[`configuration/service.py`](../../../src/knxplain/configuration/service.py)
combines project state, product data and a saved device reading. It builds
parameter previews, validates drafts and packages candidates for the
[download compiler](../downloads/compiler.md). The configuration routes
are in [`web/routes/devices.py`](../../../src/knxplain/web/routes/devices.py).

## Data basis

| Input | Ownership and use |
| --- | --- |
| Project device | Refer to it by its permanent ID. The project supplies its current individual address, objects and links. See [project format 6](../projects/project-format.md). |
| Product application | Supplies parameter metadata, defaults and load descriptions. Application compatibility is checked before a candidate can be built. |
| Device profile | The profile store binds an application and the raw reading to the device and records their provenance. Decoding uses the matching product and current decoder. |
| Desired values | Drafts store explicit changes as parameter reference IDs mapped to string values. Links and object edits are composed into the table configuration. |

An unknown device value remains unknown. The decoder records the source of
each value, including derived values, manufacturer defaults, inactive
parameters and settings with no device effect. Decode and activation logic
are in `decoding.py` and `activation_resolution.py`.

## Read and publish device state

1. `reader.compile_read_plan` derives the areas to read from the application.
   The active mask definition supplies the supported procedures and state
   checks. See [mask-driven reading](../source-structure.md#mask-driven-device-reading).
2. The reader verifies identity and state and resolves property references
   to runtime indexes through `ObjectResolver`. A capture records the
   reference, actual index and the evidence used to resolve it. The download
   checks consume the same evidence. The `knxplain-device-reading` version 2
   record contains the device ID, profile name and raw snapshot. When a
   load plan writes properties, the reader records their descriptions
   and states under `write_properties` (`captured`, `empty` or `unreadable`).
3. The acquisition route uses the shared bus lock. The reader limits access
   to the checked read operations. Completed captures can replace the active
   profile reading after the project and source still match. Earlier captures
   remain in history.
4. `reading_reconcile.py` updates the project objects, links and flags from
   observed state. The draft stores rebase against the new reading, report
   fulfilled or dropped changes, and keep applicable pending values.

A stored reading has a timestamp and can be retrieved as JSON. Commands
that prepare a real job must satisfy the separate
[hardware release gate](../programming/hardware-release-gate.md).

## Drafts and offline images

- Use the fingerprint returned by `ConfigurationDraft.describe` for preview,
  replacement and acquisition. It binds the relevant project and product
  state, reading, decoder and image versions. Re-read it after a conflict.
- `configuration/image.py` combines read bytes with parameter and table
  changes. Current candidates use `IMAGE_VERSION = 11`. The current reader
  rejects older candidate versions. Historical captures and archives retain
  their original byte content.
- `configuration/tables.py` selects mask-specific formatters and applies
  links, flags and activation to the reading. [Communication tables](communication-tables.md#implementation-in-knxplain)
  documents the format rules and limitations.
- `configuration/archive.py` verifies the archive manifest, checks hashes
  and reconstructs the candidate against the embedded product and reading.
  `project_image.py` has a separate contract for generation from explicit
  project values. See [compiler inputs](../downloads/compiler.md#candidate-and-archive-inputs).

## API

For the routes below, replace `{device_id}` with the permanent device ID.
The route parameter is still named `address` in some Python handlers.

| Method and path | Contract |
| --- | --- |
| `GET /api/devices/{device_id}/configuration` | Read configuration, draft and fingerprint. |
| `POST /api/devices/{device_id}/configuration/preview` | Validate desired parameters and optional download selectors against the fingerprint. |
| `PUT /api/devices/{device_id}/configuration` | Replace the validated draft. |
| `POST /api/devices/{device_id}/configuration/read` | Acquire and persist a new device reading. Uses the active bus connection. |
| `GET /api/devices/{device_id}/configuration/reading` | Return the stored capture as JSON. |
| `POST /api/devices/{device_id}/configuration/offline-image`, `/offline-archive` | Produce a candidate as JSON or ZIP. |
| `POST /api/devices/{device_id}/configuration/download-preflight` | Inspect the live target and path using a candidate and the shared read-only preflight. |
| `GET /api/configuration-draft` | List configuration drafts and their checks. |
| `DELETE /api/configuration-draft`, `/api/configuration-draft/{device_id}` | Discard all drafts or the draft of one device. |
| `GET /api/draft/download-plan` | Read the shared parameter and link check report. |

Request models are in `web/models.py`. Browser payloads are covered by the
[web API contract](../web/contracts.md).

## Verify a configuration change

Run the tests for the changed layer in `tests/configuration/` and check
the HTTP surface in `tests/web/test_api_contracts.py` if necessary. For
capture and draft reconciliation, start with
`tests/configuration/test_configuration_reader.py` and
`tests/configuration/test_reading_flag_reconcile.py`. For archive changes,
use `tests/configuration/test_configuration_archive.py`.
