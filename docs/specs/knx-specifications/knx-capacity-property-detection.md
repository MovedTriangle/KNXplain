# Capacity: Property Evidence and Communication Path

As of November 8, 2026. Checked against the local original KNX sources.
The supplementary source and test matrix is in
`docs/specs/knx-specifications/data/knx-capacity-detection-requirements.json`.

## A Negative Description Does Not Prove a Unique Cause

Application Layer v02.01.01 §3.4.3.1, PDF page 56, text lines 3152–3155:
If a problem occurs, for example a missing interface object or a missing
property, `write_enable`, `type`, `max_nr_of_elem`, and `access` must be zero.
The service must not answer negatively because of authorization.

The source thus defines a general negative response. Zero elements
alone do not imply that the property is exclusively absent. The new error
`PropertyDescriptionProblem` remains an `APDUError`, but distinguishes this
valid negative response from a corrupted or wrongly assigned response.
The legacy array bit 6 is still ignored. Contradictory metadata with
zero elements is rejected as a protocol error.

If device property 56 is actually absent, Resources v01.10.01 §4.3.7 allows
standard frames with at most 15 APDU octets. This conditional fallback stays
valid. The new probe explicitly does not derive its precondition from the
negative description alone. A `None` in the old explicit budget adapter must
still mean proven absence, never a communication error.

## Implemented Diagnostics

`downloads.runtime.probe_pid56` uses the existing call path that checks
the APDU. The separately callable model diagnostic
`_Rehearsal.probe_target_capacity` stores the result in the report. It changes
no download budgets and is not a complete path determination.

| Result | Meaning | Automatic standard fallback |
| --- | --- | --- |
| `present` | Correct description, readable, two-byte value 15..254 | No. The target value is not a path capacity |
| `description_problem` | Valid negative description, cause undetermined | No |
| `access_denied` | Described read access not permitted with the current authorization | No |
| `timeout` | No timely response | No |
| `disconnected` | Explicit connection loss | No |
| `protocol_error` | Invalid or wrong response or rejection that is not resolved further | No |
| `unsupported_value` | No normal supported value, in particular escape 255 | No |

Before reading the value, the probe checks the data type `PDT_UNSIGNED_INT`,
the scalar description, and the read access. The probe expects a single PID56 instance. The strict
shape check is a local implementation rule. All errors lead to a result without
retry. A task abort remains a task abort.
There is no status `Absent`, because this response does not provide exclusive evidence of it.
A negative property value response is likewise not interpreted as
absence or automatically as a specific authorization error.

## Object-Related Assignment

| Object | Property | Normative scope |
| --- | --- | --- |
| Device Object | PID56 | Management of the device. For a cEMI server, additionally the forwarding properties described in §4.3.7.2.3 |
| Router Object, type 6 | PID58 | Forwarding to the network connection controlled by this object instance (§4.5.9) |
| cEMI Server Object, type 8 | PID69 | Tunneling to the interface's own management (§4.7.17), not a blanket limit for the path to the remote target |

The Router Object is not restricted to KNXnet/IP routers alone.
If its absence is proven, PID58 can fall back to device PID56 (§4.5.9).
A PID number without an object reference is not sufficient capacity evidence.

## Normatively Described Path Check and Remaining Gap

Configuration Procedures v02.01.01 §2.6.2 describes three steps: local
cEMI interface, target device, and all intermediate routers. In the third step,
the device descriptor is checked: masks 0910h/0911h do not support
extended frames there. The Router Object is determined. Its routing capacity
is authoritative, with the described fallback to device PID56. Only then
can the minimum of comparable relevant values be formed.

Communication can fail with an extended length that was previously determined
to be supported. §2.6.3 then describes the fallback from >55 to 55 and then to
standard frames. The note on PDF page 34 covers bridges and repeaters through
this exception rule. This rule is documented. It is no implemented
permission for a blind repeat. The device possibly executed the memory write already.

The reliable assignment of the interface actually used remains open. The same
holds for all relevant intermediate routers in our installation, and for their
readout and transport layer. Configured topology, actual access, and
unknown segments must be documented separately. The existing pure minimum function
does not prove that these inputs are complete.

37 new independent cases are in `tests/simulation/test_capacity_property_detection.py`.
They check the codec, negative response, rights, value range, and response
assignment. They also check both timeout and disconnect phases, missing retry,
and task abort. Existing
protected tests and their expectations stay unchanged. The addition to the lock manifest
was explicitly released and applied. These 37 cases and their
source matrix are now protected as well. Changes still require
an explicit prior release.
