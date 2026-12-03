# Resolve property reads to the device's runtime object indices

## Status

Accepted and implemented.

## Context

The configuration reader used the product plan's object number for `write_properties`. The programming adapter used the runtime index from the device's interface-object list. When those differed, the release gate silently compared planned bytes with the value of the wrong object. Only the device object has a standard fixed index, 0. Its `PID_IO_LIST` (71) lists types in runtime order.

## Decision

Use one resolver for parameter properties, `load_properties`, `resource_properties`, `reference_properties` and `write_properties`. Resolve targets according to their origin.

| Target | Resolution |
| --- | --- |
| Mask `SystemProperty` resource | Use its fixed object index. |
| Mask `Property` or `RelativeMemoryByObjectType` resource | Look up type and `Occurrence` in the IO list. |
| Load-plan `ObjIdx` or resolved `ObjType`/`Occurrence` | Find the profile type through `targets.profile_objects` and map it to the runtime index with `targets.runtime_mapping`. |

Reuse `ResourceAccess.object_index` and `runtime_mapping`. Share the IO list across the reading and verify it again at the end. Store `io_list`, `object_reference` and `object_index`. Evidence validators check the pair against the saved IO list. Consumers in programming, partial downloads, release gates and simulation key on `object_reference`.

Before the first real write, compare the live IO list to the reading and abort if it differs. When the list or mapping is unavailable, fail identity and parameter reads and record per-property errors for write and reference properties. Keep the PID 1 type check for identity reads. Masks without interface objects have no property reads.

### Implementation amendment

System B and System 300 use IO-list mapping. System 7 and System 2 validate PID 1 at the profile position and use that index, storing `object_types` evidence. The resolver and adapter use the same family policy. Property-read fixtures were recaptured in simulation and represent simulated values.

## Rationale

Rejecting all devices with differing indices leaves compatible devices blocked. Fixing only `write_properties` leaves inconsistent resolution elsewhere. The shared resolver aligns reads, validation and writes while keeping mask-specific behavior in active mask data.

## Consequences

Readings without the new evidence require a fresh read before release or partial download. The user accepted invalidating those readings without migration. The rollout identified `1.1.7` before A4 and `1.1.11` before A5 step 3 as requiring new reads. The existing download core, runtime mapping and mask data are reused.

## Verification

Use a synthetic device with a shifted object and simulate the IO list. Verify fixed-index access, identical runtime indices for read and write, rejection if the list changes during reading or before writing, and clear messages for obsolete readings. Run reading, release and programming tests and the applicable offline and specification checks.
