# Specification Gap Register: ten KNX/ETS audit points

[Documentation](../../README.md) · [Current programming status](../../developer/status.md)

## Updated comparison of November 10, 2026

The sections below preserve the original source work of
November 8. For today's working state, the following classification and
`current_assessment` in the [machine-readable register](data/knx-specification-gaps.json) apply.
The team did not change the frozen requirements matrices and tests.

| Question | Implemented locally today | Evidence still missing |
| --- | --- | --- |
| GAP-01: PID27 recipe | Evidenced eight-byte prefix, strict wire length | Concrete hardware/product comparison |
| GAP-02: Manufacturer selection | Product compatibility groups and fresh task context | Complete product/firmware compatibility |
| GAP-03: Tables | Native resource binding and captured complete ranges | Other layouts and real allocation |
| GAP-04: Gira policy bytes | Derivation with its own provenance and model readback | Real effect and preservation |
| GAP-05: Capacity/path | PID56 diagnostics and service budgets | Complete active route |
| GAP-06: Verify Mode | Local state/response verification, M112 limit | Further real device profiles |
| GAP-07: Completion | Job journal, dispatch receipt and read-only clarification | Further real completion/error cases |
| GAP-08: MCB/CRC | Device CRC, range and stamp verification in the model | Real binding and preservation |
| GAP-09: Image | Version 7 and limited native ETS preparation | Arbitrary ETS/plugin procedures |
| GAP-10: Source precedence | Separate statement of the respective authority | No universal precedence rule evidenced |

A clarified source rule is different from an evidenced implementation and from
a test on a real device. Therefore GAP-01 to GAP-09 are
partially clarified. GAP-10 remains open. In particular, the register no longer carries PID27 as an
unclarified recipe conversion.

## Original source work

As of: November 8, 2026. This is a separate research/working register.
The frozen 45 requirements and 57 specification test cases and their
test inventory remain unchanged. The user explicitly approved the first addition of 27 cases for seven
rules and the team added it to the lock manifest.
New findings still do not close unresolved requirements automatically.

Current capacity comparison: 37 additional independent verifications distinguish
negative description, access, timeout, disconnect and protocol error. A
description with zero elements is, per Application Layer §3.4.3.1, a general
problem response and not an exclusive proof of absence. PID69 concerns the
own interface management. Router PID58 belongs to Object Type 6. The
path verification is described in Configuration Procedures §2.6. The actual
path identification remains unimplemented. Details and limits are in
[knx-capacity-property-detection.md](knx-capacity-property-detection.md).
The user explicitly approved including these 37 cases in the change lock, and the team applied it.
They are now protected as well.

MUST means normative rules or explicitly documented SDK contracts.
The source type is stated separately. SHOULD is evidenced ETS reference behavior or
a recommendation, not a self-invented normative rank. Without an ETS reference,
SHOULD stays empty. OPEN means not yet evidenced in the evaluated sources.
IMPLEMENTATION RULE is an explicitly derived local requirement.

| ID | Audit point | Status |
| --- | --- | --- |
| GAP-01 | Schneider PID27: ten recipe bytes versus eight standard bytes | OFFEN |
| GAP-02 | Manufacturer/OriginalManufacturer and missing legacy flag | OFFEN |
| GAP-03 | Dynamic table split for mask 0705 | OFFEN |
| GAP-04 | Gira ETS_Download_I/II at 0x4BAD | OFFEN |
| GAP-05 | PID_MAX_APDU_LENGTH, service budget and path | TEILWEISE_GEKLAERT |
| GAP-06 | Verify Mode: state, activation and procedure selection | TEILWEISE_GEKLAERT |
| GAP-07 | Offline during LoadCompleting and completion evidence | TEILWEISE_GEKLAERT |
| GAP-08 | Mutable memory areas and MCB CRC | TEILWEISE_GEKLAERT |
| GAP-09 | ETS image creation and CreateStandardImage | TEILWEISE_GEKLAERT |
| GAP-10 | Source precedence and conflict resolution | OFFEN |

