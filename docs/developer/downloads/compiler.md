# KNX load compiler

[Download contracts](README.md) · [Configuration reference](../configuration/planning.md) · [Programming service](../programming/service.md)

The compiler translates a checked candidate and its product or mask procedure
into operations for `DownloadWorkflow`. The programming service owns
review, approval and job state. Real adapters add the runtime identity,
path and capability checks.

## Candidate and archive inputs

- A reading-based candidate comes from `configuration.image.build_image`.
  It binds the source capture, application, target, edits and segment write
  masks. Image version is defined by `IMAGE_VERSION` in that module.
- The evidence ZIP includes `manifest.json`, `offline-image.json`,
  `reading.json` and `product.knxprod`. `configuration.archive.verify_archive`
  checks the members, hashes and source snapshot, then reconstructs the image.
- Product/project images use `configuration/project_image.py` and a separate
  archive contract. They take explicit project data and values and do not
  carry a measured device baseline.

The [offline image CLI](../../../scripts/README.md#advanced-offline-images-and-download-options)
can build and verify both kinds of archive. An offline candidate is an input
to verification and preview.

## From image to operations

| Stage | Code to inspect |
| --- | --- |
| Choose the procedure and compile the plan | [`downloads/plan.py`](../../../src/knxplain/downloads/plan.py), `mask_features.py`, `load_rules.py` |
| Bind segment ranges, write masks and object references | `resources.py`, `targets.py`, `typed_contract.py` |
| Bind partial scope or runtime-derived inputs | `partial_context.py`, `selection.py`, `partial_baseline.py`, `runtime_image.py` |
| Split transfers and prepare property payloads | `absolute.py`, `property_transfers.py`, `sessions.py` |
| Execute and verify operations via an adapter | [`downloads/engine.py`](../../../src/knxplain/downloads/engine.py), `adapter/protocol.py`, `error_policy.py` |

`compile_load_plan` selects the product or mask procedure, validates the
operations and associates them with the image's evidenced regions. For
System B partial jobs, `PartialSource` is shared by the virtual and real
paths. Mode selection and retained state are part of the checked contract.

`DownloadWorkflow` runs the plan using a `DownloadAdapter`. Runtime reads
supply descriptions and indexes required by property writes. The workflow
checks state transitions and compares read-back bytes. An ambiguous write
outcome is resolved through the programming service's recovery flow.

A workflow instance runs once. A second `run` needs a fresh instance and a new preflight. After a connection
attempt, even after a lost connect response, cleanup sends a Disconnect once and closes the adapter. Errors there are
not retried. Cancellation propagates, also during cleanup. The report sets `state_uncertain` when a write was
attempted and the run failed. This is no basis to retry a write.

## Partial and difference transfers

Decision: [ADR-008](../../specs/design/ADR-008-partial-and-difference-downloads.md).

"Partial" selects sub-areas (`par`, `grp`, `par,grp`). "Difference" reduces the bytes written within them. ETS
compares a stored baseline with the device by CRC. It does not read the device completely before every change.

- `downloads/differential.py` builds an immutable difference baseline from a verified capture. The baseline is bound
  to the device, the session and the product. `difference_plan` compares it with the candidate and returns the
  smallest supported mode with a per-resource difference mask.
- The baseline exists only in simulation (`simulation_only`). `programming/service.py` and
  `programming/offline.py` use it for local jobs. There is no real difference download.
- A stale, foreign or uncertain baseline is rejected. There is no automatic fallback to a full download.
- Configuration Procedures v02.01.01 §3.9.3 is the procedure for mask 57B0 only. §3.9.3.6 (preliminary checks, equal
  base addresses) is not a rule for `07B0`. `release_gate.py` lists it as `directly_applicable_to_profile=false`.
  For System B, §3.5.1.2 and §3.5.3 apply.

## MCB addressing

Decision: [ADR-009](../../specs/design/ADR-009-mcb-addressing-without-derived-layout.md).

An MCB element has eight bytes: segment size (4), CRC control (1), access nibbles (1) and CRC (2). It has no address
field (Resources v01.10.01 §4.2.27, Table 12). PID7 holds the absolute address of the allocated resource. It does
not give the start of each sub-segment.

- Do not derive addresses as `PID7 + sum of preceding sizes`. The standard does not define this rule. It is kept
  only as the labelled hypothesis `MCB_CONTIGUOUS_LAYOUT` in `diagnostics/download_reference.py`.
- `configuration/mcb.py` (`parse_mcb_records`) reads size, CRC, access and control from the raw bytes. The caller
  states the element count. Reserved bits and size 0 stay visible. Reading them does not imply support.
- The System 7 path takes addresses from explicit `LdCtrlAbsSegment` declarations in the product data
  (`devices/masks/system7/layout.py`).
- The CRC covers the segment memory content from its start. The device computes it at Loading to Loaded. See the
  [CRC conventions](crc-algorithm-conventions.md).

## Memory verify mode

`typed_contract.py` reads `VerifyMode=1` from the mask master data as `supports_memory_verify_mode`. The engine
uses it only if no explicit control variable takes precedence (`memory_write_option`). The real System 7 executor
sets the capability to false. It has no PID 14 switching and no memory echo, so it verifies by explicit read-back.

## Mask selection

Decision: [ADR-010](../../specs/design/ADR-010-executor-selection-by-management-model.md).

`products.application.management_model` reads `ManagementModel` from the mask definition.
`downloads/execution_profile.py` checks it against the mask file and `programming/execution_registry.py` selects the
execution from it: `BimM112` to System 7, `SystemB` to System B, plus `Bcu1`, `Bcu2`, `PropertyBased` and `Router`
(couplers with a group filter table). Only `BimM112` and `SystemB` have a real execution. The others run in
simulation and offline jobs only. Other models are rejected. Real programming of masks without hardware evidence is
rejected by `programming/execution_policy.py` (`HARDWARE_PROVEN_MASKS`: 0705, 07B0), see the
[release gate](../programming/hardware-release-gate.md).

## Extend or verify a load rule

1. Locate the procedure operation in `plan.py` and its data sources in
   `load_rules.py`, `resources.py` or `targets.py`.
2. Exercise the emitted plan with a fixture from `tests/downloads/`.
   For changes to the execution contract, also exercise the relevant
   simulation or programming flow and compare the resulting reading.
3. Check the [specification evidence](../../specs/knx-specifications/README.md)
   for the rule and run the [offline verifier and source audit](../../../scripts/README.md).
   Use the [hardware release gate](../programming/hardware-release-gate.md)
   for requirements beyond local verification.
