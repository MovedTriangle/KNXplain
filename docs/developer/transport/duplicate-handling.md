# Numbered TPDU duplicates within a connection

November 8, 2026. The user supplies source references. The original PDF was verified directly:
KNX Transport Layer v01.02.02, Approved Standard, KNX v2.1, November 29, 2013.
[Public original](https://e2e.ti.com/cfs-file/__key/communityserver-discussions-components-files/156/03_5F00_03_5F00_04-Transport-Layer-v01.02.02-AS.pdf).
No claim that all later versions were verified
or that the concrete device was tested for conformance.

## Evidenced distinction

§5.2, page 18 defines E04 as the expected sequence number of the same connection.
It defines E05 as the immediately preceding number `(SeqNoRcv - 1) & 0xF`.
§5.3, page 19: A2 acknowledges, increments the receive counter and delivers a
transport indication. A3 acknowledges the received number again, without a further
data indication or counter increment. The source uses no comparison of the APDU
content for E05. The 4-bit wraparound is therefore covered, including 15→0.

Important clarification on E06: A4 produces a NAK, but the concrete action
depends on the state machine style. §5.4.4 (Style 1 Rationalised), page 27,
maps E06 in OPEN_IDLE/OPEN_WAIT to A6: Disconnect. Therefore "a wrong sequence
number always leads to a NAK" is not a general rule.

A1/A12 reset the counters at connection setup. Four bits do not offer a lasting
identity of an operation across reconnections or arbitrarily late old messages.
A local queue epoch value is still not a KNX wire field. The source describes
stop-and-wait and limited transport repetitions. This does not imply an automatic
repetition of an application job after a connection loss.

## Concrete model change

The local `_CemiPeerCore` binds numbered requests to the source/destination pair
established at connect. For the immediately preceding sequence number, it sends an
ACK again and returns **before APDU decoding and device/application call**.
It increments neither the receive counter nor the application counter and
generates no second application response. A lost ACK can therefore be answered in
the test by feeding in the same TPDU again, without a second write.

This is a limited receiver rule in the local model, not a complete KNX transport
state machine. The model still rejects other sequence errors hard.
The model chooses no unproven profile style for E06. Existing public offline type
boundaries are preserved. The requesting adapter keeps its stricter content
comparison for repeated responses as a local correlation verification. The text does not
present this as a normative E05 condition.

No sender retry is enabled, no timeout/retry setting is changed and no real
channel is opened. The existing workflow tests on ACK loss still end without a
new write job and with an unresolved state. `REAL_TRANSPORT` remains open: The
standard behavior answers the abstract duplicate question. It replaces neither
real channel/session binding nor evidence on the concrete retry policy and the
reconnection boundary.

## Verification

Seven new independent cases: ACK loss, sequence verification before APDU evaluation,
wraparound 15→0, old message after reconnect, old message after full wraparound,
foreign connection and unexpected sequence number. The two old-message tests
explicitly show that no general exactly-once guarantee arises here. The model
triggers no such repetition attempt automatically.

Targeted 78 tests passed, including the existing transport, virtual cEMI
integration and specification lock.
The P6 report still shows twelve open blockers and no real release.
Original archives/project files and protected files unchanged.

Additional independent comparison: The installed XKNX version 4.1.1 already
contains A2/A3 branches in `P2PConnection.process`, with modulo 16 duplicate
detection and an early return after a repeated ACK. Two local experiments with an
overridden control telegram collector verify sequence 0 and 15. No sender or
network channel is called.
The experiments pin sender/receiver method source and package version. This supports the limited
library rule, not a complete real session or device implementation.
The XKNX comment refers to TL 01.02.03. This version is therefore not verified as
an original source. Source and live evidence stay separate.

Server 98398/8473 verified before interventions, no restart/bus/device/KNXproj run.
Knowledge: new source clarification and model limits documented project-locally.

Final combined offline run: **1382 tests passed**, no errors/skips, 151.78s, known
Starlette/httpx notice. The source audit is
metadata-conformant, with 57 registered cases green. Still 38 locally verified
rules, 6 blockers and 1 conflict. The conformance gate returns exit 2 as expected.
Original archive and manifest pin unchanged. No real profile evidence results from this.
