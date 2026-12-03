# Audit report: mask and flag processes against the KNX standard v3.0.0

As of: November 15, 2026. Audit report only, no code or test change.
Supplements the ETS comparison ([communication-tables.md](../../developer/configuration/communication-tables.md)) and the
requirements matrix ([knx-specification-audit.md](knx-specification-audit.md)), which so far cover
neither object table/flag encoding nor mask-specific load procedures.

Sources (text under `docs/specs/knx-specifications/sources`):
RES = Resources v01.10.01, CFG = Configuration Procedures v02.01.01,
MP = Management Procedures v02.01.02, PRO = Profiles v02.01.01.
ETS source: mask definitions `src/knxplain/devices/masks/*/mask_*.py` and
the decompiled ETS6 (not part of the repository).

Scope: all supported masks (System 1, 2, 7, 300, 300 Legacy, B).
Limit: In v3.0.0, RES specifies the S-Mode object table only as realization type 1
(0010–0012, 1012/1013), 2 (0020/0021), 6 (System 300) and 7 (System B). For BIM M112
(07xx) there is only the E-Mode type 3 (§4.18.9). CFG contains no download procedure
for System 1, 2 and 7. There, only the resource procedures from RES §4.16/§4.17 are normative.

Sections 1 to 3 record the state at audit time. The cited files and line numbers are historical: the formatters have
since moved to `src/knxplain/configuration/table_formats/` (`base.py`, `system1.py`, `system300.py`, `system7.py`,
`system_b.py`), and `object_size.py` and `group_objects.py` live in `src/knxplain/configuration/`. Findings K1–K4, A1 and A2 are
implemented (section 5), so their "knxplain / ETS" and "Location" columns no longer describe the current code.

## 1. Conflicts ETS ↔ standard (decision requested per case)

| No | Finding | Standard | knxplain / ETS | Risk |
|---|---|---|---|---|
| K1 | Size code for 15–49 bytes | RES §4.18.6.2.4.1.4 Tab. 88 (PDF 272): code = bytes + 6 (21…55) | `object_size.py:12-15,34`: code 0 (= 1 bit), like ETS `GetObjectSizeCode` | High: The device sees a 1-bit object. Affects System B. |
| K2 | Priority 00 on read | RES §4.18.3.1.2.1 (PDF 263): 00 = system priority | `base.py:53-65`: 0 is read as alarm (10), with a warning, like ETS `UnpackObjectFlags` | Medium: The display is wrong. Writing back from the read model changes 00→10 (*hypothesis*, write path not traced). |
| K3 | System 300 bit 5 | RES §4.18.5.2.4 (PDF 267): bit 5 = device-internal memory segment selector | `system300.py:24,63`: bit 5 is always cleared | Medium: The device loses the segment value. Whether ETS clears the bit the same way is not proven. The docstring only proves that ETS writes "only byte 1" (*hypothesis*). |
| K4 | Size codes in memory masks | RES §4.18.3.1.2.1 type octet (PDF 264-265): only codes 0–14. VARDATA "no longer allowed" (fn. 58) | `size_code` is mask-independent: codes 15–20 (5/7/9/11/12/13 bytes), 15 (`LegacyVarData`) and 56 are also written for System 1/2/300 Legacy | Medium: Codes outside the range of the mask. ETS equality per comment. |
| K5 | Type octet bit 7/6 | RES §4.18.3.1.2.1: reserved, "shall be 0" | `base.py:137`, `system7.py:26`: bits are taken from the device, like ETS | Low: A device value other than 0 there gives the bit an effect. |
| K6 | Order of the System B complete download | CFG §3.5.2 (PDF 42-44): per segment in sequence AP2 → AP1 → GOT → address table (09) → association table (10) | ETS mask 07B0/17B0: first set all segments to Loading, then write data in the order GOT/assoc./addr. and send LoadCompleted 5…1, so assoc. before addr. | Low: CFG §1.1 allows "slight modifications". The unload order 5…1 conforms to the standard. |

## 2. Deviations without ETS coverage (knxplain-specific)

| No | Finding | Standard | Location | Effect |
|---|---|---|---|---|
| A1 | Bit 5 of the memory masks read as "Read on Init" | RES §4.18.3.1.2.1 / §4.18.4.1 (PDF 263, 266): bit 5 = segment selector (0 → 00h, 1 → 100h). "Read on Init" exists only from System B on (Note 85). | `base.py:58` (`parse_object`), used by System 1/2/7/300 Legacy | The display shows "I" as soon as an object value lies in segment 100h. Writing stays correct because the bit is preserved (`base.py:136-137`). |
| A2 | Flag editor does not know the mask | Type 1: bit 7 = 1, no update flag (PDF 263). Type 1/2/6: no Read on Init. | `projects/object_flags.py:9`: all six flags are always editable | U (System 1) and I (System 1/2/7/300) can be changed but are silently discarded on write (`system1.py:23-26`, `base.py:242`, `system300.py:63`). |
| A3 | System 300 object entry "meaning unknown" | RES §4.18.5.2.4 (PDF 267-268): byte 0 = reserved bits 8–15, byte 1 = flags, bytes 2–5 = DPT (main/sub number, each U16). There is no size code. The length follows from the DPT main number. | `system300.py:8-9,30` | Clarifies open point 2. `parse` can derive the size from the DPT instead of setting 0. |
| A4 | `LdCtrlMaxLength` (03 0Ah) | RES §4.18.5.4.2 / §4.16/§4.17 type 6: "Relative Allocation" is mandatory (M). MP §3.31.3.4 (PDF 141). | `plan.py:72-91` does not encode the element. `engine.py:403-406,447` rejects it. | Gap, not a miscoding: System 300 programs with MaxLength are blocked (fail-closed). |

