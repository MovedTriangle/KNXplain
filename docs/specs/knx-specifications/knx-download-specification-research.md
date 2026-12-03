# KNX and ETS Download: Research in the Official Specifications

## Result

**Addendum to the SDK search:** The current official **ETS6 SDK 6.4.0** is
now downloaded and its CHM help is statically extracted. The earlier
note about additional SDK help that was not found describes only the
first research state. The new source is located under
`docs/specs/knx-specifications/sources/ets6-sdk-6.4.0`.

A documented division of tasks exists between the KNX device profile,
the manufacturer product description, and the ETS image generation. Missing support
in knxplain must not be called a missing manufacturer information in general.
Likewise, a missing segment CRC alone is no evidence of an
incomplete product description.

The public package **The KNX Standard v3.0.0** was downloaded through the logged-in
MyKNX browser session that the user released. Selected PDFs,
searchable text versions, PDF page counts, and file SHA-256 values are stored under `sources/`. No account data or
session keys were saved. No account preferences were changed, no
orders were placed, and no devices were written.

MyKNX labels the package as public version 3.0.0. The page refers
to a newer member version 3.0.3. The accessible offering contained
no additional manufacturer tool or eteC SDK detail help.
The statements below refer to the versions actually read.

## Evidence

| Original document | PDF pages / section | Evidence |
| --- | --- | --- |
| `02_03_01 Load Controls v01.00.02.pdf` | 4–7, §§1.1–1.4 | Profile-dependent configuration procedures, management procedures, manufacturer load controls, and ETS download images are separate levels. |
| `02_04_01 Manufacturer Tool v01.00.01.pdf` | 5–6, §§2.2–2.4 | Parameter and reference model, memory unions, and the static and dynamic part of an application. |
| `03_05_02 Management Procedures v02.01.02 AS.pdf` | 138–140, §3.31.3 | Property-based load state machine and absolute segment allocation, including memory type and checksum control. |
| `03_05_03 Configuration Procedures v02.01.01 AS.pdf` | 8 (§1.1) and 39–44 (§3.5) | Profile-dependent procedures and System B allocation, full and partial download. |
| `03_05_01 Resources v01.10.01 AS.pdf` | 39–40, §4.2.27 | Structure, control byte, and CRC of the Memory Control Table. |
| `06 Profiles v02.01.01.pdf` | Profile and feature tables, Annex A | Mask-dependent mandatory and optional management capabilities and properties. |

The two cookbook documents explain the architecture. They explicitly state
that they are not a normative part of the standard
approval procedure. Normative individual requirements are therefore derived from the
system and profile chapters, not from the cookbook alone.

## What Manufacturer Data and ETS Each Contribute

On page 4, the load control cookbook describes that the application developer
does not have to specify every step to ETS one by one. For standardized profiles, ETS already knows
standard configuration procedures. Manufacturers can extend these through
load controls with concrete data and product-specific steps.
Pages 5–6 name the instruction language ADM1. According to the document, its detailed definition
is in the **eteC SDK help file**.

Page 7 describes separate ETS components:

- The image preparation (then called **Hawk**) starts with the
  base memory image from the manufacturer data. It then takes group
  objects, group addresses, and device parameters from the ETS project into account.
- The ADM1 interpreter processes the load instructions. These can refer to the
  data of the prepared download image.

For knxplain, this means: Assembling existing raw areas and
interpreting `LoadProcedures` alone do not suffice to rebuild the
ETS image preparation. Conversely, a correctly defined load operation does not
necessarily require a plain-text description of the internal firmware meaning of each
written byte. A binding list of mandatory fields **for every product schema**
cannot be derived from these chapters alone. The XSD, MT, and
eteC detail rules remain necessary for that, including version-dependent legacy handling.

## Consequences for the Existing Captures

### Gira: Checksum Control Switched Off

§3.31.3.4 of the Management Procedures describes absolute data and code allocation.
Memory type 3 means EEPROM. Among the memory attributes, bit 7 = 0 is described as
switched-off checksum control. The cookbook also shows
an example with bit 7 = 1 for switched-on checksum control.

The explicit Gira allocation of the two bytes at 0x4BAD with
`MemType=3`, `SegFlags=0` is therefore a valid way to describe the memory. A separate
MCB CRC entry must not be demanded as a mandatory missing manufacturer datum for this reason alone.
The existing CRC-based assignment check in knxplain is
a conservative implementation decision, not a general KNX obligation.

For `ETS_Download_I/II`, the manufacturer data provide the initial bytes `01 01`.
The device was read repeatedly as `00 01`. The standard chapters evaluated here do not
explain these manufacturer-specific names. It remains to check whether the
ETS image preparation takes over these initial bytes unchanged or handles them through
legacy and profile rules. This question is separate from the internal meaning of the
bytes and from an unchanged restore of the read state.

### MCB: Byte 4 Is a Control Byte

Resources §4.2.27, PDF page 39: The eight-byte MCB entry has five parts.
Four bytes are the segment length. One byte is the **CRC Control Byte**.
Four bits are the read right and four bits are the write right. Two bytes are the CRC.
Byte 4 is therefore not fully reserved.
Bit 0 = 0 marks a protected area that is unchangeable after the download. Bit 0 = 1 allows changes by the
application after loading.
Bits 1–7 are reserved.

knxplain rejects records with reserved control bits 1–7 set (`downloads/system_b.py`). It accepts control byte 1
but marks the segment `mutable_after_load` and does not use it as a differential stamp. A
historical device CRC must not be used without review as evidence of current memory bytes.
The Gira entries checked so far contain control byte 0.
This observation proves nothing about the separate segment that is not CRC-protected.