The ten register entries are not ten proven standard gaps. Several
questions are partially answered. The respective implementation and independent
verification can still be missing. In particular:

- The client sends LoadCompleted (02). The device reports LoadCompleting (05) where applicable.
- RCo with verify=true and RCoV are different procedures. An additional
  client read-back does not automatically mean that the device Verify Mode is on.
- PID14/bit 2 belongs to the DeviceControl Verify Mode. PID8/bit 2, in contrast, is the
  release to write the individual address. The two must not be confused.
- Standard Memory has 12 ASDU data bytes, standard UserMemory 11. Our current
  raw codec representation therefore occupies 16 bytes each (header 4/5). The configured
  codec budget is not a PID56 capacity read from a device.
- For PID56, 15..254 are normal values and 255 is an escape code. The local interface,
  the target and intermediate couplers belong to the capacity verification.
- For offline during LoadCompleting, the standard specifies the preceding state report.
  This implies neither a universal restart time nor a safe success.
- The meaning of the CRC control bit is documented. The concrete ETS differential
  download/preservation strategy and the contradictory CRC example remain open.

## GAP-01: Schneider PID27: ten recipe bytes versus eight standard bytes

Mask/scope: 07B0. Status: OFFEN.

**MUST**

- PID_MCB_TABLE uses PDT_GENERIC_08 array elements. MCB writes only take effect in Loading.

**SHOULD**

No additional evidence recorded.

**OPEN**

- What documented ETS/import/plugin handling explains Count1 with ten InlineData bytes?

**IMPLEMENTATION RULE**

- Do not truncate, pad or redefine the Property datatype to make a recipe fit. Refuse this plan before connection unless explicitly running a marked synthetic experiment.

**Source references**

- RES, 4.2.27, PDF p. 39, text line 1685: `docs/specs/knx-specifications/sources/03_05_01 Resources v01.10.01 AS.txt`.
- SDK, LoadControls.WriteProp constructor, XML line 23347, text line 23347: `docs/specs/knx-specifications/sources/ets6-sdk-6.4.0/Knx.Ets.Sdk.xml`.

**Tests and expected result**

- `tests/specification/test_requirements.py::test_mcb_001`
- `tests/specification/test_requirements.py::test_sdk_write_prop_001`

Normal simulation refuses before any model request; the ten original bytes stay unchanged.

Links are existing supporting or blocking tests, not a claim that every new statement is already frozen/tested.

**Next evidence**

Obtain/reproduce an ETS import/model/telegram comparison for the exact Schneider product; retain the observed sum207 without inferring a byte conversion.

## GAP-02: Manufacturer/OriginalManufacturer and missing legacy flag

Mask/scope: 0705. Status: OFFEN.

**MUST**

- The SDK flag documents whether a manufacturer identifier must be patched; its existence alone does not specify the missing-attribute selection rule.

**SHOULD**

No additional evidence recorded.

**OPEN**

- Which manufacturer field applies when the two values differ and the flag is absent?

**IMPLEMENTATION RULE**

- Do not infer a default or choose between0008 and000A without explicit evidence for this product.

**Source references**

- SDK, ApplicationOptions.LegacyPatchManufacturerIdInTaskSegment, XML line 3568, text line 3568: `docs/specs/knx-specifications/sources/ets6-sdk-6.4.0/Knx.Ets.Sdk.xml`.

**Tests and expected result**

- `tests/downloads/test_download_tasks.py::test_task_identity_needs_a_verified_management_style_even_with_legacy_patch`
- `tests/downloads/test_download_tasks.py::test_mask_file_style_two_keeps_the_own_identity_despite_legacy_patch`

Divergent identity with no proven option remains a blocker; an explicitly supported patch is handled separately.

Links are existing supporting or blocking tests, not a claim that every new statement is already frozen/tested.

**Next evidence**

Compare the exact product against an original ETS TaskSegment; release notes alone do not close the rule.

## GAP-03: Dynamic table split for mask 0705

