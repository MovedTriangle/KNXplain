# Read-only download preflight

[Download contracts](README.md) · [Path capacity](path-capacity.md) · [Hardware release gate](../programming/hardware-release-gate.md)

Preflight checks the live target and transport constraints before a real
programming review. The report records observations while access remains
read-only.

## Call and integration

`downloads.preflight.inspect_archive(raw, management, bus_lock=..., address=...)`
verifies an unchanged System B restore candidate with the current image
version. `downloads.candidate.archive_input` reconstructs the candidate
and checks its contract. A target that differs from the archive is
rejected before opening the management connection.

The function uses the existing `management.connection` and requires the shared
`asyncio.Lock` that the caller passes. It opens no new bus monitor or tunnel.
Connection setup, individual requests and connection cleanup are bounded. The
overall deadline also covers the wait for the lock. Cleanup holds the lock until
it completes or times out. A failed connection setup is not retried. Transport
resources during a failed `__aenter__` remain the responsibility of the XKNX
context.

API: `POST /api/devices/{device_id}/configuration/download-preflight`, body
`{"fingerprint":"aktueller Fingerprint"}`. The call builds an unchanged archive
from the current local baseline and then checks the fingerprint again.
The existing same-origin/project guard, the bus state check and the busy check
apply. Other readings and actions see the same bus lock. The report is returned
as JSON. The call does not save or replace the project, the draft or the active
device reading. There is no executable download endpoint and no new UI action
that triggers the preflight automatically.

## Strict Read Boundary and Shared Checks

`ReadOnlyManagementAdapter` lets only four services through: DD0,
PropertyDescription, PropertyValueRead and `Authorize` with the free key. Other
semantic services are rejected before sending. These include Connect,
Disconnect, Restart, LoadEvent and memory/property writes. The surrounding XKNX
context owns the connection management. The existing
`configuration.reader.ReadOnlyConnection` also protects the underlying request
path. It allows `A_Authorize` for a permitted caller with the key `FFFFFFFFh`. No other key, no `A_Key_Write` and no change of the `Verify Mode`
on the device is sent.

The adapter checks the response source address and the exact APCI response type.
The shared codec checks property responses for target, counter, start index,
length and budget. XKNX timeout and known ConnectionRefused errors are mapped to
typed errors for the shared PID56 diagnosis. Other management errors remain
separate errors.

`DownloadPreflight` uses `DownloadWorkflow.call`, `describe`, `prop` and
`discover`. For this read-only inspection, the shared discovery allows
`authorize_writes=False`. In the normal downloader, all previous write right
checks stay active. The preflight checks possible write rights only against the
descriptions and logs them separately. Its method `run` is locked. This prevents
an accidental call of the inherited load procedure.

The mask is checked before property reads. The object resolution checks unique
types from IO_LIST, PID_OBJECT_TYPE, required descriptions, read rights, ranges
and Loaded states. Application ID, mask, mapping and metadata are read again.
Device Control must also stay stable. These are local stability checks, not
evidence of an atomic snapshot or a hardware match.

## Access Level of the Session

According to the Application Layer (A_Authorize, error handling), a partner
without authorization gets the level of the key `FFFFFFFFh`, the free access
level. It depends on the device. On a device without keys set, it can be level
0. The number of levels depends on the profile. The profile table lists 16
levels for the BIM-M112 masks (`0705`) and 4 for System B (`07B0`). The earlier
assumption "level 15" therefore fits only 16 levels.

The preflight queries the level once with `A_Authorize` and the free key,
directly after the mask check. The response names the level that the partner has
anyway. It applies only to this connection, and nothing changes in the device.
The report carries it as `session_access_level` with `source: a_authorize_free_key`.
After that, the preflight checks read and write rights locally against this real
level, and the rights carry `authorization: free_key_level_from_a_authorize`.

If the device does not respond, the level stays unknown (`source: not_determined`).
In that case, the preflight does not check read access locally against the
described read level. It sends the permitted `PropertyValueRead`, and the device
decides. If the device responds with zero elements and a matching target, the
report states `read_refused`. The protocol names no cause here. A missing
property, a level that is too low and an invalid index look the same. Write
rights then assume the worst case, level 15, and carry
`authorization: assumed_worst_case_level_15`.

