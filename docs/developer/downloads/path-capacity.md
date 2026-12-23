# Local capacity and router candidates

[Read-only preflight](preflight.md) · [Hardware release gate](../programming/hardware-release-gate.md)

`downloads/path.py` reads local capacity and derives possible coupler
addresses. Preflight can establish a direct-line budget when the local and
target observations are consistent with one gateway session.

## Source Finding

Configuration Procedures §2.6.2.1 requires **cEMI M_PropRead, Device Object
type 0, instance 1, PID56** for the local interface. A normal PropertyValueRead
to the tunnel client address does not replace this.
Resources §4.3.7.2.3 describes the capacity of the cEMI server in both
directions to the bus and for its own management.

Resources §4.7.16 also defines **type 8/PID68 for bus access**.
§4.7.17 defines **type 8/PID69 for its own management**. PID69 is therefore
not part of the minimum for a remote download target.
Device PID57/58 describe the high/low address component (§§4.3.8/4.3.9).
Router PID58, in contrast, belongs to type 6 and describes the forwarding to the
network connection controlled by this specific object instance (§4.5.9).

New separate source mapping: `docs/specs/knx-specifications/data/knx-path-capacity-evidence.json`, eight
anchors with lines/pages and the previous original source hashes. No change
to the existing protected matrices or their normative expectations.
The pure derivation of candidate addresses, the strict response check and the
epoch lock are local implementation rules, not newly claimed KNX norms.

## Local interface reads

`BusMonitor.local_management()` returns a not yet opened
`UDPDeviceManagementConnection` or `TCPDeviceManagementConnection` context
for the same configured gateway host/port. It changes neither the tunnel address
nor the running bus monitor. The separate local management channel is opened
only on an explicit preflight call, inside the existing bus lock. The API body
receives no gateway, path or budget parameters.

`downloads.path.LocalCapacityReader` allows exactly five local M_PropRead
targets with instance 1, start 1, one element:

| Object | PID | Purpose | Expected bytes |
| --- | --- | --- | --- |
| Device type 0 | 57 | Subnet Address | 1 |
| Device type 0 | 58 | Device Address | 1 |
| Device type 0 | 56 | local management/forwarding capacity | 2 |
| cEMI Server type 8 | 68 | bus access | 2 |
| cEMI Server type 8 | 69 | own management, separate | 2 |

The gateway individual address is read from the local address properties. The
client address (for example 0.0.240) is not used as the gateway individual
address. The reader checks these items itself: response code, data type of the
frame, object, instance, PID, start, element count and data width. A bypassed
transport matcher does not change this. Request and response are logged as newly
serialized cEMI bytes, not as a raw datagram.

A valid negative cEMI property result remains `property_problem` including the
error code. It does not establish an exclusive absence or a default capacity.
Wrong response fields or lengths are `protocol_error`. Timeout, disconnect and
other communication errors remain separate. Errors of the additional PID68/69
are logged separately. Invalid or unsupported values, in particular 255, do not
lead to a substitute capacity. The supported conservative capacity format is
still two bytes with normal values 15..254.

The local findings are bound to the configured endpoint and the
`connection_epoch` of the active bus connection. A change or an unknown epoch
discards the session mapping, sets `identity_matches=false` and also suppresses
the mere observation minimum. A local response is not a cryptographic proof of
device identity or hardware match and not an atomic snapshot.

## Candidates and Router Reads

At most four candidate addresses are computed from the local gateway individual
address and the target individual address: the affected line couplers and
area couplers where they apply. No arbitrary device ranges are scanned. If the
addressed line is the same, the candidate list is empty. Both remain an
**address hypothesis**, not proof of the active path or of missing
bridges/repeaters.

After the target check, each candidate is examined in its own reading
management connection under the same bus lock. The shared adapter, codec and
property reads check the responses. For DD0=0910/0911, the default limit named
in CFG §2.6.2.3 is documented without further property queries. Otherwise the
preflight checks IO_LIST, a **unique** Router Object type 6, its
PID_OBJECT_TYPE and the scalar PDT_UNSIGNED_INT PID58. Missing or multiple
router objects are not resolved arbitrarily. A negative description does not
trigger a Device PID56 fallback because its cause remains unresolved. The first
unresolved candidate ends further candidate reads.