## 3. Confirmed as conforming to the standard

- System B descriptor (RES Tab. 87, PDF 271): bit layout U/T/I/W/R/C, priority 9–8, value field type 7–0 = `group_objects.py:8`, `system_b.py:69-73`.
- Type 1/2 configuration octet: T6, W4, R3, C2, priority 1–0. Type 2 bit 7 = update (`group_objects.py:8`, `object_size.py:19`).
- Type 1 bit 7 "shall be 1" and 0010h bit 6 always 1 (Note 84): `system1.py:23-26` sets 0x80 or 0xC0.
  Exception Bcu1PL: bit 7 is taken from the device. A device value of 1 conforms to the standard.
- Priority codes Low=11, High/normal=01, Alert/urgent=10 (`object_size.py:17`).
- Address table sorted ascending (RES §4.16.3.1, PDF 223): `communication_tables.py:186`.
- Reserved send association per ASAP, free entries with TSAP FEh (RES §4.17.3.4.1, PDF 247):
  `base.py:193-215`, `system1.py`/`system2.py`.
- BCU1/BCU2 load procedure of the ETS mask (0012, 0020) matches RES §4.16.3.4.1/§4.17.3.4.2:
  RunError 010Dh = 00 → length 0116h = 01 → tables → length → 010Dh = FF → restart.
  `Verify=true` replaces reading back the length.
- BCU1 RAM clearing 00CEh–00DFh (PRO §4.2.9 a, PDF 40): mask 0012 writes 206+9 and 215+9 zero bytes.
- System B unload order AP2 → AP1 → GOT → assoc. → addr. (CFG §3.5.2 step 05).
- 17B0: group responder table via PropertyWrite during Loading of the address table (CFG §3.5.2 step 09).
- `RelSegment` = 03 0Bh "Data Relative Allocation" (MP §3.31.3.4, PDF 141-142) and System B allocation rules (CFG §3.5.1.2):
  `plan.py:76-80`, existing matrix ALLOC-*.
- Object table layout BIM M112 (count byte, 2-byte RAM flag pointer, 4-byte descriptors) = RES §4.18.9.1 (E-Mode type 3): `system7.py:23`.

## 4. Decisions (user, November 15, 2026)

| No | Decision |
|---|---|
| K1 | Standard: code = bytes + 6 (21–55). If the device data differs (legacy ETS value 0), the image shows a warning. |
| K2 | Read code 00 as system priority and leave it unchanged on write. |
| K3 | Standard: bit 5 stays as in the device. ETS clears it (`CommunicationTableFormatterSystem300.cs:1788`, `PackObjectFlags(...) & -33`). |
| K4 | Reject: A memory mask builds no table for an object that needs a code > 14. |
| K5 | Like ETS: keep the device value, document as a deviation from the standard. |
| K6 | Like ETS: run the mask procedure unchanged, document as a deviation permitted by CFG §1.1. |

A1–A3 can be corrected independently. A4 is a functional gap.

## 5. Implementation (November 15, 2026)

Implemented: K1, K2, K3, K4, A1, A2. For A3, only the description is corrected. System 300 has no
size code, so there is no code change. K5 and K6 are evidenced as ETS deviations.
Tracking in the [requirements matrix](data/knx-download-requirements.json): OBJTAB-SIZE-001/002,
OBJTAB-PRIO-001, OBJTAB-SEGMENT-001/002, OBJTAB-FIXED-001 (locally verified), OBJTAB-TYPE-RESERVED-001 and
SYSB-ORDER-001 (conflict, ETS kept). Tests in `tests/specification/test_requirements.py`.

- K3: `system300.py` takes bit 5 from the device.

- K1: `object_size.py` writes codes according to Tab. 88. `system_b.py` warns about a device that still holds the ETS code 0.
- K2: `parse_object` reads 00 as system priority. The warning "priority 0 … as alarm" is removed.
- K4: `_memory_entry` rejects codes above 14 for active objects.
- A1: Memory masks (System 1, 2, 7, 300 Legacy) and System 300 no longer read bit 5 as "I".
- A2: `fixed_flags(app)` returns the flags that a mask does not take from the project. The web API reports
  `fixed_flags`, rejects changes to them (422), and the flag dialog disables them with a note.