Mask/scope: 0705. Status: OFFEN.

**MUST**

No additional evidence recorded.

**SHOULD**

No additional evidence recorded.

**OPEN**

- Where is the applicable legacy procedure equivalent to the missing sections3.2/3.3?
- How is the target address/association-table split derived for the concrete Gira product?

**IMPLEMENTATION RULE**

- Do not transfer5705 redistribution rules to0705. Captured memory geometry is evidence of the current layout, not an ETS allocation algorithm.

**Source references**

- CFG, 3.9.2 mask5705, PDF p. 66, text line 3126: `docs/specs/knx-specifications/sources/03_05_03 Configuration Procedures v02.01.01 AS.txt`.

**Tests and expected result**

- `tests/downloads/test_download_resources.py::test_product_literal_allocations_and_identity_are_never_rewritten`

Literal allocations and captured geometry are retained; unresolved geometry cannot be silently rewritten.

Links are existing supporting or blocking tests, not a claim that every new statement is already frozen/tested.

**Next evidence**

Locate the earlier configuration edition or a manufacturer/ETS reference for0705; TI/KAIstack table sizing is only technical context.

## GAP-04: Gira ETS_Download_I/II at 0x4BAD

Mask/scope: 0705. Status: OFFEN.

**MUST**

No additional evidence recorded.

**SHOULD**

No additional evidence recorded.

**OPEN**

- Which image-generation rule chooses the values for these fields, including their inactive/invisible/legacy context?

**IMPLEMENTATION RULE**

- Preserve manufacturer background0101 and captured0001 as separate evidence. Neither is automatically the download target.

**Source references**

- SDK, ApplicationProgram.PreEts4Style, XML line 4086, text line 4086: `docs/specs/knx-specifications/sources/ets6-sdk-6.4.0/Knx.Ets.Sdk.xml`.

**Tests and expected result**

- `tests/configuration/test_legacy_parameter_image.py::test_unknown_visibility_is_local_and_preserves_the_affected_capture`
- `tests/configuration/test_legacy_parameter_image.py::test_pre_ets4_inactive_background_changes_only_the_parameter_bits_in_separate_candidate`

No normalisation or inferred target value; existing archived bytes remain unchanged.

Links are existing supporting or blocking tests, not a claim that every new statement is already frozen/tested.

**Next evidence**

Compare an original ETS image for this application and parameter state; do not equate invisibility with inactivity.

## GAP-05: PID_MAX_APDU_LENGTH, service budget and path

Mask/scope: 07B0 / general management. Status: TEILWEISE_GEKLAERT.

**MUST**

- PID56 reports a management APDU capacity from15 to254;255 is an escape code. Missing DeviceObject PID56 implies standard frames, at most15 in the property convention.
- Extended-frame management must consider the local device, target and in-between couplers; a target value alone is insufficient.
- DMP_MemWrite_RCo/RCoV standard ASDU capacity is12 bytes; DMP_UserMemWrite_RCo/RCoV is11 bytes.

**SHOULD**

No additional evidence recorded.

**OPEN**

- The adapter for explicitly specified path values is implemented and verified. The actual determination of interface, target and coupler capacity is still missing.
- Keep the wording14/15 in Configuration Procedures visible until its layer/counting convention is fully reconciled; do not treat15 as free payload.
- The simulator now plans per service: standard Memory twelve, standard UserMemory eleven data bytes. Extended model budgets stay limited to 63/15 counter values. This does not evidence actual path determination.

**IMPLEMENTATION RULE**

- Keep the configured raw codec byte budget separate from PID units. For the current representation, standard memory header4+data12 and user-memory header5+data11 each occupy16 serialised bytes.
- The correspondence PID15 to16 raw codec bytes is a representation mapping derived from the service layouts/budgets; do not add link/network headers to it.
- Before real extended use, discover local/target/path capacity and respect the specified fallback; a failed write must not be blindly replayed.
- Calculate data budgets per service; a common conservative minimum is a local policy, not proof of the specified maximal-block transfer sequence.

