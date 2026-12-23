# Connection-oriented download simulation

[Download contracts](README.md) · [Real management transport](../transport/README.md)

Use the cEMI simulator to test the transport boundary of the shared
`DownloadWorkflow`. The adapter connects a local byte peer to the System B
model. Real execution uses the separate [programming service](../programming/service.md).

## Structure and Executable Entry Point

`transport/cemi.py` encodes and checks the bounded cEMI L_Data/TPCI excerpt.
`simulation.adapter.management.ConnectedManagementAdapter` fulfills the existing
adapter contract of the `DownloadWorkflow`. It accepts only the exact local
classes `ScriptedCemiLink` and `SimulatedCemiLink`. The first plays back
independent fixed byte responses. The second couples a byte peer to the
independent existing `SimulatedSystemBDevice`. There is no socket or bus
connection. There is no way to plug in an arbitrary supposed real transport.

`simulate_transport_archive` checks the existing archive and uses
`DownloadWorkflow` directly. There is no second load procedure. The peer
decodes cEMI/TPCI/APCI before applying them in the device model. Model
configuration and fault distribution live in the peer or in the simulation
wrapper, not in the shared core. The standard run uses eight-byte MCBs and
checksums that the device generates in the local model. The old model exception
switch was removed.

CLI, fully local:

```sh
.venv/bin/python scripts/simulation/simulate_connected_download.py ARCHIVE.zip
.venv/bin/python scripts/simulation/simulate_connected_download.py ARCHIVE.zip --memory-verify-mode --output /tmp/connected-rehearsal.json
```

Both calls are local model runs only. The second also sets the model Verify
Mode and writes a new report. Existing reports are not overwritten.
`--fault SERVICE:OCCURRENCE:KIND` injects transport errors. Capacity flags remain
explicit model configuration.

## Byte Format and Correlation

The bounded parser supports individually addressed cEMI `L_Data.req`,
`L_Data.con`, `L_Data.ind`, additional information length zero and standard or
extended L_Data with standard EFF. It checks the NPDU length without truncation,
reserved/unexpected group/LTE fields, addresses and a negative acknowledgment.
There is no KNXnet/IP header, no SecureAPDU, no additional information block and
no physical bus. The frame format and fixed TPCI/cEMI vectors are checked
against the installed XKNX 4.1.1 parser/serializer. This is not a complete
normative transport layer conformance proof.

A session has separate send and receive sequences modulo 16.
T_Connect/T_Disconnect are transferred as control TPDUs. Normal management
requests carry T_Data_Connected. Three kinds of evidence stay separate:

1. A positive `L_Data.con` must acknowledge the source, the target and the
   exact TPDU sent.
2. The transport ACK must belong to the sent sequence. An ACK does not replace
   an application response. A NAK, a wrong or unexpectedly duplicate ACK and a
   disconnect lead to an error. The request is not repeated.
3. Expected application responses must belong to the receive sequence. The
   existing APCI codec checks them for service, target, count, start, width and
   budget. A valid transport sequence alone does not mean application success.

The client acknowledges received numbered data at the transport level and also
checks the local `L_Data.con` of this ACK. An exactly identical repetition
of the last received sequence and bytes is acknowledged again but is not
delivered to the application again. Other sequences, or changed bytes with the
same previous sequence, are rejected. The order of response and ACK can vary.
Send and receive sequences start again at zero after a reconnect.

RCo memory writes need no application response. The `L_Data.con` and the
matching transport ACK remain required. An unexpected response is rejected. RCoV
also requires the memory response. In both cases, the shared core still performs
a fresh, explicit read-back. Verify Mode, PID7/allocation checks, state waits and
the completion check are not weakened.

The semantic core identity is resolved through bytes. Read DD0, check IO_LIST
with descriptions and capacity, find the unique Application Object type 3 and
read its five-byte program ID. After that, the core still checks its runtime
objects itself. Swapped object indexes remain supported.

## Deadlines, Errors and Cleanup

A fixed exchange timeout also covers the wait for the internal lock and all
sub-requests of an identity query. A bounded frame budget prevents endless
receive processing. An error, timeout or cancellation blocks further normal
requests of the same session. Only cleanup stays allowed. There is no
application or send retry and no automatic budget fallback.

The shared core tries a disconnect and closes the local channel even after a
lost response or a cleanup error. A cancellation propagates. A lost ACK or a
lost response can follow a memory write that was already applied. This leads
to `state_uncertain=true`, without a repeated write and without success. Even a
cancellation after the last LoadCompleted does not prove a successful download.

Local queue envelopes have an epoch to discard old local session events.
**This epoch is not a field on the KNX wire.** Full evidence against late real
frames across sequence wraparound or reconnect is therefore not provided. The
offline channel processes its already waiting frames before an exchange
completes. Real asynchronous receive pipelines and connection monitoring are
therefore also not yet checked.

## Explicitly Synthetic Completion

The new adapter runs `Restart` of the previous core only as `RestartModel`.
This happens outside the wire protocol. The report marks it under
`synthetic_actions`. **No A_Restart APDU** is produced. After that, T_Disconnect,
reconnect, identity, metadata and read-back are checked. This proves no real
restart, wait or reconnect procedure. AL §3.4.2.2 also states that a Basic
Restart is not acknowledged by a remote application response. An invented restart
success response is no substitute. AL §3.5.1 requires expecting a
disconnect even while a response is pending.

PID27 uses eight bytes and model CRCs generated by the device. The real device
and path evidence remains open. `spec_conformant`, `written`, `download_ready`,
`restore_ready` and `rollback_guaranteed` stay false. The documented source
blockers are removed. Green offline tests produce no device release.

## Tests and historical evidence

The tests are in `tests/simulation/test_transport.py`. The rest of this section describes
an earlier test set, which is removed. It had 52 collected independent cases.
They covered fixed byte vectors and XKNX comparison, scripted response
phases/errors, duplicates/order and sequence wraparound. They also cover both
Verify variants and budgets, runtime permutation and strict PID27 wire width.
Further cases cover the real type boundaries of the offline adapter, timeout
after application, cancellation/cleanup, disconnect after LoadCompleted and the
CLI. The scripts are independent of the state model. The
complete load attempts use the existing synthetic model.

Targeted regression: **129 passed**. Full run: **1064 passed**,
one known Starlette/httpx warning. Evidence:
`docs/specs/knx-specifications/evidence/knx-specification-audit/download-transport-full-tests.xml`.
The unchanged audit is metadata-conformant,
38 locally evidenced rules / six locks / one conflict. Conformance gate exit 2.
Model reports: standard zero frames. RCo 2315 and
RCoV 2426 cEMI send/receive events, 295 checked bytes each.
`uncertain-write.json` shows a lost ACK after an applied write, the uncertainty
and a closed channel without a retry.
