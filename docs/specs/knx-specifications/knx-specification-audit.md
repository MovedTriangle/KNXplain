# Source comparison and KNX/ETS specification tests

## What is now proven

The requirements matrix contains **53 individual requirements and 79 dedicated
test cases** from seven sources. Since November 15, 2026, it includes eight rules on
flags, priorities and size codes of the group object tables of all
supported masks ([audit report](knx-mask-flag-specification-audit.md)). Each registered requirement has
a source reference with section, PDF page or SDK member, text anchor,
source checksums, implementation file and a dedicated test.
19 existing PDFs are inventoried. This is **not a complete review of
all sections of these PDFs or of the entire SDK documentation**. The scope
is deliberately recorded in the machine-readable catalog. The team must collect
further requirements separately. There is no computed blanket 100% rate.

47 requirements are locally verified for the isolated implemented behavior.
Four requirements are open/blocked. Two are conflicts where the
user kept the ETS behavior (OBJTAB-TYPE-RESERVED-001,
SYSB-ORDER-001). Their tests record the ETS behavior. The CRC rule is locally evidenced.
The earlier conflict is no longer listed separately in the current matrix.
This is not a universal device CRC or hardware statement. A passed blocking test only
shows that the tool does not release the unresolved case as conforming. It does not replace
the implementation of the requirement.

## Deviations corrected from the comparison

- **Load state deadline:** Resources §4.23.2.1 requires at least 30 seconds before
  the failure decision for a missing state transition. The default is now
  30 seconds. An exhausted poll budget must not shorten this deadline.
  The fixed test uses independent virtual time and verifies 30 seconds even
  with only one allowed poll. Explicitly accelerated model tests are marked as
  such. They are no evidence of real timing conformance.
- **Legacy array bit:** Application Layer §3.4.3.1, footnote 4, requires the client
  not to evaluate bit 6 of the type byte. Client and description parser now tolerate
  the bit. The new model server still does not set it.
- **Allocation:** Mode 0 preserves existing physical bytes, mode 1 uses the
  fill value. Unload and failed allocation return a null pointer.
  The tool does not reject repeated allocation of the same segment as self-overlap.
  It ignores allocation outside Loading.
- **Verify mode:** Inactive mode has no application response to MemoryWrite.
  Active mode returns MemoryResponse with explicitly read-back bytes.
  Codec and model support both variants. The tool still does not determine the
  actual device bit through a real management procedure.
- **Element 0:** A query for the array length returns count 1 and two bytes.
  This holds for a request with count>1 as well. The client planner no longer generates such
  multiple queries. The response verification accepts the normative count 1 response.
- **Load events:** New implementations ignore unknown events.
  StartLoading is also allowed from Loaded, and repeated StartLoading keeps Loading.
  Error stays Error on StartLoading. LoadCompleted only acts in Loading.

The PID27 recipe buffer has since been clarified based on the ETS6.4.8718.0 code:
The wire PDT stays strictly eight bytes. An explicit preparation step
selects the first eight of ten bytes for the examined count 1 recipe, without changing the
manufacturer recipe. The device calculates MCB CRCs at load completion.
The old ten-byte model contract and the exception switch are removed.
The user explicitly approved the protected test and matrix changes and checksums
this required.
Report format 6, image format 5. The historical initial audit log is unchanged.


## Editing the specification tests

On November 12, 2026, the user fully lifted the earlier test lock.
The protection instruction and lock manifest are removed. Changes
to these tests no longer require a separate approval. The tests
and requirements matrices remain part of normal verification.

The technical verifications of source hashes, source references, original fixtures and
actual test results remain. Historical audit reports and original sources
are still preserved. The release of real device actions
continues to follow the root AGENTS.md.

## Execution and evidence

```sh
.venv/bin/python -m pytest -q tests/specification tests/cross_cutting/test_management_specification_extensions.py tests/simulation/test_capacity_property_detection.py --junitxml=/tmp/knx-spec.xml
.venv/bin/python scripts/verification/audit_download_specifications.py --junit /tmp/knx-spec.xml
.venv/bin/python scripts/verification/audit_download_specifications.py --junit /tmp/knx-spec.xml --require-conformance
```

The last command currently returns exit code 2 as expected, because requirements
remain open. The audit counts missing, skipped or failed tests
as no passed evidence. Without a JUnit report, the audit tool claims
no test execution. Source hash/anchor deviations invalidate the audit.
The audit changes neither sources nor tests and sends nothing.

```sh
# Local simulation only, with eight-byte MCBs and a device CRC model.
.venv/bin/python scripts/simulation/simulate_download.py tests/fixtures/specification/1.1.7.zip
```

