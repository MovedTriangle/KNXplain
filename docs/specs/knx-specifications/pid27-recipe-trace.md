# PID27: Ten Recipe Bytes Traced to the Property Wire Boundary

November 9, 2026. Offline examination of the unchanged Schneider candidate
1.1.7, `M-0064_A-1841-10-47E1`, namespace 11, mask 07B0. No device query,
no SDK or manufacturer execution, and no KNXproj import. No implementation change
and no change to protected specification tests. Before the research files were created,
only the known virtual server PID98398/port 8473 was running.

## Result: No Proven XML Recipe Error

The ten InlineData bytes are valid under the examined historical XML schema.
This is separate from their use as a wire payload. A PDT_GENERIC_08 element
still requires exactly eight payload bytes. The earlier rejection of the
unresolved wire assignment stays in place. This proves neither an error in the
manufacturer recipe nor a specific ETS conversion.

| Stage | What was actually checked | Result |
| --- | --- | --- |
| Embedded manufacturer XML | Eight PID27 instructions, StartElement 1–8, Count missing in each | Ten InlineData bytes each already present in the source. |
| Historical schema copy, namespace 11 | Complete unchanged manufacturer XML checked with xmllint | Accepted. InlineData is hexBinary. Count and StartElement have default 1. |
| Schema negative control | Derived isolated control declaration with a non-hexadecimal value | Expected rejection, xmllint exit 3. |
| ETS SDK 6.4.0 documentation | WriteProp constructors, defaults, InlineData, and DeviceManagement.WriteProperty | Count denotes elements. InlineData and data are byte sequences. No concrete padding or truncation rule is documented. SDK runtime not executed. |
| Fresh full and partial compilation | All eight original values and property requests compared | Bytes unchanged, Count 1 each. No prepared replacement bytes. |
| Already bound full plan | Compared again with the original source | Also unchanged. Resource binding does not convert PID27. |
| Strict property wire check | Actually captured PDT 24 and eight-byte width | All eight ten-byte values rejected. |
| Standard simulation without model exceptions | Unchanged candidate executed normally | MCB-001 before connection, zero simulated requests, and no mutation. |

First value: `00000014003200000000`, ten bytes. A missing Count is not
recomputed from this length. The documented default 1 applies.
An integer number of eight-byte elements cannot be derived from ten bytes anyway.
No bytes are removed, added, or reordered.

### Quality of the Schema Evidence

No XSD was found in the locally available SDK and specification archives.
For the comparison, the
[historical schema copy](https://gist.github.com/christoph2/7f5c7f80080d92c02933a02d60ea9ab5)
already referenced in the discussion was saved: revision `433986f1c4e3c6547b90df063408f6c420ec999c`,
targetNamespace `http://knx.org/xml/project/11`. It is not a current KNX schema
distribution that we authenticated. The statement is limited: Exactly this complete manufacturer XML
passes the check against exactly this saved historical copy. This is no proof of KNX wire conformity.

For the separate negative control, only the unchanged
LdCtrlWriteProp declaration and its required simple AppliesTo type were copied into a
new isolated test schema. The original schema stayed unchanged.
This additional probe does not replace the full validation, which was also executed.

## New Hint from the KNX Cookbook: Historical Ten-Byte Data Area

The local original KNX file `02_03_01 Load Controls v01.00.02.pdf` describes:

- §1.4, pages 5–7: ADM1 load controls are instructions to the ETS interpreter.
  They are separate from the management services on the bus. The actual ADM1
  definition is located in the eteC SDK help.
- §2.2, page 9: ADM1_PropWrite and ADM1_PropWriteVerify can use up to ten
  bytes stored inside the load control record.
- §3, pages 10–11: The printed S19 example contains a 16-byte
  ADM1_PropCompare record. The explicitly broken-down header accounts for six
  bytes. A ten-byte data area remains after it. The S19 checksum was checked
  independently against the original text bytes.

This is a concrete indication of a historical data area with
unused remaining bytes. It is **not** a proven rule that selects the first or last eight bytes
for the Schneider LdCtrlWriteProp. The example
concerns PropCompare and not the concrete PID27 write case. The cookbook also
explicitly states that it lies outside the KNX standard
approval procedure. It is a KNX explanation, not a standalone replacement for the standard.

The working hypothesis "legacy data area with padding" is therefore better
supported. The concrete padding handling of the ETS ADM1 interpreter
remains unproven. Ten recipe bytes alone no longer suffice for the blanket
claim "manufacturer recipe defective". They equally do not suffice for
a valid ten-byte wire write to PDT_GENERIC_08.

## Where Exactly the Missing Evidence Lies

Correction after the subsequent bytecode check: The earlier inventory check
missed the nested NuGet package. The outer SDK ZIP contains
the CHM, the NuGet package, and two demo archives. The NuGet package contains four DLLs plus
documentation. They include executable SDK code, which was read here
only statically. The checked WriteProp documentation contracts
explain input fields and defaults. They do not explain the complete implementation in the ETS interpreter.
The SDK getter for InlineData delegates to `Knx.Ets.Xml.ObjectModel`. The
asynchronous property write path calls `Knx.Ets.Hawk.DeviceManagement` in
`Knx.Ets.HawkNET`. These internal assemblies are not in the SDK NuGet
package. Connection and limits: `ets-bytecode-research.md`.
Management Procedures v02.01.02, §3.25.1–3.25.2, pages 117–118, describes
Count, data source, and the property write service. This section contains
no handling of oversized legacy inline buffers.

The concrete open question is therefore the **effective payload length and
padding handling of ADM1_WriteProp for this data type and Count**.
A sufficiently concrete interpreter documentation or a proven model and telegram
comparison can settle it. The user is not asked again here for artifacts
that are already missing or for an SDK run.

The embedded application declares an empty options list and refers
through its baggages to four PNG images. In this examined declarative
product path, no such transformation rule is listed. This does not rule out
ETS-internal handling. Calimero's raw byte transfer is also
no substitute for the missing ETS recipe contract.

The synthetic offline contract explicitly uses PDT 26 and width 10 as a
model exception. It stays labeled as synthetic. It is no device property description
and no permission for a real transfer.

## Follow-Up Check of the MCB Addressing

Checked again: Configuration Procedures §3.5.1.3, page 40, covers
the separate resources AP2, AP1, group object table, address table, and association
table. Possible reserve gaps and their individual PID7 bases refer
to these resources. No automatic MCB subsegment formula
within a resource can be derived from this.

For AP1, Resources §4.20.3.3.7, page 289, names three items. These are the
separation of code and parameter sections through the MCB, the access levels,
and a device-fixed maximum number of entries. The examined passage still contains no explicit
cumulative start address formula. No resolver was changed or released.

## Reproduction and Verification

The analysis traced all eight
byte sequences through both compilations, the binding, type check, SDK members,
schema experiments, and the cookbook record. A separate follow-up records the
MCB source finding. The schema and product copies are exclusively new
research artifacts. Old archive and capture data were not overwritten.

63 targeted existing tests passed: property write lengths,
reference analysis, real profile preparation, and specification lock.
All eleven protected files with the unchanged manifest pin and the
original v5 archive were hash-checked again. No new full test run and
no conformity release. Details are in `focused-tests.xml` in the output directory.

Knowledge: The recipe and wire boundary and the new legacy data area hypothesis
are recorded project-locally. No established KNXplain KaGe assignment and no
global replacement graph. No subagents or device actions.
