# PID27: Check Count and Data Length Before a Transfer

November 8, 2026. The user made the direct write interpretation more concrete.
Ten InlineData bytes do not form a valid element for PID27/PDT_GENERIC_08.
Count is evaluated separately and is not derived from the data length.
The inconsistency implies neither a normative truncation rule nor evidence of an
actual ETS-internal transformation.

## Checked Sources and Rule

- Local KNX source `docs/specs/knx-specifications/sources/03_05_01 Resources v01.10.01 AS.txt`,
  §4.2.27, PDF page 39/from line 1679: PID_MCB_TABLE is PDT_GENERIC_08[].
  One element has 8 bytes in total. These are 4 bytes of length, 1 byte of CRC
  control, 1 byte of access rights and 2 bytes of CRC.
- Local official SDK 6.4 documentation `Knx.Ets.Sdk.xml`, member
  `M:Knx.Ets.Sdk.LoadControls.WriteProp.#ctor(System.Byte,System.Byte,System.Boolean,System.Byte[])`:
  The constructor without explicit start and count arguments initializes both
  with 1. The existing recipe compiler likewise sets missing XML attributes to 1.
  This work did not obtain the complete original XSD named by the user as a new
  official source. The text provided and the SDK source that is already local
  are kept apart from an independently checked original schema.
- In addition, the source code of the independent KNX stack supports the sizes of
  [PDT_GENERIC_08 and PDT_CONTROL](https://knx.readthedocs.io/en/latest/property_8h_source.html).
  This is implementation source code, not an additional KNX norm release.

For the unchanged Schneider recipe, the concrete finding is:

| Field | Value |
| --- | --- |
| PID | 27 |
| PDT | 24 / PDT_GENERIC_08 |
| Count | 1, the default for a missing attribute |
| Expected | 8 bytes |
| InlineData | `00 00 00 14 00 32 00 00 00 00` |
| Actual | 10 bytes |
| Decision | Reject direct writing |

Count 2 requires 16 bytes, count 3 accordingly 24 bytes. The code neither
computes a count nor assumes, truncates or pads a header or padding.
The other PDT_CONTROL allows ten write bytes for one read byte. This direction
dependence does not change the eight-byte size of PDT_GENERIC_08.

## Implementation

`PropertyDescription.write_width` and `validate_write_data` check the declared
element size and count. Errors contain PID, PDT, count, element size and
expected/actual length as `PropertyDataLengthError`. The checker produces no
transfer bytes. It grants no rights and no execution release.

The P6 offline report applies the eight-byte rule to the PID27 source. For
**all eight recipe values**, it reports the same rejection: count 1, expected 8,
present 10. `prepared_write_bytes` stays `None` for each value, as does the
global PID27 preparation.

The existing normal Schneider pre-lock and the real adapter lock before opening
a connection remain in place. Historical, explicitly synthetic ten-byte model
fixtures are not reinterpreted as a real PID27 representation and are not
changed. No protected test, manifest, checker or pin was changed.
The existing codec and workflow check stays unchanged. The new explicit source
length check supplements the P6 report independently of it.

The direct specification question is therefore answered: **count 1, invalid data
length, no usable bytes selected from it.** Two items are still open. One is a
consistent, authorized manufacturer recipe. The other is a documented
device-specific ETS preparation result. An unknown transformation is no longer treated as an assumed
explanation or as existing evidence.

## Verification and Limits

New independent vectors cover these cases. Ten bytes against count 1/2/3.
Correct 8/16/24 byte cases. Data that is too short or too long. Invalid count
values. PDT_CONTROL direction sizes. All eight original recipe values.
Rejection before the channel factory. With the previous P6 check and integrity guard 42,
all passed. Finally, **1264 tests passed**, no errors or skips, one known
Starlette/httpx notice, 134.40 s. The source audit is valid with
this actual run, 57 registered cases
green. The existing 6 blockers and 1 source conflict are unchanged. The
protected manifest pin and the original v5 archive hash are still identical.

Before any file changes, the server process was checked. Only the own virtual
test server on 8473 was running. No restart and no real device or bus action.
All other P6 gates stay open, in particular CRC, hardware binding, path and
completion.

Knowledge: user decision, checked source limits and implementation documented
project-locally. No global KaGe mapping was assumed as a substitute.