The real download workflow (`DownloadWorkflow.authorize_session`) also sends
`A_Authorize` with the free key once per connection, before the first write. If
the adapter sets `free_authorize`, the workflow does this. The real System 7 and System B
adapters set it. The report carries the level as `session_access_level`. If the
device does not respond, the run stops before any write. The workflow does not
fall back to level 15.

The first real run on the Schneider push button `1.1.7` on November 10, 2026
failed before the change because of the local assumption. The device described
`PID_IO_LIST` with read level 3, the code rejected it with level 15, and no read
access was sent.

## Second Program

The preflight requires the state `Loaded` for the address table, the association
table, the group object table and the application. For the second program
(object type 4, AP2 or PEI), it reads the state. It lists the state in
`state_observations` in the report and does not require `Loaded`. The push button
`1.1.7` reports `00` (Unloaded) there, and its product data knows no second
program. The real download workflow still requires `Loaded` for all program
objects. The report gives no release for a download.

## PID27 and Capacity Stay Distinguishable

This read path uses the same source contract as the workflow core: PID27 is
**PDT_GENERIC_08 / eight bytes**. The old deviating model contract is removed. A
purely local preparation step determines the documented recipe prefix for the
write intent. It performs no write action. The report shows `candidate_bytes`,
`described_bytes` and `format_matches`.
Missing write rights or access levels are reported separately as `not_writable`
or `access_denied`. Level 15 counts as the worst case only for profiles with 16
access levels, see the section Access Level of the Session. A describing access
right is no practical evidence of successful write authorization.

The PID56 diagnosis reads the **target capacity**. The error types stay
separate: description problem, rights error, timeout, disconnect, protocol
error, management error and unsupported value. A negative description does not
mean an exclusive absence. If the target probe fails, further observation reads
end. There is no automatic fallback or retry.

The conservative read budget stays 16 raw APCI/data bytes. It is neither raised
from a target value nor reported as a determined download path budget.
`path_capacity.status` stays `unresolved`, unless the target is on the gateway's
line (`direct_line`, budget = minimum of the observations). Without a local
provider, the interface capacity stays `unqueried` and the couplers stay
`not_enumerated`. The API call uses local cEMI capacity reads and separately
marked router candidates. Across couplers, the path membership and the
controlled network direction stay unresolved, `usable_download_budget=null`.
Details: `docs/developer/downloads/path-capacity.md`.

## Report and Limits

`complete=true` and `status=observed_with_blockers` mean only that this bounded
observation, including the repeated check and cleanup, completed.
`identity_matches` is set only after the final check.
Errors preserve the trace and partial results. On cancellation, CancelledError
propagates. A cleanup error sets `complete` back to false.

`success`, `spec_conformant`, `written`, `download_ready`, `restore_ready` and
`rollback_guaranteed` stay false. The documented PID27 preparation removes the
earlier format blocker. Hardware, path and real execution releases remain
independent of it.

The byte evidence is **re-serialized from already decoded XKNX responses**.
It is not a raw telegram capture. Reserved bits that the library parser already
normalized cannot be checked afterward. There is no complete TPCI/cEMI/response
mapping evidence for downloads.

## Tests and historical evidence

The tests are in `tests/downloads/test_preflight.py`. The rest of this section describes
an earlier test set, which is removed. It had 55 collected cases with their
own simulated XKNX responses. They included swapped object indexes, the PID27
source contract, error classification, write lock, metadata drift, timeout,
cancellation, cleanup, shared API lock and fingerprints.
Full run **971 passed**, one known Starlette/httpx warning.
Evidence: `docs/specs/knx-specifications/evidence/knx-specification-audit/download-preflight-full-tests.xml`.
The unchanged audit stays at 38 locally
evidenced rules, six locks and one conflict. Conformance gate exit 2.
Model example: 79 read-only requests. The standard run still makes zero requests.
No addition to the protected manifest without a separate concrete release.