Machine-readable catalog: docs/specs/knx-specifications/data/knx-download-requirements.json.
Initial audit (historical, 45 rules): docs/specs/knx-specifications/evidence/knx-specification-audit/initial-specification-tests.xml.
`tests/diagnostics/test_specification_audit.py` runs `tests/specification` itself on every run and audits the
fresh JUnit report. A stored report is not needed for this.
Further result reports: docs/specs/knx-specifications/evidence/knx-specification-audit

## Requirements matrix

"Locally" refers exclusively to the behavior verified in isolation.
The following items therefore stay unproven:
the complete connection, device identity,
transport/sequence/acknowledgement processing, path capacity, real
authorization, complete ETS image preparation and device CRC.

| ID | Rule | Source / source reference | Evidence status | Test |
| --- | --- | --- | --- | --- |
| LSM-UNLOAD-001 | Unload consists of event 04h plus nine zero octets. | MP §3.31.3.1, PDF p. 138 | locally verified | `test_lsm_unload_001` |
| LSM-START-001 | Start Loading consists of event 01h plus nine zero octets. | MP §3.31.3.2, PDF p. 139 | locally verified | `test_lsm_start_001` |
| LSM-COMPLETE-001 | LoadCompleted consists of event 02h plus nine zero octets. | MP §3.31.3.3, PDF p. 139 | locally verified | `test_lsm_complete_001` |
| LSM-CONTROL-001 | PDT_CONTROL has one read octet and ten write octets. | ID §4.1 Table 6, PDF p. 18 | locally verified | `test_lsm_control_001` |
| LSM-REPLY-001 | The load-event property response contains a single current state octet. | MP §3.31.3.5, PDF p. 142 | locally verified | `test_lsm_reply_001` |
| LSM-TIME-001 | The client waits at least 30 seconds before declaring an expected transition failed. | RES §4.23.2.1, PDF p. 293 | locally verified | `test_lsm_time_001` |
| LSM-TIME-002 | A local poll budget must not shorten the normative transition-failure deadline. | RES §4.23.2.1, PDF p. 293 | locally verified | `test_lsm_time_002` |
| LSM-STATES-001 | An Unload may expose intermediate state Unloading=4 before Unloaded=0. | RES §4.23.2.3.1, PDF p. 294 | locally verified | `test_lsm_states_001` |
| LSM-STATES-002 | LoadCompleted may expose LoadCompleting=5 before Loaded=1. | RES §4.23.2.3.1, PDF p. 294 | locally verified | `test_lsm_states_002` |
| LSM-ERROR-001 | Error=3 is terminal for the attempted client transition, not success. | RES §4.23.2.3.1, PDF p. 294 | locally verified | `test_lsm_error_001` |
| ALLOC-ENCODING-001 | Data Relative Allocation is subtype 0Bh, 32-bit size, mode, fill, two reserved zero octets; mode bits1..7 zero. | MP §3.31.3.4, PDF p. 141 | locally verified | `test_alloc_encoding_001` |
| ALLOC-PRESERVE-001 | Mode0 preserves existing physical memory; fill is used only with mode bit0 set. | MP §3.31.3.4, PDF p. 142 | locally verified | `test_alloc_preserve_001` |
| ALLOC-FILL-001 | Mode1 fills the allocated region with the supplied fill octet. | MP §3.31.3.4, PDF p. 142 | locally verified | `test_alloc_fill_001` |
| ALLOC-LOADING-001 | Allocation only occurs in Loading; other states ignore allocation. | CFG §3.5.1.2, PDF p. 39 | locally verified | `test_alloc_loading_001` |
| ALLOC-UNLOAD-001 | Unload frees the segment and sets PID_TABLE_REFERENCE to zero. | CFG §3.5.1.2, PDF p. 39 | locally verified | `test_alloc_unload_001` |
| ALLOC-FAILURE-001 | Failed allocation sets the reference pointer to zero, including failure after an earlier allocation. | CFG §3.5.1.2, PDF p. 39 | locally verified | `test_alloc_failure_001` |
| ALLOC-REPEAT-001 | Reallocation releases the old segment and attempts the requested size at the original base. | CFG §3.5.1.2, PDF p. 40 | locally verified | `test_alloc_repeat_001` |
| PROPERTY-HEADER-001 | PropertyValue_Read encodes object/PID, four-bit count and twelve-bit start index. | AL §3.4.4.1, PDF p. 63 | locally verified | `test_property_header_001` |
| PROPERTY-REPLY-001 | Property reply target, PID, count and start must match the operation. | MP §3.25.2, PDF p. 117 | locally verified | `test_property_reply_001` |
| PROPERTY-ZERO-001 | An element-zero read returns one two-byte array length even when more elements were requested; client planner emits only one. | AL §3.4.4.1, PDF p. 64 | locally verified | `test_property_zero_001` |
| PROPERTY-CHUNKS-001 | Transfers split at whole Property elements and preserve the logical range. | MP §3.25.2, PDF p. 118 | locally verified | `test_property_chunks_001` |
| PROPERTY-COUNTS-001 | Property count is a four-bit field; larger logical reads use multiple legal requests. | AL §3.4.4.1, PDF p. 64 | locally verified | `test_property_counts_001` |
| DESCRIPTION-TARGET-001 | Description lookup by PID ignores the requested index; lookup by index requires returned index equality. | AL §3.4.3.1, PDF p. 56 | locally verified | `test_description_target_001` |
| DESCRIPTION-LEGACY-001 | The client ignores legacy array marker bit6 and uses max_nr_of_elem. | AL §3.4.3.1 footnote 4, PDF p. 57 | locally verified | `test_description_legacy_001` |
| DESCRIPTION-MISSING-001 | Zero maximum element count means a missing/problematic Property, not a valid control Property. | AL §3.4.3.1, PDF p. 56 | locally verified | `test_description_missing_001` |
| PDT-WIDTH-001 | Supported PDTs have the lengths in Table6, including GENERIC_08=8 and GENERIC_10=10. | ID §4.1 Table 6, PDF p. 19 | locally verified | `test_pdt_width_001` |
| PROPERTY-ACCESS-001 | The client enforces described writable flag, access levels and Property capacity. | AL §3.4.3.1, PDF p. 58 | locally verified | `test_property_access_001` |
| IO-LIST-001 | PID71 element0 counts objects; elements1..n enumerate object types in increasing actual object-index order. | RES §4.3.22, PDF p. 72 | locally verified | `test_io_list_001` |
| MEMORY-HEADER-001 | Memory uses sixteen-bit addresses, UserMemory packs a twenty-bit address and four-bit count. | AL §3.5.3,3.5.6.2, PDF p. 117 | locally verified | `test_memory_header_001` |
| MEMORY-NEGATIVE-001 | A zero-count Memory response is failure rather than successful data. | AL §3.5.3, PDF p. 109 | locally verified | `test_memory_negative_001` |
| MEMORY-VERIFY-001 | Inactive Verify Mode has no application response; active mode returns explicit readback through MemoryResponse. | AL §3.5.4, PDF p. 112 | locally verified | `test_memory_verify_001` |
| MEMORY-SERVICES-001 | Client uses Memory below64KiB and UserMemory above64KiB, splitting a boundary-crossing block. | CFG §3.5.1.4 Table5, PDF p. 42 | locally verified | `test_memory_services_001` |
| REFERENCE-BITS-001 | PID7 pointer is four bytes, nonzero after allocation, with the upper twelve bits zero. | CFG §3.5.1.4, PDF p. 41 | locally verified | `test_reference_bits_001` |
| MCB-001 | MCB elements are eight bytes; ten-byte manufacturer recipe data must not redefine this PDT. | RES §4.2.27, PDF p. 39 | locally verified | `test_mcb_001` |
| CRC-001 | Resolve source discrepancy: stated poly1021/initFFFF/no-reflect/no-xor gives29B1, while the example saysE5CC. | RES §4.2.27.1.2, PDF p. 40 | Source contradiction; blocking test | `test_crc_001` |
| CONNECTION-001 | LSM writes require connection-oriented management with actual connection handling. | MP §3.31.3, PDF p. 138 | open; blocking test | `test_connection_001` |
| APDU-CAP-001 | Determine usable APDU length from local/target/path capabilities before extended management. | CFG §2.6, PDF p. 33 | open; blocking test | `test_apdu_cap_001` |
| IMAGE-001 | Full ETS image creation uses the documented device/plugin context and includes required image preparation. | SDK §DownloadPluginBase.CreateStandardImage, XML line 26916 | open; blocking test | `test_image_001` |
| SDK-LOAD-IMAGE-001 | LoadImageProp reads from the device into image metadata; it must not be treated as a write. | SDK §LoadControls.LoadImageProp, XML line 22188 | locally verified | `test_sdk_load_image_001` |
| SDK-WRITE-PROP-001 | Preserve recipe bytes. Prepare the evidenced PDT/count prefix explicitly. Verify the raw wire length strictly. | SDK §LoadControls.WriteProp constructor, XML line 23398 | locally verified | `test_sdk_write_prop_001` |
| LSM-IGNORE-001 | New implementations ignore unknown events; NoOperation and unknown event preserve states0..3. | TSSG §1.1 note3;2.2.1,2.3.1,2.4.1,2.5.1, PDF p. 4 | locally verified | `test_lsm_ignore_001` |
| LSM-RESTARTLOAD-001 | StartLoading moves Unloaded/Loaded to Loading, keeps Loading, and leaves Error in Error. | TSSG §2.2.2,2.3.2,2.4.2,2.5.2, PDF p. 34 | locally verified | `test_lsm_restartload_001` |
| LSM-COMPLETE-002 | LoadCompleted only completes Loading; outside Loading it does not mark data newly valid. | RES §4.23.2.3.2 Table93, PDF p. 295 | locally verified | `test_lsm_complete_002` |
| MCB-LOADING-001 | MCB writes only have effect while Loading. | RES §4.2.27, PDF p. 39 | locally verified | `test_mcb_loading_001` |
| MEMORY-MODE-001 | Establish actual device Verify Mode before choosing write-response semantics. | AL §3.5.4, PDF p. 111 | open; blocking test | `test_memory_mode_001` |
| OBJTAB-SIZE-001 | Value field type 15–248 octets = octets + 6, 252 octets = 255 (K1). | RES §4.18.6.2.4.1.4 Tab. 88, PDF p. 272 | locally verified | `test_objtab_size_001` |
| OBJTAB-SIZE-002 | Type 1/2 type octet: codes 0–14 only, no VARDATA; larger codes refused (K4). | RES §4.18.3.1.2.1 Fn. 58, PDF p. 264 | locally verified | `test_objtab_size_002` |
| OBJTAB-PRIO-001 | Priority 00 is system priority, written back unchanged (K2). | RES §4.18.3.1.2.1, PDF p. 263 | locally verified | `test_objtab_prio_001` |
| OBJTAB-SEGMENT-001 | Type 1/2 bit 5 is the segment selector, not Read on Init (A1). | RES §4.18.3.1.2.1, PDF p. 263 | locally verified | `test_objtab_segment_001` |
| OBJTAB-SEGMENT-002 | System 300 bit 5 (memory segment) kept from the device (K3). | RES §4.18.5.2.4, PDF p. 267 | locally verified | `test_objtab_segment_002` |
| OBJTAB-FIXED-001 | Flags a mask does not hold are not editable in the project (A2). | RES §4.18.6.2.4.1.3 Note 85, PDF p. 271 | locally verified | `test_objtab_fixed_001` |
| OBJTAB-TYPE-RESERVED-001 | Type octet bits 7/6 shall be 0; kept from the device like ETS (K5). | RES §4.18.3.1.2.1, PDF p. 264 | Conflict; ETS kept | `test_objtab_type_reserved_001` |
| SYSB-ORDER-001 | System B: address before association table; ETS mask order kept (K6). | CFG §3.5.2, PDF p. 44 | Conflict; ETS kept | `test_sysb_order_001` |

