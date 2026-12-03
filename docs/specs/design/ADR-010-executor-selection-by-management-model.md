# Select the executor family by management model

## Status

Accepted and implemented.

## Context

Programming runs on different mask families with different procedures. The device type does not say reliably which procedure applies. The mask master data declares a `ManagementModel`.

## Decision

`products.application.management_model` reads `ManagementModel` from the mask definition. `programming/execution_registry.py` selects the execution family from it. `BimM112` (System 7) and `SystemB` have simulation, offline and real execution. `Bcu1`, `Bcu2`, `PropertyBased` (System 300) and `Router` have simulation and offline execution only and are refused for real jobs. Any other model is rejected. Masks without hardware evidence are rejected by `programming/execution_policy.py` (`HARDWARE_PROVEN_MASKS`), see the [release gate](../../developer/programming/hardware-release-gate.md). The mask files under `devices/masks/` stay the only source for this information (see [ADR-001](ADR-001-mask-master-data-update-cli.md)).

## Rationale

The model comes from the same reviewed master data that drives bus access. A name or address heuristic could select a wrong procedure and write with it. Rejecting unknown models fails before any bus action.

## Consequences

A new management model needs a registry entry, hardware evidence and an entry in `HARDWARE_PROVEN_MASKS` before it can program. Reference: [load compiler](../../developer/downloads/compiler.md#mask-selection).
