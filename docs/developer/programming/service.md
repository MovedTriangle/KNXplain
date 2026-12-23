# Programming service reference

[Developer documentation](../README.md) · [Current status](../status.md)

The web interface and CLI share the programming service. Use the
[job guide](../../user/programming/review-and-run.md) for the interface steps.

## Which mode is available?

| Execution | Scope | Result |
| --- | --- | --- |
| Virtual full | Devices with `offline_download` and a registered management model (System 1, System 2, System 7, System B, System 300, coupler `Router`). The product data, capture, parameters, and load plan must pass preview. | Applies the candidate to a local model and reads it back. The project and active device capture retain their state. |
| Virtual partial | `par`, `grp`, or `par,grp` when the product and capture support the selected scope. | Runs the partial plan locally and checks read-back and retained state. |
| Virtual automatic | `auto` with a local difference contract and no additional download selectors. | Chooses and binds the scope during preview. |
| Real full | Hardware evidence and preview checks for the specific device. The overall Jobs review in the interface uses full scope. | Runs the manufacturer load procedure with completion restart and read-back. |
| Real partial | System B with hardware evidence for the mask and exact mode on the device, or an applicable first hardware trial. | Runs the bound partial procedure and verifies the result. |

The supported device and mode evidence is listed on the
[status page](../status.md#programming-service-simulation-and-real-limit).
The [release gate](hardware-release-gate.md) defines the evidence needed for a
specific real job. Additional download options are refused for real jobs.
Programming jobs leave the individual address unchanged.

## Preview and batch interfaces

Each job requires a preview and confirmation. A review is valid for five
minutes and is single-use. It binds the execution type, scope, parameters,
serial number, archive, project, product file, draft, and starting capture.
For real jobs it also binds the gateway and connection epoch. A change to the
basis requires a new preview.

A virtual full job can repeat the flow without a parameter change. Group
partial mode uses the table state from the reading and saved link draft.

| Endpoint | Purpose |
| --- | --- |
| `POST /api/programming/batch/preview` | Preview each device. Ineligible devices appear under `rejected` with reasons. |
| `POST /api/programming/batch/execute` | Execute the approved selection in order and stop on the first failure. |
| `GET /api/programming/batch/{id}` | Read the saved batch report. Devices after a failure remain `not_started`. |

Batch history lives at `programming-jobs/batches/<id>.json`. Each device
job has its own journal. After an abort, resolve the interrupted device
before proceeding. An interrupted batch does not resume automatically.

## First hardware trial (null job)

A full first hardware trial requires a mask in `TRIAL_MASKS`
(`programming/execution_policy.py`). A partial first trial can use a
hardware-proven mask when the selected mode is still unproven for that
device. A null job writes back exactly the state that was read. The
preview requires `first_hardware_trial` (API) or `--first-hardware-trial`
(CLI), empty parameters, no download options, and no automatic scope.
If the image differs from the reading in segments, properties, tables, or object table,
the service refuses with "A first hardware trial must not change anything." This also applies to every property write of the load plan. Its value
must equal the value that was read. If the plan writes a property that the
reading does not contain, no first hardware trial is possible. The only exception
is the load control recipe PID 27 of a load object that was read. The device
computes size and CRC itself. The service refuses memory writes with data from the
product file (`InlineData` in `LdCtrlWriteMem`/`LdCtrlWriteRelMem`) because no comparison covers them. The
adapter of the respective execution runs the real job
(`execution_registry.real_adapter_for`).

The real preview checks the hardware release gate for this. Only the four
hardware evidence blocks (`REAL_TRANSPORT`, `COMPLETION`, `RETENTION_AND_BASE`,
`PARTIAL_SELECTION`) drop. Device identity, two fresh readings, and
the active path must be proven. The path comes from the read-only preflight
(`POST /api/devices/{id}/configuration/download-preflight`) over the same
gateway. The service keeps this result in memory only. After a
server restart, a new preflight is needed. `USER_WRITE_APPROVAL` stays
open. The confirmation of the preview remains the concrete release. Preview and
job report contain `first_hardware_trial` and `release_gate`. The report
also stores the gateway (`endpoint`) and `connection_epoch`.

```sh
PYTHONPATH=src .venv/bin/python -m knxplain.programming.cli preview "$SCHNEIDER_DEVICE_ID" \
  --parameters '{}' --mode real --first-hardware-trial
```

## Use the CLI

The CLI needs the running native application and talks only to its
API. `DEVICE_ID` or `SCHNEIDER_DEVICE_ID` is the permanent ID of the
chosen project device from `project.json` or `GET /api/devices`. Individual
addresses are not accepted here. A preview is virtual by default:

```sh
PYTHONPATH=src .venv/bin/python -m knxplain.programming.cli status
PYTHONPATH=src .venv/bin/python -m knxplain.programming.cli preview "$DEVICE_ID" \
  --parameters '{"M-0083_A-006E-43-AEDC_P-63_R-1172":"192"}'
PYTHONPATH=src .venv/bin/python -m knxplain.programming.cli preview "$SCHNEIDER_DEVICE_ID" \
  --parameters '{}' --download-mode grp
```

| Command | Meaning |
| --- | --- |
| `status` / `status JOB_ID` | Show jobs or one job |
| `preview DEVICE_ID --parameters JSON` | Create a concrete preview. `--first-hardware-trial` only for a real null job |
| `execute DEVICE_ID` | Requires review token, release digest, and `--confirm-programming-and-restart` |
| `recover JOB_ID` | Resolve the device state by reading or complete a verified local file takeover |
| `batch-preview --device DEVICE_ID JSON ...` | Check a batch list. `--device` appears once per device, plus `--mode` and `--download-mode` for all |
| `batch-execute` | Requires `--batch-token`, `--batch-digest`, and `--confirm-programming-and-restart`. The devices run one after the other |
| `batch-status` / `batch-status BATCH_ID` | Show the latest or a specific batch list |

## What does the job status mean?

| Status | Meaning / next step |
| --- | --- |
| `simulation_completed` | Virtual check successful, not adopted as a real device state |
| `completed` | Real target state read back and saved locally |
| `failed_before_write` | Failed before a real write attempt. Check the cause of the error |
| `delivery_unknown` / `interrupted` | Result unresolved. First resolve by reading |
| `original_confirmed` | Original state confirmed. A new attempt needs a new preview |
| `device_verified` / `local_pending` | Device state confirmed. Still complete the local file takeover |
| `completion_pending` | Target content confirmed, sending of the completion restart not proven. Any further device action needs a new concrete release |

A state clarification sends no programming or restart commands. A
server restart does not resume interrupted device jobs automatically.
Unresolved real jobs block further programming and competing
project or parameter changes.

## What is saved and checked?

In the project folder, each job is located under `programming-jobs/JOB_ID/`. It contains the
preview basis, candidate archive, status, adapter journal, raw captures, and, where
needed, diagnostics and the prepared local file transaction.

A write intent is saved before sending. It does not prove a successful
execution. Before writing, the device identity and captured memory areas
are compared freshly with the released basis. After the full flow,
memory, group tables, and parameters are read again independently.

Only a fully confirmed real state can replace the active capture.
Earlier captures stay in the history. Only an exactly fulfilled draft is
removed. External file conflicts are not overwritten. A local file takeover that is already
verified can also be completed without the bus.
A restart delivery record does not prove exactly-once device execution across
connection drops.

## Execution adapters and tests

The real backend adapter uses `RealSystem7Execution`, `RealSystem7Adapter`, and
the shared `DownloadWorkflow`. Virtual jobs choose their execution through
`programming/execution_registry.py` by management model:
`OfflineSystem1Execution`, `OfflineSystem2Execution`, `OfflineSystem7Execution`,
`OfflineSystemBExecution`, `OfflineSystem300Execution`, or `OfflineCouplerExecution`. They use
local adapters only. The real execution registry contains System 7 and System B adapters.
Both real adapters query the access level with `A_Authorize` and the free key `FFFFFFFF` before the first write.
The report carries it as `session_access_level`, see
[Access Level of the Session](../downloads/preflight.md#access-level-of-the-session).
`programming/scope.py` (`validate_job_scope`) checks real jobs with table changes against the rebuild from
reading and `table_configuration`. The device profile is built from the product description
and the verified capture. The real execution checks its scope from
the image (`RealSystem7Execution.validate_scope`) and no longer against a fixed
device. The earlier restriction to the MDT LED case (`qualification.py`) was
removed. A real System B partial job is allowed only with hardware evidence for
mask and mode or as a first hardware trial. The release binds
exactly this mode. The adapter then allows only the steps of the partial plan.
The read-only state clarification needs no mode evidence. The real System B executor derives its
release list itself from the load plan and from observations on the connection
(IO list, PID 7 base, last value of the device control). Only these steps are allowed:

- the planned load events
- the planned property writes
- writing into the planned memory areas
- a read-modify-write of the device control that changes only bit `0x04`
- a simple restart

The adapter refuses reset, address writes, and everything outside the plan.
It does this before anything is sent.

The System B read bridge initializes the model peer from the captured raw bytes.
Fresh readers then access its actual memory and tables.
The desired parameters are written only through the shared load flow
and are not adopted as a supposed read-back. The separate
property LSM counterpart (`tests/programming/virtual_tunnel.py`, a test double)
tests the narrow real adapter contract, including
a wrong task ID and `Error03` on `LoadCompleted`.

Start with `tests/programming/test_offline.py` for the
virtual job flow, `tests/programming/test_execution_policy.py` and
`tests/programming/test_release_gate.py` for the mode-specific gates and
`tests/programming/test_service.py` for batch ordering and failure behavior. Use
[local verification](../development.md#verify-a-change) to choose further
checks and [supported operations](../status.md) for active limits.