**Source references**

- RES, 4.3.7, PDF p. 46, text line 2063: `docs/specs/knx-specifications/sources/03_05_01 Resources v01.10.01 AS.txt`.
- CFG, 2.6.2, PDF p. 32, text line 1430: `docs/specs/knx-specifications/sources/03_05_03 Configuration Procedures v02.01.01 AS.txt`.
- MP, 3.16.2, PDF p. 100, text line 5545: `docs/specs/knx-specifications/sources/03_05_02 Management Procedures v02.01.02 AS.txt`.
- MP, 3.19.2, PDF p. 109, text line 5997: `docs/specs/knx-specifications/sources/03_05_02 Management Procedures v02.01.02 AS.txt`.

**Tests and expected result**

- `tests/specification/test_requirements.py::test_apdu_cap_001`
- `tests/specification/test_requirements.py::test_memory_header_001`
- `tests/simulation/test_download_capacity.py::test_full_rehearsal_obeys_both_directional_limits`
- `tests/simulation/test_download_capacity.py::test_full_rehearsal_preserves_all_data_and_writes_nothing`

Default raw16/16 fits standard Memory/UserMemory payload budgets; no claim of negotiated capacity.

Links are existing supporting or blocking tests, not a claim that every new statement is already frozen/tested.

**Next evidence**

Add actual capacity/path determination and verify it independently. `tests/cross_cutting/test_management_specification_extensions.py` verifies the adapter and the service-specific offline planner.

## GAP-06: Verify Mode: state, activation and procedure selection

Mask/scope: 07B0 / SystemB. Status: TEILWEISE_GEKLAERT.

**MUST**

- PID_DEVICE_CONTROL14 bit2 is Verify Mode; detailed RCoV procedures read the byte and write it with bit2 set.
- DMP_MemWrite_RCo and DMP_UserMemWrite_RCo SHALL NOT use device Verify Mode; verify=true in these procedures drives an explicit client MemoryRead/UserMemoryRead.
- DMP_MemWrite_RCoV and DMP_UserMemWrite_RCoV use device Verify Mode; the receiver returns readback data.
- Verify Mode defaults off, requires a transport connection to enable, and is cleared by the server on connection closure.

**SHOULD**

No additional evidence recorded.

**OPEN**

- Modeled PID14 activation and session reset are implemented. Evidence on a real device through a real transport remains open.
- Reconcile the feature-summary reference to PID_SERVICE_CONTROL with the detailed PID14 procedures; do not use the summary as a write recipe.

**IMPLEMENTATION RULE**

- Select RCo versus RCoV explicitly; do not interpret every Verify=true as a request to enable device Verify Mode.
- For RCoV, preserve other DeviceControl bits with read/modify/write. A fresh mode readback is an additional conservative client rule, not an inferred requirement of all RCo procedures.
- Do not apply DeviceControl bit2 to PID_SERVICE_CONTROL8: PID8 bit2 is IndividualAddress_Write enable, not the required Verify bit.

**Source references**

- RES, 4.2.14.7, PDF p. 36, text line 1557: `docs/specs/knx-specifications/sources/03_05_01 Resources v01.10.01 AS.txt`.
- MP, 3.16.2, PDF p. 100, text line 5537: `docs/specs/knx-specifications/sources/03_05_02 Management Procedures v02.01.02 AS.txt`.
- MP, 3.16.3, PDF p. 102, text line 5651: `docs/specs/knx-specifications/sources/03_05_02 Management Procedures v02.01.02 AS.txt`.
- RES, 4.2.8, PDF p. 32, text line 1362: `docs/specs/knx-specifications/sources/03_05_01 Resources v01.10.01 AS.txt`.
- RES, 4.3.36 Table16, PDF p. 84, text line 3906: `docs/specs/knx-specifications/sources/03_05_01 Resources v01.10.01 AS.txt`.

**Tests and expected result**

- `tests/specification/test_requirements.py::test_memory_verify_001`
- `tests/specification/test_requirements.py::test_memory_mode_001`

