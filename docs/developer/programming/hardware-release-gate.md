# Hardware release evidence

[Programming service](service.md) · [Supported operations](../status.md)

`programming/release_gate.py` checks the evidence for a specific device
and archive. `inspect_release_evidence()` returns the report.
`require_release()` reruns the checks before transport binds and raises
`ReleaseBlocked` when requirements remain open. `GateEvidence` supplies
the observations. The report format is `knxplain-real-profile-evidence`.

## Nine blocks and their origin

| Block | Classification | Required evidence |
| --- | --- | --- |
| `HARDWARE_IDENTITY` | Derivable from data | Fresh, stable, read-only serial number observation. Unique address, matching mask, and program ID |
| `PRODUCT_ID_EQUIVALENCE` | Derivable from data | Manufacturer, program number, version, and mask match the product file. The device does not confirm a hash suffix and therefore not a complete memory layout |
| `FRESH_BASELINE` | Derivable from data | At least two independent, complete captures, at most 24 hours old, with the same identity, memory, load, plan property, and table allocation |
| `PARTIAL_SELECTION` | Hardware evidence | The chosen partial scope is proven on the specific device |
| `RETENTION_AND_BASE` | Hardware evidence | Memory retention and base addresses of the specific device are proven |
| `ACTIVE_PATH` | Derivable from the runtime observation | A read-only preflight proves `route_verified` for exactly the archive address: target on the line of the gateway without coupler candidates, local and target capacity from one session. The block stays closed across couplers |
| `COMPLETION` | Runtime check in the adapter and hardware evidence | Device completion, including load state and a fresh read-back after the restart |
| `REAL_TRANSPORT` | Runtime check in the adapter and hardware evidence | Concrete binding to gateway, session, route, and target device. A loopback test is not enough |
| `USER_WRITE_APPROVAL` | User approval | Explicit job for concrete write data and restart |

The first three blocks can drop based on the data passed in. `ACTIVE_PATH`
joins them: `GateEvidence.path` carries the `path_capacity` of a
read-only preflight. The block drops only when the gate checks all features of
the proof again:

- `route_verified` and `session_consistent` are `True`.
- `status` is `direct_line`, `candidates` is empty, and `address_conflict` is `False`.
- `usable_download_budget` is an integer equal to `observed_minimum`.

The gate also requires the fields `router_address`, `tunnel_address`, and
`knxnetip_description.individual_address` in `local_interface` (decision K12). The description
names the router IA. Both the tunnel IA and the router IA must leave no coupler candidate
relative to the archive address. If one of the fields is missing or the tunnel IA lies on another line, the block stays closed.
`target_address` must match the archive address. The field `finished` (end
of the observation, with time zone) must be at most `BASELINE_MAX_AGE` (24 hours)
in the past and must not be in the future. A bare `route_verified`, a
different target, a stale path, or a path without `finished` does not open it.
If `path` is missing, the block stays closed.

The path is bound to the active gateway. `GateEvidence.gateway` carries the
endpoint of the tunnel that the job uses. The block drops only when
`path['local_interface']['endpoint']` matches this endpoint exactly. A path
through another gateway or without a gateway stays closed. The real preview
takes the path from the last read-only preflight of the device
(`download-preflight`). The service keeps it in memory only. The gateway is the
endpoint of the active tunnel. The offline report has no active gateway,
so `ACTIVE_PATH` stays closed there.

Both the router address and the session tunnel address must be on the
target's line for the current direct-line proof. See
[path capacity](../downloads/path-capacity.md).

## Evidence from real job reports

`GateEvidence.trials` contains the `report.json` of real jobs of the device, with
the saved readings before (`before.json`) and after
(`verified-reading.json`). `GateEvidence.from_project(..., jobs_folder=...)`
loads them from `programming-jobs/`. `trial_proves()` checks each report individually.
A report counts only for the same device (decision E4): same
device ID, serial number, mask, and program. It must be completed,
successful, really verified, and free of any unresolved state. Stored
success flags are not enough. The gate checks the saved read-back again
against the candidate of the job (`candidate.zip`). The candidate must have the
checksum `archive_sha256` of the report. If a check fails,
the report proves nothing.

| Block | Evidence from the report |
| --- | --- |
| `REAL_TRANSPORT` | Gateway of the report equals the active gateway, session (`connection_epoch`) present, serial number confirmed at the expected location before and after reading |
| `COMPLETION` | Completion restart sent, load state `Loaded` before and after the read-back. The job sets `verified` only when the fresh read-back matches the image |
| `RETENTION_AND_BASE` | Segments with the same ID, address, base address, and size before and after the job. The read-back covers the areas that were not written |
| `PARTIAL_SELECTION:<mode>` | A partial job proves only its mode (`partial_selection_proven`). The general block `PARTIAL_SELECTION` stays closed |

The report of the gate lists the origin under `trial_evidence` (job,
gateway, proven blocks). The offline report (`inspect_release_evidence.py
--project`) shows the jobs but cannot open `REAL_TRANSPORT` because it has no active
gateway. No report opens `USER_WRITE_APPROVAL`. An archive cannot
open any block with its own claims.

## First hardware trial

The first real job for each mask and mode is a null job (decision
E3): The image equals the reading. `inspect_release_evidence(...,
first_hardware_trial=True)` then drops only the four hardware evidence blocks
`REAL_TRANSPORT`, `COMPLETION`, `RETENTION_AND_BASE`, and `PARTIAL_SELECTION`
(`waived_for_first_hardware_trial`). `HARDWARE_IDENTITY`,
`FRESH_BASELINE`, `ACTIVE_PATH`, `PRODUCT_ID_EQUIVALENCE`, and
`USER_WRITE_APPROVAL` stay mandatory. The real preview refuses as long as
any block other than `USER_WRITE_APPROVAL` is open. Only the
concrete confirmation grants the release. Flow and call: [Programming](service.md#first-hardware-trial-null-job).

`programming/execution_policy.py` admits full jobs for `0705` and
`07B0`. `TRIAL_MASKS` currently admits no new full hardware trials.
A partial null trial can be requested on a proven mask when the backend
and candidate support the exact mode. The normal preview checks and
explicit operator approval still apply.

## Captured properties of the load plan

The reading stores the properties that a load plan writes, with description and
state (`write_properties`). A real partial mode offer for products that write such properties
outside the selection, and the first hardware trial, need the state `captured`.
The states `empty` and `unreadable` keep both closed. The format is described in the
[configuration planning](../configuration/planning.md).

`FRESH_BASELINE` compares these properties between the two readings. An older
reading without them does not match a new one (`captures_differ`). For `1.1.11`, all five
plan properties have been captured since November 18, 2026 and equal the plan.

## Generate the report

From the repository root with `.venv/bin/python`:

```sh
PYTHONPATH=src .venv/bin/python scripts/offline/inspect_release_evidence.py --help
PYTHONPATH=src .venv/bin/python scripts/offline/inspect_release_evidence.py --project "$PROJECT_FILE" --device-id "$DEVICE_ID" --output "$REPORT_FILE"
```

The project route builds the sealed archive in memory from the current
reading and the matching product file. Serial number and independent captures
come from the project and its history. The logic is in
`programming/gate_report.py`. Alternatively, you can inspect an existing archive.
`--baseline-reading` accepts further captures. The inspector
starts no server and opens no bus connection.

The earlier source questions about PID 27, device CRC, and MCB recipes are documented in
ETS rule integration, [PID27 recipe analysis](../../specs/knx-specifications/pid27-recipe-trace.md),
and [CRC conventions](../downloads/crc-algorithm-conventions.md). The current
scope is in [Offline programming](../status.md).
