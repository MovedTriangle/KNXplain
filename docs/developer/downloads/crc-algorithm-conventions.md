# CRC: Algorithm Convention and PID27 Input Range Kept Separate

November 8, 2026. The user points out direct versus augmented calculation.
Before any intervention, the server process was checked: only the own virtual test server 8473,
no restart and no real bus or device action. No protected files,
pins, archive vectors, or existing device CRC procedures were changed.

## Mathematical Clarification

Poly 1021, no reflection, and XorOut 0 are the same for the following forms:

| Form | Initial state | Processing | Check `123456789` |
| --- | --- | --- | --- |
| Direct high-byte XOR form (`crc_hqx`) | FFFF | Message, no extra bits | 29B1 |
| Direct AUG form | 1D0F | Message, no extra bits | E5CC |
| Serial polynomial division | FFFF | Shift message bits in at the bottom, then 16 zero bits | E5CC |
| Wrong equation with augmentation | FFFF | `crc_hqx(message + 00 00)` | 0B84 |

The second and third rows are equivalent algorithm representations.
"Append 16 zero bits" must be defined together with the correct register
processing convention. It must not be implemented as a mere appending
of two bytes to the input of a routine that already works directly. The zero bits
are part of the CRC calculation, not additional device or property payload bytes.

The equality we have already checked,
`crc_hqx(data,1D0F) == crc_hqx(00 00 + data,FFFF)`, remains mathematically correct.
It still does not prove an actual zero-byte prefix in the device memory.
A numeric match with 1D0F alone also does not prove a differently set
physical initial state of the device algorithm.

Primary implementation sources:
[SRecord explanation with serial derivation](https://srecord.sourceforge.net/crc16-ccitt.html)
and [RIOT API for direct AUG/FALSE variants](https://api.riot-os.org/group__sys__checksum__crc16__ccitt.html).
They prove the mathematics and implementations, not a KNX PID27 release.
The Siemens TP-UART reference mentioned by the user was not verified here as a
concrete original section and was not used as PID27 evidence.

`configuration/crc.py:crc16_ccitt_aug` fixes the pure direct variant to
init 1D0F without additional zero bits and check E5CC. The independent serial
routine `crc16_ccitt_augmented_register` uses exclusively init FFFF plus 16 trailing zero bits. Both APIs
offer no freely mixable init or augment flags. Fixed vectors for empty,
`A`, `123456789`, 256×`A`, bytes 0..255, and all 256 single-byte values check
the equivalence independently. This is a generic CRC building block and no
switch of an existing decoder or download profile.

## The Original KNX Section Is Already Available Locally

`docs/specs/knx-specifications/sources/03_05_01 Resources v01.10.01 AS.txt`,
§4.2.27.1.2, PDF pages 39–40, lines 1714–1730, states:

> according to the segment’s memory content right from the beginning

The management server, that is the device, calculates the CRC at the transition
Loading→Loaded. This establishes a range statement about the segment memory content.
The ten InlineData bytes of an MCB write recipe are therefore not
automatically the CRC input stream. The section gives no positive basis to
append an additional header to the segment data. This covers the start address,
MCB length and control fields, and the stored CRC field. If header and counter bytes
themselves lie within the protected memory segment, they must be distinguished from an
additionally constructed MCB metadata prefix.

For a concrete hardware release, the following are still missing: the exact mapping of the
MCB entries to the actual memory bytes, the matching calculation
convention, and the preservation policy for changing content. In the
historical capture, table data are serialized from property values.
This is no additional independent memory capture of these tables.

A direct parameter comparison of FFFF/29B1 against example E5CC proves
**no mandatory standard error without a defined calculation convention**.
Augmentation can explain the values. The original matrix was initially left unchanged. Meanwhile,
the user has explicitly approved the concrete CRC-001 patch. Both
conventions are checked separately. This correction is no evidence of a
universal device profile.

## Implementation Decision and Open Limits

- Mathematical AUG building block and E5CC check vector fixed separately.
- The P6 report shows direct and serial convention and their counterexamples.
- `selected_execution_crc=None`, PID27 range binding unproven, and real
  releases false. No manufacturer or mask heuristic, no prefix insertion.
- The existing Gira FFFF read path, previous synthetic model checks, and
  normal Schneider locks remain unchanged. A successful generic
  E5CC test is no justification for switching them.
- Comparing stored device CRCs and own host recalculation are
  different evidence. `LoadImageProp` reads CRC metadata. This implies
  no general obligation to write a host-calculated CRC value.

Focused **83 tests passed**, including independent convention vectors,
P6 and reference checks, and lock guards.
Finally **1275 passed**, no errors or skips, one known Starlette/httpx
notice, 136.16 s. Python compilation checked.
Source audit valid with this actual full JUnit,
57 registered cases green. The existing 6 blockers and 1 conflict remain unchanged.
Lock manifest pin and original v5 archive hash unchanged.
Knowledge: new convention clarification and remaining limits documented
project-locally. No global substitute write-back.

The
named FALSE building block preserves the three actually matching Gira stamps
7a17/8b02/5676. The System B completion still uses the evidenced AUG convention.