Both byte-response branches are supported; configured mode is not reported as established hardware state.

Links are existing supporting or blocking tests, not a claim that every new statement is already frozen/tested.

**Next evidence**

The simulator tests in `tests/cross_cutting/test_management_specification_extensions.py` evidence read/modify/write, fresh confirmation, preservation of other bits, session change and write abort on a mode deviation. Fresh confirmation and verification before every block are stricter local rules. Device/transport evidence remains open.

## GAP-07: Offline during LoadCompleting and completion evidence

Mask/scope: 07B0 / Property-LSM. Status: TEILWEISE_GEKLAERT.

**MUST**

- LoadCompleted is the sent event; LoadCompleting5 is an intermediate state reported by the server.
- If the server goes offline during LoadCompleting, it shall send LoadCompleting at least once beforehand in the response to LoadCompleted.
- The client must allow at least30 seconds before treating an expected LSM transition as failed; this is not a universal reboot or reconnect timeout.

**SHOULD**

No additional evidence recorded.

**OPEN**

- What mask/product-specific restart timing and stable identity/content evidence is required for a recovery check?
- The existing simulator aborts with uncertain-state reporting; automatic completion recovery is not implemented.

**IMPLEMENTATION RULE**

- Loss of connection during observed completion must not be promoted to success or trigger automatic download/write replay.
- CompletionUnknown is a proposed client result state. Reconnect/read-only identity, load-state and content checks may establish a later result only under a separately specified policy.

**Source references**

- RES, 4.23.2.3.2, PDF p. 294, text line 13920: `docs/specs/knx-specifications/sources/03_05_01 Resources v01.10.01 AS.txt`.
- RES, 4.23.2.1, PDF p. 293, text line 13868: `docs/specs/knx-specifications/sources/03_05_01 Resources v01.10.01 AS.txt`.

**Tests and expected result**

- `tests/specification/test_requirements.py::test_lsm_states_002`
- `tests/specification/test_requirements.py::test_lsm_time_001`
- `tests/downloads/test_download_runtime.py::test_stuck_transition_has_one_bounded_wait_and_no_write_replay`

Never infer completed download from a timeout or successful reconnect alone.

Links are existing supporting or blocking tests, not a claim that every new statement is already frozen/tested.

**Next evidence**

Add a separate read-only completion recovery design; keep actual writes and restarts unauthorised.

## GAP-08: Mutable memory areas and MCB CRC

Mask/scope: 07B0 / MCB. Status: TEILWEISE_GEKLAERT.

**MUST**

- CRC-Control bit0=0 marks an area that will not change after download; bit0=1 permits application changes after loading.
- The device calculates CRC on Loading-to-Loaded using segment contents from the beginning; the CRC value is valid in Loaded only.

**SHOULD**

No additional evidence recorded.

**OPEN**

- How does ETS choose full/differential transfer and preservation for bit0=1 in the applicable profile?
- The parameter/example CRC discrepancy remains separate: initFFFF gives29B1, whereas the example printsE5CC.

**IMPLEMENTATION RULE**

- Do not assume a captured CRC proves the later current contents of an application-mutable segment.
- Do not infer that mutable segments are excluded from CRC or may be skipped during differential download.
- Require a documented preservation/differential policy before overwriting any application-mutated bytes.

**Source references**

- RES, 4.2.27.1.1, PDF p. 39, text line 1711: `docs/specs/knx-specifications/sources/03_05_01 Resources v01.10.01 AS.txt`.
- RES, 4.2.27.1.2, PDF p. 39, text line 1715: `docs/specs/knx-specifications/sources/03_05_01 Resources v01.10.01 AS.txt`.

**Tests and expected result**

- `tests/specification/test_requirements.py::test_crc_001`
- `tests/specification/test_requirements.py::test_mcb_001`

No unconditional CRC exception or differential-download enablement for mutable areas.

Links are existing supporting or blocking tests, not a claim that every new statement is already frozen/tested.

**Next evidence**