## Source inventory and scope limits

Newly taken from the already existing official ZIP: Application Layer
v02.01.01 and Standardized Identifier Tables v01.04.01, each PDF and text
with SHA. No new
downloads and no SDK or manufacturer programs executed. Existing source hashes
and concrete source references are fully in the JSON catalog.

Directly traced for this first Schneider pass: Management Procedures,
Resources, Configuration Procedures, Application Layer, Identifier Tables,
Load State Machine test descriptions and SDK LoadControls/CreateStandardImage.
The remaining inventoried documents (legacy profiles 2705/27B0, general
profiles, Architecture/Glossary, BCU/BIM, Cookbook/ManufacturerTool and XML/
project formats) are neither marked as blanket fulfilled nor as completely irrelevant.
Their additional applicable requirements and the complete coverage of all chapters
already consulted remain further audit work.
In particular, our isolated byte/model test does not replace the complete
EITT/BDUT test campaign from TSSG.

Knowledge: Matrix, sources and deviations documented project-locally.
No global KaGe access without project assignment. No real device action,
restarts, smoke detector actions or subagents. Before the start, no server/listener
was found on 8470, and none was started. The project JSON stays unchanged.

Source reference re-verification: Seven text anchors that were initially localized too generally were corrected
after explicit user approval. At the same time, the verification switched to the
specified line. The hash/anchor verification is a structural control and
does not replace a content review of the sources.

## Supplementary Specification Gap Register

The ten manufacturer/protocol/implementation questions are documented separately with
MUST/SHOULD/OPEN/IMPLEMENTATION RULE:
[knx-specification-gaps.md](knx-specification-gaps.md), machine-readable in
knx-specification-gaps.json. This register changes neither frozen tests
nor the initial 45-rule matrix (53 requirements since November 15, 2026). Linking existing tests is no automatic
evidence of all newly captured statements.
