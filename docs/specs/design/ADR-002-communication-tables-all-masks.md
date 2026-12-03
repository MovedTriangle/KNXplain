# Support communication tables through mask-declared formats

## Status

Accepted and implemented.

## Context

At the time, the supported families could read address and association tables, but only System B read the object table and generated tables. Flag encoding was duplicated. Download images existed only for `0705` and `07B0`, and the `0705` object table was treated as an unchanged code segment. Other masks were blocked from flag editing.

ETS builds a mask-neutral object list with inactive one-bit entries for gaps. An object is active when communication is enabled, or it has an association. `resetCommunicationEnabledIfNoAssociation` controls the communication flag for unlinked objects. The packed flags are C `0x04`, R `0x08`, W `0x10`, I `0x20`, T `0x40` and U `0x80`. Priority occupies bits 1–0 (low 3, high 1, alert 2, otherwise 0).

## Decision

Build a shared project-derived model containing address entries, associations and object entries with number, activation, six flags, priority and size. Encode flags once. Select a formatter by the mask registry's `Flavour`. Reuse the existing parsers and have each formatter parse captured bytes and generate the corresponding image bytes.

| Family | Masks or descriptor | Address flavour | Association flavour | Object flavour |
| --- | --- | --- | --- | --- |
| System 1 TP | 0010–0013 | `AddressTable_Bcu1` | `AssociationTable_Bcu1` | `GroupObjectTable_Bcu10`, `GroupObjectTable_Bcu11` |
| System 1 PL | 1011–1013 | `AddressTable_Bcu1PL` | `AssociationTable_Bcu1` | `GroupObjectTable_Bcu1PL` |
| System 2 | 0020, 0021, 0025 | `AddressTable_Bcu1` | `AssociationTable_Bcu2` | `GroupObjectTable_Bcu2` |
| System 7 | 0700, 0701, 0705, 2705, 5705 | `AddressTable_Bcu1` | `AssociationTable_M112` | `GroupObjectTable_M112` |
| System 300 legacy | 0300, descriptor 0x00 | `AddressTable_Bcu1` | `AssociationTable_M112` | `GroupObjectTable_Bcu2` |
| System 300 | 0300, descriptor 0x01 | `AddressTable_SystemB` | `AssociationTable_SystemB` | `GroupObjectTable_System300` |
| System B | 07B0, 17B0, 27B0, 57B0 | `AddressTable_SystemB` | `AssociationTable_SystemB` | `GroupObjectTable_SystemB` |

`07B0` and `17B0` also declare the Bcu1/M112 flavours. Couplers 0910/0911/0912/091A use a filter table. cEMI 0900/2920, dummy, IoT and 1900 have no group communication tables.

Capture memory-backed object tables through `GroupObjectTablePtr` or the `ComObjectTable` code segment with provenance and a checksum. The formatter patches the captured base, keeping value pointers and the top two type bits. The lower six type bits carry the size code. System 2/7 preserve configuration bit `0x20`. Address tables start at `0x116` on System 1/2 and `0x4000` on System 7. Association tables are located by pointer. Modern System 300 and System B rebuild property-backed tables through the declared resources.

Resolve the load procedure from the application first, then the active mask. System 1, System 1 PL and System 2 (0020/0021) declare a mask procedure. System 7, System 300, System B and 0025 use the product procedure. Derive memory layout and table placement from mask resources. Support absolute segments for memory masks, including the object table, and preserve the BCU2 Simple/LSM distinction. Use family or mask capabilities to remove the blanket flag-edit restriction. Keep partial modes scoped to System B in this design.

## Rationale

ETS separates the logical model from its storage formats. Using the same separation avoids duplicating flag rules or maintaining mask-number conditions. Patching the captured bytes preserves firmware-dependent fields. Rebuilding property tables follows the semantics of those formats.

## Consequences

- Implementation order is format research, neutral model and formatters, memory-mask capture, image integration, and family-wide simulation and verification. Prioritize M112 (`0705`), then System B, System 2, System 1 and System 300 in formatter development.
- Family rollout starts with System 2 (0020/0021), then System 1, System 1 PL, the remaining System 7 masks, System 300 and System B variants 17B0/27B0/57B0.
- Confirm the System 1 `b3` bit and object number versus table index. Release eligibility requires independent hardware evidence and explicit approval. At decision time `HARDWARE_PROVEN_MASKS` contained only `0x0705`. It now also contains `0x07B0`.

## Verification

Require byte-identical parse/format round trips with unchanged inputs and isolate flag edits to the target object's configuration byte. Use fixtures 1.1.1/1.1.4 (`0705`) and 1.1.7/1.1.11/1.1.19 (`07B0`) and synthetic bytes for other formats. Extend virtual devices and offline verification by family and preserve the nine existing cases. The original implementation plan called for the full offline suite after image integration and each family.

[Communication tables](../../developer/configuration/communication-tables.md) · [Communication flags](../../user/configuration/communication-flags.md)