Define and independently validate a segment preservation policy; do not remove the current CRC conflict blocker.

## GAP-09: ETS image creation and CreateStandardImage

Mask/scope: application/profile dependent. Status: TEILWEISE_GEKLAERT.

**MUST**

- The SDK method returns both load controls and image segments.
- CreateStandardImage requires a Device-initialised download plugin; ApplicationProgram-only initialisation is not supported.

**SHOULD**

No additional evidence recorded.

**OPEN**

- Which computations are performed before the method and which within it for the applicable ETS/product versions?
- No SDK execution or same-input original ETS reference image exists in our evidence.

**IMPLEMENTATION RULE**

- Treat parameter calculations, assignments, active modules/objects and table generation as dependencies requiring evidence, not as a proven ETS call order.
- Do not reduce CreateStandardImage to buffer serialisation, and do not assume it performs every upstream calculation.

**Source references**

- SDK, DownloadPluginBase.CreateStandardImage, XML line 26916, text line 26916: `docs/specs/knx-specifications/sources/ets6-sdk-6.4.0/Knx.Ets.Sdk.xml`.
- SDK, ApplicationProgram.PreEts4Style, XML line 4086, text line 4086: `docs/specs/knx-specifications/sources/ets6-sdk-6.4.0/Knx.Ets.Sdk.xml`.

**Tests and expected result**

- `tests/specification/test_requirements.py::test_image_001`

Unchanged snapshot simulation remains distinct from a complete ETS-equivalent changed-parameter image.

Links are existing supporting or blocking tests, not a claim that every new statement is already frozen/tested.

**Next evidence**

Obtain an authorised ETS device/plugin context and reference-image workflow without claiming undocumented SDK behavior.

## GAP-10: Source precedence and conflict resolution

Mask/scope: all supported profiles. Status: OFFEN.

**MUST**

No additional evidence recorded.

**SHOULD**

No additional evidence recorded.

**OPEN**

- No general published total ordering of System Specification, Profile, manufacturer controls and SDK options has been established.
- Resolve conflicts individually, including eight-byte MCB versus recipe data and detailed PID14 control versus the feature-table shorthand.

**IMPLEMENTATION RULE**

- Record source version, profile, rule scope and explicit option activation for each decision.
- Read general resource rules together with the profile. An SDK option name or manufacturer recipe alone does not establish a permitted override.
- Keep unresolved source contradictions blocked; do not invent a universal hierarchy.

**Source references**

- CFG, 1.1, PDF p. 8, text line 267: `docs/specs/knx-specifications/sources/03_05_03 Configuration Procedures v02.01.01 AS.txt`.
- SDK, ApplicationOptions.LegacyPatchManufacturerIdInTaskSegment, XML line 3568, text line 3568: `docs/specs/knx-specifications/sources/ets6-sdk-6.4.0/Knx.Ets.Sdk.xml`.

**Tests and expected result**

- `tests/specification/test_requirements.py::test_mcb_001`
- `tests/downloads/test_download_tasks.py::test_task_identity_needs_a_verified_management_style_even_with_legacy_patch`
- `tests/downloads/test_download_tasks.py::test_mask_file_style_two_keeps_the_own_identity_despite_legacy_patch`

No silent exception or source substitution; a blocker stays a blocker until documented evidence closes it.

Links are existing supporting or blocking tests, not a claim that every new statement is already frozen/tested.

**Next evidence**

Establish case-specific applicability records rather than promoting the working methodology to an official precedence rule.

## Limits and working state

The assumed image evaluation order remains a technical dependency
structure, not a proven ETS call sequence. Our classification does not construct
any standard precedence rule. Secondary libraries do not replace
normative evidence, and new source evidence does not change the frozen catalog.

This register supplements the existing source/test matrix. The team fully lifted the earlier
additional test lock on November 12, 2026.
Tests and matrix can be maintained in the regular development flow.
Original sources and historical evidence remain preserved. No code/device/
server intervention, no new device readout, no SDK executed.
Knowledge recorded project-locally.
