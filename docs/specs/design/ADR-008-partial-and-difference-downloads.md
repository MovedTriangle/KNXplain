# Keep partial and difference downloads separate and never fall back to a full download

## Status

Accepted and implemented. Difference downloads exist in simulation only.

## Context

ETS selects sub-areas of a load ("partial") and reduces the bytes written within them ("difference"). For the difference it compares a stored baseline with the device by CRC instead of reading the device completely. The standard describes this procedure for mask 57B0 (Configuration Procedures v02.01.01 §3.9.3). Its §3.9.3.6 (preliminary checks, equal base addresses) is not a rule for `07B0`, which follows §3.5.1.2 and §3.5.3.

## Decision

Treat partial and difference as two separate selections. `downloads/differential.py` builds an immutable baseline from a verified capture, bound to the device, the session and the product. `difference_plan` compares it with the candidate and returns the smallest supported mode with a per-resource difference mask. The baseline is `simulation_only`: `programming/service.py` and `programming/offline.py` use it for local jobs, and no real difference download exists. A stale, foreign or uncertain baseline is rejected. There is no automatic fallback to a full download. §3.9.3.6 is not applied to `07B0`; `release_gate.py` lists it as `directly_applicable_to_profile=false`.

## Rationale

A fallback to a full download would write more than the approved job lists and would hide that the baseline cannot be trusted. Rejecting the baseline keeps the approved scope and makes the cause visible. Applying a procedure of one mask to another would claim evidence that the sources do not give.

## Consequences

A rejected baseline stops the job and the user decides on a new, explicitly approved download. Real difference downloads need a new decision once their rules are proven on hardware and the release gate allows them. Reference: [load compiler](../../developer/downloads/compiler.md#partial-and-difference-transfers).
