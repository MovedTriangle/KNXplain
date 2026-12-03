# Calimero Comparison for the Open KNXplain Points

November 9, 2026. On the user's request, the sources of `calimero-project`
were examined: core, tools, device, gui, and server. Current development
states are pinned to fixed commits. No claim covers older releases.
No Java, Gradle, or Calimero tool was run, no device was accessed, and neither
the KNXplain implementation nor protected tests were changed. Before the
research copies were created, only the virtual server PID98398/port 8473 was checked.

## Result for the Open Points

| Point | Concrete Calimero finding | Meaning for KNXplain |
| --- | --- | --- |
| PID27 data type | Core resource definition PID27/PDT24 and device initialization with eight bytes per MCB entry. | Independent implementation evidence of the eight-byte representation. |
| Ten recipe bytes | The raw property write path passes the data on unchanged. The typed string path uses a translator instead. When the eight-byte width is known, the device IOS rejects ten bytes for one element. | No evidence of a ten-to-eight conversion. That a low-level client can send bytes does not make them valid. |
| CRC convention | Augmented calculation FFFF/1021 with 16 appended zero bits. Upstream test values A→9479 and 123456789→E5CC. | Supports our already checked convention equivalence. No reason to change the device CRC path automatically. |
| CRC input range | The client usage found checks the ASDU of an extended MemoryWrite, including count, address, and data. | This service CRC is no evidence for the PID27/MCB input range. |
| MCB addressing | The device initialization found creates four zero-filled MCB elements. | No evidence of cumulative segment starts, their order, or a concrete System B resolver. |
| Changes in memory | The GUI MemoryEditor writes explicitly changed addresses one by one. | Practical pattern for raw memory editing. No evidence of a complete manufacturer parameter transaction. |
| Verification | The memory procedure separates client-side readback from the device-side `Verify` mode. The memory CLI sets both flags to false. | Consider the library and the chosen tool options separately. A successful CLI write call alone is no evidence of the content. |
| Completion | Basic restart and a reset that carries a response are implemented separately. | Supports the separation in our contract. No evidence that the configuration content is retained after a download. |
| Retransmission | The receive path acknowledges the previous sequence number again without running the normal data dispatch. | Further independent evidence for the connection-bound duplicate handling. |

## The Important Call Paths

The raw property path runs from the tools `Property.setProperty` through
`PropertyClient.setProperty(byte...)` and `RemotePropertyServiceAdapter`
to `ManagementClientImpl.writeProperty`. The last step packs the
passed bytes without a PID27-specific transformation. It checks count,
length, and, except for load/run-state control, the content of the write response.
This is not an additional independent property read.
[Client source](https://github.com/calimero-project/calimero-core/blob/eccdabc72b37203cfec66313432e750a24384178/src/io/calimero/mgmt/ManagementClientImpl.java#L819).

On the device side examined, `InterfaceObject.setProperty`
determines the known element width.
If the width per passed element differs, it reports a type conflict. For Count1/PDT_GENERIC_08, ten
bytes produce this conflict. This does not claim that Calimero fully checks all
possible element counts.
[Device source](https://github.com/calimero-project/calimero-device/blob/82325c43380408a306919bb2462c4eb60d784b45/src/main/java/io/calimero/device/ios/InterfaceObject.java#L316).

`ManagementProceduresImpl.writeMemory` splits the range into blocks and, with
`verifyWrite=true`, reads the corresponding bytes back after each block.
With `verifyByServer=true`, the device `Verify` mode is activated instead for classic memory services.
In this API the two options exclude each other.
[Procedure source](https://github.com/calimero-project/calimero-core/blob/eccdabc72b37203cfec66313432e750a24384178/src/io/calimero/mgmt/ManagementProceduresImpl.java#L644).
The CLI `Memory` found calls this method with `false,false`.
[Tool source](https://github.com/calimero-project/calimero-tools/blob/7c331b792b423a3790f67686864f63962cf5576e/src/io/calimero/tools/Memory.java#L236).

## What the Tools Actually Cover

The README and command registry name discovery, DeviceInfo, property access,
memory access, ScanDevices, monitoring, process communication, and restart.
These are useful management building blocks that do not depend on ETS.
[Tools](https://github.com/calimero-project/calimero-tools/tree/7c331b792b423a3790f67686864f63962cf5576e).

The management, device, and tool classes examined contain no complete
implementation of the Schneider manufacturer LoadProcedures.
Specifically, they lack the PID27 transformation in question, proven MCB addressing, and a complete
partial download contract. This is a limited research result,
not a claim about every fork, historical version, or external project.
The device README describes programming a custom Calimero device
**through ETS** and points to device-dependent limits. This alone is not a
manufacturer downloader for arbitrary devices.
[Device README](https://github.com/calimero-project/calimero-device/blob/82325c43380408a306919bb2462c4eb60d784b45/README.md).

The load state handler examined sets the state based on the event.
This method does not imply a check of MCB segments or their CRCs.
Therefore do not adopt the method as a conformance model for the real completion.
Likewise, the GUI list of changed bytes says nothing about
necessary allocations, load states, or dependent tables.

## Specific Caution for a Later Read-Only Comparison Measurement

In the `ManagementClientImpl.readSupportedFeatures` examined, the alternative
feature detection after a failed PID89 access can, among other things, perform a
property write to `PID_SERVICE_CONTROL`. A higher-level call started as a read
is therefore not proven to be read-only in general.
None of this was run here. A later independent comparison test
must restrict the client path actually used and all APCI sent,
like our existing ReadOnlyConnection contract.
[Concrete fallback](https://github.com/calimero-project/calimero-core/blob/eccdabc72b37203cfec66313432e750a24384178/src/io/calimero/mgmt/ManagementClientImpl.java#L1515).

## Source Quality and Verification

The productive core file `resources/properties.xml` lists PID27 with PDT24
(Generic08). The separate file `test/properties.xml` lists PDT23 (Generic07) for the same
entry. This deviation is explicitly preserved.
The test file is not used as a normative correction of the resource/KNX definition.
None of the third-party files was changed.

The five complete source archives were secured with ZIP CRC and SHA256.
The provenance record contains repository, commit date,
commit ID, and archive hash. The analysis records 17 concrete locations
with lines, file SHA256, and commit permalinks.

The CRC arithmetic we checked was evaluated separately in Python:
262 vectors, including the two upstream test values and lengths 207/3972,
match both existing independent CRC helpers.
This is **not an executed Java/Calimero test run**. The existing
CRC and lock tests also passed with 12 cases. There was no new full run.

None of the twelve P6 locks is closed by these implementation references alone.
Calimero provides concrete comparison points for codec, CRC,
verification, and transport. The manufacturer and device binding remains separate.
Knowledge: Findings and sources saved project-locally. No checked
KNXplain KaGe mapping and no global substitute graph used.
