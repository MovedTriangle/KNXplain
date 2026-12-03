# Basic Restart: Protocol Preparation and Open Device Completion

November 8, 2026. P6.5 can be prepared partly independent of PID27.
Original source: `docs/specs/knx-specifications/sources/03_03_07 Application Layer v02.01.01 AS.pdf`,
§3.4.2.2, PDF pages 51–53, figures 39–41.

Evidence exists for Basic Restart type 0 without additional data and for the missing
confirmation by the remote application process. In connection-oriented
use, the confirmation comes from the transport layer. It proves neither
a completed restart nor the success of the preceding download.
The device is allowed to abort the connection and does not have to send a disconnect
telegram. A response with error code and process time belongs to Master Reset.
It must not be invented as an expected success response for Basic Restart.

`transport/restart.py` provides a pure codec for the two APCI/data bytes
`03 80` with cleared TPCI bits. These are neither a complete
cEMI frame nor a sent request. The validator accepts only this
exact request. Master Reset, response variants, reserved bits, TPCI bits,
and additional data are rejected. The encoder matches the separately
installed XKNX encoder. The standard is the authoritative source.

The P6 report contains these facts as `basic_restart_contract`. Meanwhile,
`transport/adapter/management.py` implements a connected Basic Restart sender
over the encapsulated UDP channel. It additionally requires the explicit operation
`basic_restart` in the current release. Local UDP tests cover exactly `03 80`,
transport confirmation, disconnect, and the subsequent reconnect.
The production execution gate stays closed. No device restart took place.
The general APDU request codec still offers no freely available
restart job. Virtual adapters use their synthetic RestartModel.

Still open per profile: whether a restart is necessary, its mode, and its timing.
Also open: bounded reconnect, renewed identity and load state inspection, and fresh
configuration readback. After unclear delivery, no automatic
application retry can result from this. This retry limit is a
local execution requirement, not a KNX protocol rule newly asserted here.
The blocker `COMPLETION` and all other P6 blockers remain in place.

Historical offline run before the sender implementation: 175 focused tests passed: new codec and lock cases, existing APDU,
transport, and profile regression, and the specification lock. No new full test run,
no device access, no restart, and no change to protected tests.
Knowledge: contract, sources, and remaining limits recorded project-locally.
No global substitute storage and no real execution release.