According to §4.2.27, the device calculates the CRC at the transition Loading → Loaded.
The existing candidate MCB is therefore an offline consistency calculation. It does not
imply a general obligation to transfer a self-calculated MCB with an already
finished CRC field. This must be determined from the respective load procedure
and the meaning of `LdCtrlLoadImageProp`.

**Calculation convention open, refined on November 8, 2026:** PDF page 40 names
polynomial 1021, start value FFFF, no reflection or XorOut, and example E5CC. The direct
`crc_hqx` form with FFFF returns 29B1. The direct form with 1D0F returns E5CC.
A serial polynomial division with initial FFFF and 16 trailing zero bits also
returns E5CC. A compelling standard error therefore does not follow from this number comparison
without fixing the calculation convention. Merely appending
`00 00` to the `crc_hqx` input is a different operation and returns 0B84.
Details, sources, and checks: `docs/developer/downloads/crc-algorithm-conventions.md`. The existing
Gira FFFF read paths and the protected original matrix and test set stay
unchanged. There is no real algorithm switch and no automatic reseal.

### Table Shift and System B

Configuration Procedures §3.5.1.3, pages 39–40: System B uses relative
allocation and base addresses actually returned by the device. The concrete memory
layout can vary. According to the text, the System B described there does not support dynamic redistribution
by shrinking one table in favor of
another. No corresponding statement about Gira mask 0705 can be
derived from this.

The same document describes **mask 5705** on page 66. With Dynamic Table
Management enabled, the tool can change the position of the association table.
This is evidence of the ETS and profile-dependent mechanism,
**not direct evidence of equality for mask 0705**. The current version
lists §3.4 directly after §3.1 in the S-mode table of contents. The earlier
legacy subsections §3.2/§3.3 are not included there. For the Gira case,
the matching legacy, MT, and eteC definition and the existing
product description must be evaluated together.

## Next Targeted Work

1. Specify the ETS base image generation from manufacturer data and mask, effective references,
   communication objects, and links separately from the restore of read bytes.
   Replace unknown raw data with manufacturer defaults.
2. For 0705, check product load instructions against the matching ADM1, MT, and profile definition.
   Do not treat the explicitly CRC-free allocation as a manufacturer gap in general.
   Derive no layout release from the absence of a CRC alone.
3. Rebuild the System B standard procedures and `MergedProcedure`, including full
   versus partial allocation and the choice of table format.
4. For the remaining MT and eteC rules, an accessible official
   detail help is possibly required. No purchase, membership application, or support contact
   was triggered. Real write attempts stay unreleased.

Knowledge: Sources and conclusions saved project-locally. No global
KaGe entry for the unregistered project.

## eteC Versus ETS SDK: Checked Relation

`03_01_01 Architecture v03.00.02 AS.pdf`, page 24, §8.2, explains eteC as
**eTool Environment – Component Architecture**, a DCOM component framework
below ETS. Page 25 names Falcon and Eagle as components. The
official glossary `03_01_02 Glossary v01.05.03 AS.pdf`, page 9, likewise distinguishes
eteC components and APIs from the engineering tool software ETS.
The old reference to an eteC SDK help is therefore not an OCR or parsing error.

For today's research, the ETS SDK is still the right concrete source:
The package linked from the official [release page](https://support.knx.org/hc/en-us/articles/31860110892690-ETS6-SDK-v6-4-0)
contains `ETS6 SDK.chm`, the NuGet package
`Knx.Ets.Sdk.6.4.8658.nupkg`, and two demo archives. Only the documentation was
extracted and read. No DLL, demo, or manufacturer component was executed.
The official [documentation article](https://support.knx.org/hc/en-us/articles/7588568212626-Documentation-Demos)
shows the CHM format.

The current help links both terms explicitly: The class
`Knx.Ets.Sdk.MasterData.HawkConfigurationData` describes eteC Hawk
configuration data and provides `ConfigurationDataXml`. This proves the
link in content. It does not prove full identity of all old and new
SDK interfaces. Searching for a separate current installation named
"eteC SDK" is therefore not a useful required intermediate stop.

Concrete SDK source references that are now available for further work:

- `DownloadPluginBase.CreateStandardImage`: returns load instructions and
  image segments of the standard download image. The documented method requires
  an initialized device and download plug-in context. It was not
  called here. A standalone platform-independent image generator
  is therefore not automatically available.
- `Knx.Ets.Sdk.LoadControls`: contains ADM1 load instructions. In particular,
  **`LoadImageProp` reads a device property into the image data**. It is
  not a property write command. This narrows down the meaning of the final
  `LdCtrlLoadImageProp` of the MCB in our product files considerably.
  The existing offline candidate MCB must not be confused with a CRC property that
  must generally be transferred.
- `ApplicationProgram.PreEts4Style`: according to the help, it also influences the
  image generation. For inactive parameters, the background image is used.
  This explicitly documented legacy rule must be applied to the Gira description
  with `PreEts4Style=true`. This comes before download values are derived for hidden or
  inactive fields from read values or UI visibility alone.
- `ApplicationOptions.DownloadInactiveParameters` and
  `DownloadInvisibleParameters`: control the contributions of such parameters to the image.
- `IReconstructionHelper.StdSpecifyNextImageRead` and `StdReconstructDevice`:
  documented standard helpers for readout and reconstruction. Their existence
  does not prove full support for every product.

The API descriptions exist both in the extracted HTML pages of the CHM and
in `Knx.Ets.Sdk.xml` in the NuGet package. The SDK download and extracted
files are listed with SHA-256 in `provenance.json`. The terms
eteC and ETS SDK will be distinguished historically from now on. The current ETS6
SDK help is still used actively as a source for the rules we are looking for.