Even a reachable unique router object does not prove that the target traffic
runs through it or which controlled network side is needed:
`route_membership=unverified`, `direction_verified=false`.
The exception handling for bridges/repeaters from CFG §2.6.3 is no
authorization to repeat a write command that was possibly executed.

## Report and Budget

`path_capacity` contains local findings, endpoint/epoch, target probe,
candidate list and individual observations. The previous target traces and
`request_count` remain. `local_request_count`, `router_request_count`
and `total_read_requests` count the additional diagnostic requests.

`observed_minimum` is solely the minimum of the available comparable
observations, without PID69. It is a usable budget only on the gateway's own
line (decision E5, `summarize_path(path, *, local_address, target)`).
All of these conditions must hold at the same time. Then the function sets
`status=direct_line`, `route_verified=true` and
`usable_download_budget=observed_minimum`:

- `coupler_candidates(local_address, target)` is empty, so the target is on the
  same line as the local gateway address (router individual address,
  `local_interface.router_address`, from Device Object PID 57/58). The same
  holds for the tunnel individual address of the session
  (`local_interface.tunnel_address`, sender of the tunnel frames according to
  the CRD, `BusMonitor.tunnel_address`).
  The router individual address alone is not enough because the frames carry the
  tunnel individual address (decision K12).
- The KNXnet/IP description (`local_interface.knxnetip_description`, read under
  the same bus lock) names the same router individual address. On a mismatch,
  `summarize_path` sets the field `address_conflict` to `true`. If the tunnel
  individual address or the description is missing (read error, timeout, no
  reader passed), the path remains unresolved. The read does not abort the
  preflight.
- The local capacity (PID56 and PID68) and the target capacity (PID56) are
  present. A property problem at PID68 is enough for `unresolved`. PID69 stays
  disregarded.
- `session_consistent` is `true`: the connection epoch stayed unchanged between
  the local and the target measurement. If the field is missing or `false`, the
  path remains unresolved and there is no minimum.
- The preflight is complete and the identity matches. Otherwise
  `inspect_archive` passes no local address.

Otherwise the result stays `status=unresolved`, `route_verified=false`,
`usable_download_budget=null`. Across couplers (candidate list not empty), the
direction is never proven. A minimum does not change that. The preflight does
not detect line amplifiers and segment couplers inside the line because they
have no address that `coupler_candidates` can derive. This is an accepted
residual risk of decision E5. `target_address` records the target address for
which the path was observed. The gate compares it with the archive address.
`finished` records the end of the observation (UTC with time zone). The gate
accepts the path only within 24 hours. The execution budget and the normal
download barriers remain unchanged.

`complete` still means completed bounded observations including cleanup. Local
channel or cleanup errors or an unresolved requested router set it to false. A
successful diagnostic report remains `observed_with_blockers`: `written`,
`download_ready`, `restore_ready`, `spec_conformant`, `success` and the rollback
guarantee remain false.

There is no retry at the application level and no automatic fallback. The
existing XKNX UDP transport can perform its KNXnet/IP acknowledgment retries
for these read-only requests. Open/close, individual requests and the overall
run stay bounded as in the preflight. A cancellation propagates and the shared
lock stays held during cleanup.

## Tests and historical evidence

The tests are in `tests/downloads/test_path.py`. The rest of this section describes
an earlier test set, which is removed. It added independent cEMI and router
responses. It checks these areas: roles, address derivation,
normal/negative/malformed responses, value ranges, legacy masks, ambiguous
routers, errors without fallback, session change, cancellation, cleanup and the
API/gateway/lock binding. A source anchor/hash checker is included. **58 collected cases**. Full run
**1014 passed**, one known Starlette/httpx warning. Evidence:
`docs/specs/knx-specifications/evidence/knx-specification-audit/download-path-full-tests.xml`.
The audit remains metadata-conformant with 38
locally evidenced rules, six locks and one conflict. Conformance gate exit 2.
Model examples with 84 (same line) and 100 (cross line) read-only requests both keep the
unresolved path and refuse a usable download budget.
The standard run makes zero requests. The
new tests are not included in the protected manifest. A concrete release is
needed for that.
