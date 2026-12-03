# Communication Tables According to ETS6

How ETS6 builds the group address table, association table and group object table per mask.
Source: ETS6

## 1. Mask-Neutral Model

### Entries

| Class | Fields | Source |
| --- | --- | --- |
| `GroupObjectTableEntry` | `Active`, `CommunicationEnabled`, `ReadEnabled`, `WriteEnabled`, `TransmitEnabled`, `UpdateEnabled`, `ReadOnInitEnabled`, `Priority`, `ObjectSize?`, `DatapointType`, `DatapointSubType`, `SecurityFlags` | `Knx.Ets.Hawk/GroupObjectTableEntry.cs` |
| `GroupAddressTableEntry` | `Address` (ushort), `IsPlGroupResponder`, RF multi data, comparison only via `Address` | `Knx.Ets.Hawk/GroupAddressTableEntry.cs:176` |
| `GroupAssociationTableEntry` | `GroupAddressIndex` (0-based), `GroupObjectIndex`, `IsSendingAssociation`, `IsUnusedAssociation` | `Knx.Ets.Hawk/GroupAssociationTableEntry.cs` |
| `GroupCommunicationPartProperties` | `DynamicManagement`, `NominalAddressTableMaxGroupAddressEntries`, `NominalAssociationTableAddress`, `NominalAssociationTableMaxEntries`, `GroupObjectTableAddress` | `Knx.Ets.HawkNET.dll/Knx.Ets.Hawk.DataProvider/GroupCommunicationPartProperties.cs` |

`GroupCommunicationPartProperties` always comes from the application program
(`GetApplicationProgramData(0)`), not from the mask
(`CommunicationTableFormatterSystem1.cs:1675`).

### Object List from the Project

`ProjectData.GetDeviceGroupCommunicationPart()` (`ProjectData.cs:13354`):

1. For each `ComObject` of the application, in application order, an
   inactive entry is created with the default flags of the object
   (`ProjectData.cs:13447`).
2. The list index is the object number. Gaps are filled with
   `{Active=false, CommunicationEnabled=false, Size1Bit}`
   (`ProjectData.cs:13436`, `:13749`). `Priority` keeps the enum default
   `Low` (`ComObjectPriority.cs`), so `PackObjectFlags` writes code 3. An already occupied number is replaced
   (`ProjectData.cs:13716`).
3. For each active `ComObjectInstance` of the device, the entry
   `list[Number]` is set active. Flags, priority and size come from the
   instance (`ProjectData.cs:13506` to `:13611`). If needed, the list is also padded
   here (`ProjectData.cs:13590`).
4. Connections become `{GroupAddress, Sending=connector.Send,
   Acknowledge=connector.Acknowledge}` (`ProjectData.cs:1544` to `:1548`).

The list thus extends to the highest object number of the application,
including inactive objects. Index 0 is a filler object. This holds for an
application without an object 0.

### Adoption in `CommunicationTables.LoadProjectData`

`CommunicationTables.cs:989`:

| Step | Rule | Source |
| --- | --- | --- |
| Object | Copy fields 1:1, index = previous list length | `:2267`, `:2705`, `:1066` |
| Associations | Only for `Active` objects with connections, in project order | `:2716`, `:2709`, `:1371` |
| Group address | `FindOrAddGroupAddress(GA, Acknowledge)`: Deduplication via `Address`, `Acknowledge` sets `IsPlGroupResponder` by OR | `:2693`, `:2806` to `:2890` |
| Association | `{GroupObjectIndex=object index, GroupAddressIndex=index, IsSendingAssociation=Send}` | `:1198` |
| Reset | With `resetCommunicationEnabledIfNoAssociation` → `CommunicationEnabled=false` for each inactive object and for each active object without an association | `:2716`, `:1857`, `:2709`, `:2356`, `:2397` |
| EIB Easy | `EibEasyStyleGrpComm` → `CommunicationEnabled=true` for each object | `:2328`, `:1112` |

`EibEasyStyleGrpComm` applies in this case: The application option
`EasyCtrlModeModeStyleEmptyGroupComTables` is set and no object is active
(`CommunicationTables.cs:2727`).

### `resetCommunicationEnabledIfNoAssociation`

Decision in `CreateImageTasks/ApplyGroupCommunicationTablesTask.cs`:

| Situation | Value | Source |
| --- | --- | --- |
| Default | `true` | `:433` |
| Application without ex-factory image | `true` | `:359`, `:342` |
| Ex-factory image without segment of the group object table | `true` | `:441` |
| Ex-factory image contains the group object table | `false` | `:441`, `:394` |

Two conditions identify a segment as the group object table.
It starts in the `StandardMemory` at `GroupObjectTableAddress`. Or it
matches the location of the mask resource `GroupObjectTable` (`:526`, `:533`, `:546`). The ex-factory image
comes from the application program (`CreateImageContext.cs:499`,
`DataFacade.cs:7186`).

In plain words: If the manufacturer does not deliver the object table preassigned, ETS
clears the communication flag of each object without a group address. This matches the
1.1.7 readout (communication flag set exactly on linked objects).

### Sorting and Order

| Function | Rule | Source |
| --- | --- | --- |
| `SortGroupAddressTable` | Addresses ascending (ushort), association indexes are converted | `CommunicationTables.cs:3024`, `:3114` |
| `SortAssociationTable` | 1. sending associations first, 2. `GroupObjectIndex` ascending, 3. `GroupAddressIndex` ascending | `CommunicationTables.cs:3272` to `:3400` |
| `MoveSendingAssociationsToReservedSlots` | see below | `CommunicationTables.cs:3416` |

`MoveSendingAssociationsToReservedSlots` (BCU1/BCU2 only):

1. For each object `i`, a placeholder is created:
   `{GroupAddressIndex=254, GroupObjectIndex=i, IsUnused=true}` (`:3725`).
2. The sending association of an object replaces placeholder `i` (`:3670`).
   A second sending association produces an error log, stops sending
   and is appended (`:3622`, `:3635`).
3. Non-sending associations are appended (`:3643`).
4. Free placeholders are filled with appended associations whose
   group address does not occur in any reserved slot (`:3735` to `:3780`).
5. Remaining placeholders stay and are written as `0xFE`.

### `PackObjectFlags`

`CommunicationTableFormatter.cs:1441`. Applies to all families.

| Bit | Value | Meaning | Source |
| --- | --- | --- | --- |
| 7 | `0x80` | Update | `:1533` |
| 6 | `0x40` | Transmit | `:1515` |
| 5 | `0x20` | ReadOnInit | `:1570` |
| 4 | `0x10` | Write | `:1507` |
| 3 | `0x08` | Read | `:1503` |
| 2 | `0x04` | Communication | `:1589` |
| 1..0 | Priority | see below | `:1557` |

| `ComObjectPriority` | Code | Source |
| --- | --- | --- |
| `High` (normal) | 1 | `:1559`, `:1474` |
| `Alert` (urgent) | 2 | `:1562`, `:1601` |
| `Low` | 3 | `:1564`, `:1609` |
| Other value | 0 | `:1593` |

`UnpackObjectFlags` reads code 0 as `Alert` with a warning (`:1674`, `:1708`).
knxplain deviates and reads code 0 as system priority according to KNX (decision K2).
The `Active` field does not enter the flags.

Bit 5 is "Read on Init" only on System B. On System 1, 2, 7 and 300 Legacy, it is
the segment selector according to KNX, and on System 300 the memory segment selection. knxplain
does not read it as a flag there, and the flag editor locks these flags
([audit report](../../specs/knx-specifications/knx-mask-flag-specification-audit.md), A1/A2).

### `GetObjectSizeCode`

`CommunicationTableFormatter.cs:1750`, table `:6667`.

| Codes | Sizes |
| --- | --- |
| 0..6 | 1..7 bit |
| 7..14 | 1, 2, 3, 4, 6, 8, 10, 14 byte |
| 15..20 | 5, 7, 9, 11, 12, 13 byte |
| 56 | only 50 byte |

Special cases: `ObjectSize` missing → 0 (`:1775`, `:1800`). `LegacyVarData` → 15
(`:1877`, `:1864`). All other sizes, including 15 to 49 byte, → 0 (`:1894`):
after the test `>= Size15Bytes` (`:1847`) follows the test `>= Size50Bytes`
(`:1870`, IL `IL_01b5`, `IL_025f`). This is presumably an ETS bug, but devices
programmed by ETS carry these bytes. The reverse direction allows codes up to
56 (`:2242`).

knxplain follows KNX Resources Tab. 88 here (decision K1): 15 to 248 byte →
byte + 6, 252 byte → 255. If a System B device still holds the
ETS code 0 for such an object, the image receives a warning. Memory masks (System 1, 2,
300 Legacy) know only the codes 0 to 14 and reject larger codes (K4).

### Active Rule

When reading, an object counts as active when its communication flag is set.
An association with a valid address index that points to the object also makes it active
(`CommunicationTableFormatter.cs:3348`, predicate `:128` to `:160`). When writing,
`Active` comes from the project.

### Flavour Numbers

`DeviceProfileInformation.cs:2703`, `:2743`, `:4704` to `:4714`, `:4916` to `:4928`:

| Group object table | No. | Association table | No. |
| --- | --- | --- | --- |
| `GroupObjectTable_Bcu10` | 1 | `AssociationTable_Bcu1` | 1 (default) |
| `GroupObjectTable_Bcu11` | 2 (default) | `AssociationTable_Bcu2` | 2 |
| `GroupObjectTable_Bcu1PL` | 3 | `AssociationTable_M112` | 3 |
| `GroupObjectTable_Bcu2` | 4 | `AssociationTable_SystemB` | 4 |
| `GroupObjectTable_M112` | 5 | `AssociationTable_SystemBSmall` | 5 |
| `GroupObjectTable_SystemB` | 6 | `AssociationTable_SystemBBig` | 6 |
| `GroupObjectTable_System300` | 7 | | |

When writing, only the System1 formatter evaluates the flavour. All
other formatters use fixed formats.

## 2. Formats per Formatter

All multibyte values are big endian (`Extensions.cs:95`, `SetWord` writes
the high byte first and sets the mask).

### System1 (BCU1, masks 0010 to 0013, 1011 to 1013)

`CommunicationTableFormatterSystem1.cs:1073`.

**Group address table**, fixed from `0x116` (278):

| Offset | Content | Source |
| --- | --- | --- |
| `0x116` | `1 + number of addresses` | `:1737` |
| `0x117` to `0x118` | own individual address, not written | **Assumption** |
| `0x119 + 2i` | Group address with all 16 bits. Only for flavour `Bcu1PL`: `& 0x7FFF`, with `IsPlGroupResponder` `\| 0x8000` | `:1650` to `:1655`, `:1223`, `:1590`, `:1548`, `:1370` |

**Association table** at `num4`:

| Case | Address | Source |
| --- | --- | --- |
| `DynamicManagement` | `0x116 + 3 + 2·number of addresses` | `:1733` |
| otherwise | `NominalAssociationTableAddress` | `:1703` |
| Address 0 | `InconsistentProductDataException` | `:1501`, `:1574` |

- Pointer: byte `0x111` (273) = low byte of the address (`:1379`).
- Byte 0: number of entries (`:1745`).
- Entry `i` (2 byte): `GroupAddressIndex + 1`, or `0xFE` for an invalid
  index, followed by `GroupObjectIndex` (`:1750`, `:1328`).
- Before writing: `SortGroupAddressTable`, then
  `MoveSendingAssociationsToReservedSlots` (`:1320`, `:1308`).

**Group object table** at `GroupObjectTableAddress` from the application
(`:1722`). Address 0 raises `InconsistentProductDataException` (`:1402`).

| Offset | Content | Source |
| --- | --- | --- |
| `+0` | Number of objects (list length). If the byte is preassigned in the image (mask set) and differs, ETS warns and leaves it | `:1559`, `:1202`, `:1136`, `:1362` |
| `+1` | RAM flag pointer, only mask set | `:1178` |
| `+2 + 3n` | Value pointer, only mask set | `:1254`, `:1431` |
| `+3 + 3n` | `(old & b3) \| ((Pack & ~b3) \| b)` | `:1729`, `:1258` |
| `+4 + 3n` | `(old & 0xC0) \| size code` only with `Active` | `:1247`, `:1304` |

Inactive objects: The configuration byte is written, the type byte stays.

`b` and `b3` per flavour (`:1343`, `:1419`, `:1347` to `:1358`):

| Flavour | `b` (set) | `b3` (preserved) | PL bit | Source |
| --- | --- | --- | --- | --- |
| `Bcu10` (1) | `0xC0` | `0x20` | no | `:1755` |
| `Bcu11` (2) | `0x80` | `0x20` | no | `:1782` |
| `Bcu1PL` (3) | `0x00` | `0xA0` | yes | `:1194`, `:1170`, `:1231` |
| `Bcu2` (4) | `0x00` | `0x20` | no | `:1763`, `:1457` |
| other | `0x80` | `0x20` | no | `:1767` |

**Capacity** (error: `TableOverflowException(TooManyGroupAddresses)`):

| Case | Condition | Source |
| --- | --- | --- |
| dynamic | `3+2·GA + 1+2·Z ≤ 3+2·MaxGA + 1+2·MaxZ` | `:1578` |
| static | `3+2·GA ≤ 3+2·MaxGA` and `1+2·Z ≤ 1+2·MaxZ` | `:1387`, `:1526` |

Only with static management are `0x119` with `2·MaxGA` bytes and the
association table with `1+2·MaxZ` bytes set invalid (`:1528`, `:1671`).
The tables written afterward set their mask again. Only the bytes behind the new tables
therefore stay invalid. ETS does not load them. With
dynamic management and `NominalAssociationTableAddress > 0x119`, the
area from `0x119` to the nominal end `Nominal…Address + 1+2·MaxZ` is set
invalid (`:1583`, `:1621`). Both tables then lie one behind the other from `0x116`.
The bytes behind the association table stay invalid up to the nominal end.
knxplain sets the write mask 0 for these bytes. If the segment at
`0x116` is missing, `InconsistentProductDataException` follows (`:1272`).

### System2 (BCU2, masks 0020, 0021, 0025)

`CommunicationTableFormatterSystem2.cs:1353`. The formats match System1
without the PL bit.

| Topic | Rule | Source |
| --- | --- | --- |
| Sorting | `SortGroupAddressTable`, `MoveSendingAssociationsToReservedSlots` except with `EibEasyStyleGrpComm` | `:1754`, `:1436`, `:1621` |
| Addresses | `0x116` = `1+number`, `0x119+2i` = address unchanged | `:2126`, `:1853` |
| Associations | like System1, invalid index → `0xFE` | `:2151`, `:2160`, `:1500` |
| Pointer `0x111` | Low byte of the actual address. Condition: `256 ≤ NominalAssociationTableAddress ≤ 511` | `:1493`, `:1888`, `:2130` |
| Object byte `+3+3n` | `(old & 0x20) \| (Pack & ~0x20)` | `:2177`, `:2052` |
| Type byte | like System1, only with `Active` | `:1425`, `:1458` |
| Value pointer mask | set, unless the application is in `WorkaroundsForSpecialProducts.DoNotMakeGroupObjectTablePointersVisible` | `:1571`, `:1414`, `:1625` |
| Limits | associations ≤ 255, addresses ≤ 254 | `:1533`, `:1923` |
| static | addresses ≤ `MaxGA`, associations ≤ `MaxZ` | `:1916`, `:1690` |

Dynamic management (`:1781`):

- Association table = `0x116 + 3+2·GA + CRC`. `CRC` = 1 if
  `SegmentsHaveInlineCRC` and `AbsSegment(LsmIdx 1).SegFlags & 0x80`
  (`:1482`, `:1448`, `:1941`).
- Remaining space = old end (`Nominal…Address + 1+2·MaxZ`) − new address. It
  must be at least `1+2·Z`, otherwise an error is raised (`:1522`, `:1581`, `:2001`,
  `:1589`, `:1952`).
- Load controls: `AbsSegment LsmIdx 1`.Size = `3+2·GA (+1)`,
  `AbsSegment LsmIdx 2` address/size, `TaskSegment LsmIdx 2`.Address
  (`:1540`, `:1719`, `:1593`, `:2076`). With separate segments, a
  segment from `0x116` is merged (`:1777`).

### System7 (BIM M112, masks 0700, 0701, 0705, 2705, 5705)

`CommunicationTableFormatterSystem7.cs:1545`.

| Topic | Rule | Source |
| --- | --- | --- |
| Sorting | `SortGroupAddressTable`, `SortAssociationTable`, no reserved slots | `:2034`, `:2105` |
| Addresses | fixed `0x4000` = `1+number`, `0x4003+2i` = address | `:1590`, `:2172`, `:1657` |
| Associations | `NominalAssociationTableAddress`, byte 0 number, entry `GA index+1`, object index, no `0xFE` replacement | `:1953`, `:2178`, `:2018`, `:1941` |
| Object table | `GroupObjectTableAddress`, `+0` number, `+1`/`+2` only mask | `:2130`, `:1786`, `:1902`, `:1740` |
| Entry | 4 byte from `+3`: `+0`/`+1` only mask, `+2` configuration, `+3` type | `:1762`, `:1971`, `:2096`, `:1615` |
| active | `+2 = (old & 0x20) \| (Pack & ~0x20)`, `+3 = (old & 0xC0) \| size code` | `:2064`, `:1630`, `:2117` |
| inactive | only bit 2: `+2 = (old & ~0x04) \| (Pack & 0x04)` | `:1710`, `:2022` |
| Limits | addresses ≤ 254, associations ≤ 255, static `MaxGA`, `MaxZ` | `:1604`, `:2003`, `:1744`, `:1863` |

**Assumption:** `+0`/`+1` of the entry are the 16-bit value pointer, header `+1`/`+2`
the RAM flag pointer.

Dynamic management like System2 with base `0x4000` and without CRC
(`:1721`, `:1693`, `:1894`). `AbsSegment LsmIdx 1/2` and
`TaskSegment LsmIdx 2` are adjusted (`:1877`, `:1883`, `:1910`, `:2142`).

### System300 (mask 0300, variant with `AddressTable_SystemB`)

`CommunicationTableFormatterSystem300.cs:1221`. Tables are properties
(`ResourceLocation.PropertyByObjType(object type, occurrence 0, PID)`).

| Table | Location | Element | Source |
| --- | --- | --- | --- |
| Addresses | OT 1, PID 23 | 2 byte address | `:1430`, `:1287` |
| Associations | OT 2, PID 23 | 2 byte (`GA index+1`, object index), or 4 byte (each a word) with `Has4ByteAssociationTableEntries` | `:1461`, `:1559`, `:1664`, `:1620`, `:1650`, `:1279` |
| Objects | OT 9, PID 51 | 6 byte per object 1..n | `:1752`, `:1975`, `:1438` |

- Sorting: `SortGroupAddressTable`, `SortAssociationTable` (`:1600`,
  `:1317`).
- Limits: `2·GA ≤ 2·MaxGA` (`:1791`), `element size·Z ≤ element size·MaxZ`
  (`:1691`).
- List index 0 is skipped. Element `k` (0-based) = object `k+1`
  (`:1641`, `:1503`, `:1975`).
- Object entry: byte 1 = `Pack & ~0x20` without preserving old bits (`:1786`,
  `:1740`). All objects, including inactive ones. knxplain takes bit 5 (according to KNX the
  memory segment selection of the device) from the device (decision K3).
- Bytes 0, 2 to 5 are not written. Only with
  `PartialLoadParameters` are unmasked bytes set to 0 (`:1465`,
  `:1567`, `:1381`, `:1338`, `:1592`, `:1778`, `:1394`).
- `WriteProp` load controls: `Count` = number of elements. They are removed
  if the table is empty (OT 1 `:1390`/`:1555`, OT 2 `:1334`/`:1608`,
  OT 9 PID 51 `:1646`/`:1476`). OT 9 PID 52 stays only with
  `PartialLoadParameters` (`:1729`, `:1480`, `:1712`, `:1450`).

### System300Legacy (mask 0300 with `Ets3SystemPlugin`)

`CommunicationTableFormatterSystem300Legacy.cs:24`. Memory format like
System2:

| Topic | Rule | Source |
| --- | --- | --- |
| Addresses | `AbsSegment LsmIdx 1`.Address, otherwise `0x116`, `+0` = `1+number`, `+3+2i` address | `:498`, `:224`, `:504`, `:314` |
| Associations | `AbsSegment LsmIdx 2`.Address, otherwise `NominalAssociationTableAddress`, like System1 with `0xFE` | `:501`, `:84`, `:508`, `:517`, `:153` |
| Objects | 3-byte entries like System2, configuration `(old & 0x20) \| (Pack & ~0x20)`, type only with `Active` | `:263`, `:286`, `:202`, `:53` |
| Sorting | `SortGroupAddressTable`, `SortAssociationTable` | `:438`, `:294` |
| Limits | `GA ≤ MaxGA`, `Z ≤ MaxZ` | `:185`, `:427` |

### SystemB (masks 07B0, 17B0, 27B0, 57B0)

`CommunicationTableFormatterSystemB.cs:1163`. Tables lie in the relative
memory of interface objects 1, 2 and 3 (`ResourceLocation.RelativeMemoryByObjIdx`).

| Table | Header | Element | Source |
| --- | --- | --- | --- |
| Addresses (obj 1) | Word number | Word address from `+2` | `:1805`, `:1483`, `:1703` |
| Associations (obj 2) | Word number | 2 byte (`GA index+1`, object index), or 4 byte (words) with `Has4ByteAssociationTableEntries` | `:1511`, `:1678`, `:1754`, `:1398`, `:1383`, `:1801`, `:1322` |
| Objects (obj 3) | Word `list length − 1` | 2 byte from `+2+2·(n−1)` for object `n ≥ 1` | `:1530`, `:1855`, `:1664`, `:1238` |

Object descriptor:

| Byte | Active | Inactive | Source |
| --- | --- | --- | --- |
| 0 (high) | `PackObjectFlags` complete | `(old & ~0x04) \| (Pack & 0x04)` | `:1788`, `:1649`, `:1780`, `:1613` |
| 1 (low) | Size code | only marked as valid | `:1379`, `:1406` |

- Sorting: `SortGroupAddressTable`, `SortAssociationTable` (`:1475`,
  `:1487`).
- Limits: `2+2·GA ≤ 2+2·MaxGA` (`:1293`), `2+E·Z ≤ 2+E·MaxZ` (`:1715`).
- Sizes set `RelSegment LsmIdx 1/2/3`.Size and `WriteRelMem ObjIdx
  1/2/3`.Size (`:1813`, `:1334`, `:1818`, `:1249`, `:1834`, `:1222`, `:1839`,
  `:1574`, `:1860`, `:1471`, `:1865`, `:1338`).
- PL responder: If the resource `GroupAcknowledgeTable` exists, a
  bit field with `⌈GA/8⌉` byte is created. Bit `j` of byte `i` = `IsPlGroupResponder` of the
  address `8i+j` (`:1683`, `:1515`, `:1410`, `:1461`, `:1793`). The matching
  `WriteProp` control receives `Count` or is removed at 0 (`:1368`,
  `:1633`).

The implementation is described in [Implementation in knxplain](#implementation-in-knxplain).

### Router (masks 09xx, 1900, 2920)

`CommunicationTableFormatterRouter.cs:132`. Only with a coupler address
(`IA & 0xFF == 0`) or a segment coupler and an existing `RoutingTable`
(`:281`, `:239`, `:321`). A parameter at `GroupFilterTableUse` with value 0
prevents writing (`:179`). If the resource `GroupFilterTableUse`
or its parameter is missing, ETS writes the filter table anyway (`:214` to
`:219`, `:161` to `:163`). The filter table is a bit field, bit `GA % 8` in byte
`GA / 8` (`CommunicationTables.cs:1677`). It is written to
`GroupFilterTable` with at most its length (`:295`). With
`ClearLCFilterTable`, zero runs are masked out (`:312`, `:247`).
knxplain: The coupler image takes the group addresses of all links of the devices
under the coupler address. The write mask of the `LdCtrlWriteMem` in `LcFilter` omits
the zero bytes after `ClearLCFilterTable` (`downloads/resources.py`).

## 3. Selection of the Formatter

`CommunicationTableFormatter.GetFormatter` (`CommunicationTableFormatter.cs:1245`),
called from `ApplyGroupCommunicationTablesTask.cs:608`:

| Condition | Formatter | Source |
| --- | --- | --- |
| `MaskVersion & 0x0F00 == 0x0900` | Router | `:1357`, `:1345` |
| `ManagementModel` `Bcu1` | System1 | `:1336`, `:1418` |
| `Bcu2` | System2 | `:1332`, `:1425` |
| `BimM112` | System7 | `:1338`, `:1410` |
| `SystemB` | SystemB | `:1328`, `:1278` |
| `PropertyBased` with a specific `Ets3SystemPlugin` GUID | System300Legacy | `:1403`, `:1389` |
| `PropertyBased` otherwise | System300 | `:1310` |
| otherwise | none | `:1421` |

After that, `Apply` calls `ApplyCore` in turn, with security
`ApplyDataSecurity`, where applicable `ApplySecurityProxy` and with RF multi
`ApplyRfMulti` (`CommunicationTableFormatter.cs:1138` to `:1233`).

Mapping of the knxplain masks:

| Mask | Formatter |
| --- | --- |
| 0010 | System1, flavour `Bcu10` |
| 0011, 0012, 0013 | System1, `Bcu11` |
| 1011, 1012, 1013 | System1, `Bcu1PL` |
| 0020, 0021, 0025 | System2 |
| 0700, 0701, 0705, 2705, 5705 | System7 |
| 07B0, 17B0, 27B0, 57B0 | SystemB |
| 0300 with `Ets3SystemPlugin` `{2C37063B-…}` | System300Legacy (**assumption**: GUID encrypted) |
| 0300 with `GroupObjectTable_System300` | System300 |
| 0900, 0910 to 091A, 1900, 2920 | Router |

The table location of the mask resources is not read for System1, System2 and System7.
The addresses `0x116`, `0x111` and `0x4000` are hard coded.

## 4. Load Procedure

`CreateImageTasks/BasicLoadProcedureTask.cs:1209` to `:1216`, controlled by
`LoadProcedureStyle` of the application:

| Style | Procedure | Source |
| --- | --- | --- |
| `DefaultProcedure` | Mask procedure `GetLoadProcedure(options, hasApp2, access)` | `:1216`, `:802`, `:936` |
| `ProductProcedure` | Application procedure(s) 0 and the optional procedure 1 | `:1214`, `:878`, `:838` |
| `MergedProcedure` | Mask procedure, each `LdCtrlMerge` is replaced by application parts with the same `MergeId` | `:1212`, `:921`, `:1061` to `:1071` |

The formatters write only into the image and adjust existing
load controls (section 2). System1 and System300Legacy do not change any load
control. System300Legacy reads `AbsSegment LsmIdx 1/2` only as the location of the
tables (`CommunicationTableFormatterSystem300Legacy.cs:491`, `:495`).
System2 and System7 change `AbsSegment LsmIdx 1/2` and `TaskSegment LsmIdx 2`. SystemB changes `RelSegment`/`WriteRelMem` 1 to 3.
System300 changes `WriteProp` OT 1/2/9. **Assumption:** The write commands
arise in later steps from the image segments.

## Implementation in knxplain

`configuration/communication_tables.py` builds the mask-neutral model
(section 1). `configuration/table_formats/` contains one class per formatter from
section 2, `formatter_for(app)` selects it according to section 3.
Router is not in `formatter_for`: The coupler image has its own branch in
`configuration/image.py` (`table_formats/router.py`).
knxplain does not select System300Legacy by the `Ets3SystemPlugin` GUID but by the flavours of the
mask resources: `GroupObjectTable_Bcu2` present and `GroupObjectTable_System300` not present.
`configuration/tables.py:apply_table_configuration` reads the readout
tables with the formatter, takes over flags, links and activation of the
project and writes the result into the offline image:

| Format | Source and target in the image |
| --- | --- |
| SystemB | Properties of objects 1 to 3, relative segments can grow. Object `n` is element `n−1` after the count word (object numbers from 1). |
| System300 | Element data without count of OT 1 and OT 2 (PID 23) and OT 9 (PID 51). The device objects are in `table_properties`. The formatter rebuilds the three tables, the `WriteProp` controls receive data and `Count`. |
| Memory formats (System1, System2, System300Legacy, System7) | Address and association table from `table_segments` or the code segments at their address, object table from the code segment of `ComObjectTable` (object numbers from 0). Each table stays in its read block. More objects than the read number are rejected (range check). The count byte follows ETS: If the product (`Data`, mask byte ≠ 0) sets a different number, it stays, and the image receives a warning in `warnings`. Only dynamic table management moves the association table within the two table segments. The bytes that ETS sets invalid behind the new tables receive the write mask 0 (`write_mask_hex`): with static management in all memory formats, with dynamic management only in System1 up to the nominal end of the association table. They are not transferred. |
| System1, System2 | Additionally byte `0x111` = low byte of the association table (System2 only with nominal address `0x100` to `0x1FF`). The byte lies in a product segment or in the memory of the mask procedure (`procedure_segments`). If both are missing, it is rejected. |

System7 and System2 with dynamic table management use the rules
`ets_system7_dynamic_table` (base `0x4000`) and `ets_system2_dynamic_table` (base `0x116`) in
`downloads/load_rules.py`. They read the location and size of the load controls from the newly built `tables` and
`table_segments` of the image. Only existing load controls of LSM 1 and 2 are adjusted.
With dynamic table management, the location of the tables is device state. The readout takes over the
location that the device reports through the table resources of the mask (System1: pointer `0x111`, System2 LSM:
PID 7). The exception is 0705 with its MCB path. These locations are allowed:
- The address table lies at its product address.
- The association table lies at its product address or directly behind the address table.
- The association table ends before the end of its code segment and before the end of the nominal reservation
  (`Nominal…Address + 1+2·MaxZ`).

The readout rejects other locations. The blocks extend from the start of the address table segment to the
association table. They continue from there to the end of the association table segment. They carry the origin
`extent_source: device_pointer`. On System1 and System2 with a pointer, byte `0x111` must be read
and match the reported location. If it is missing, the readout rejects. The image checks blocks and byte again. Without dynamic management, the
strict check against the product addresses still applies.
The load plan selects the mask procedure according to the management style of the device (`local1` simple, `local2` LSM).
A BCU2 in simple style receives no LSM procedure. The plan then reports
`load_procedure_unavailable_for_management_style`. System1 has no load state machines. Its plan
consists only of memory write commands.
The mask procedure writes memory from the image (`LdCtrlWriteMem` and `LdCtrlLoadImageMem` without
`InlineData`). The readout reads each of these areas that no product segment contains. It stores it as
`procedure_segments` with the origin `mask_procedure`. The addresses come from the mask file. The image checks
these areas against the mask file and uses them as transfer source.
System300 writes its tables with `WriteProp` to OT 1 and OT 2 (PID 23) and OT 9 (PID 51). `Count` is the
element count from `System300.element_counts`. The readout stores the device objects of the three tables as
`table_properties`. The mask has no load procedure. Without a product procedure, the plan reports
`mask_without_load_procedure`. System300 requires
read property tables including the object table. If they are missing, the build rejects.
Real programming jobs stay restricted to hardware-checked masks.
`programming/scope.py` rebuilds the image there from readout and `table_configuration` and
allows only byte-identical table bytes. Segment bytes outside the parameters can change only
in the tables that the change `communication_table_rebuild` names as target.
knxplain does not implement `ApplyDataSecurity`, `ApplySecurityProxy` and `ApplyRfMulti`.
Therefore `configuration/tables.py` rejects a table rebuild with `TableConfigurationError`
(code `communication_security_not_supported`). This applies in these cases:
- The application sets `IsSecureEnabled`, and the readout does not prove `security_mode.state == "off"`.
  Message for `on`: "Secure active". For `unknown` or a missing field (all older readouts):
  "Security state unknown … read the device again".
- The device is Secure capable, and a linked group address is marked in the project as `data_secure`
  (`refuse_secure_group_links`, called from `configuration/service.py`).
- A `Hardware2Program` of the product reports RF capabilities other than `Ready` (ETS `IsRfMultiDevice`).
- The mask has the medium RF (`MT-2`), and no product mapping names the RF capability.

Secure-capable devices with Secure switched off: ETS runs `ApplyDataSecurity` for each product with
`IsSecureEnabled` (CTF:1171, 1206). Without a tool key, the key table and IA table stay empty.
All security flags are `None`, and all added steps for object type 17 are `SecureOnly`. ETS skips these
on an unsecured connection (LoadProcedure.cs:370, 859-864). The group object table, group address table and
association table are therefore the same as for a product that is not Secure capable. With `security_mode.state ==
"off"`, knxplain builds exactly these tables, without steps for object type 17.

Security state: Before each download of a Secure-capable product without a key, ETS reads
`ReadFunctionPropExtAsync(17, 0, 51, new byte[2])` (LoadDeviceTask.cs:29752). Instance 0 becomes
instance 1 on the bus (FalconNetworkAccessProvider.cs:10128). "Off" means return code 0, two data bytes and `data[1] == 0`
(LoadDeviceTask.cs:29839). knxplain sends exactly this query, A_FunctionPropertyExtState_Read
`01 D5 00 11 00 10 33 00 00` (`devices/security_mode.py`, `transport/apdu.py` service `SecurityModeRead`):
- The readout (`configuration/reader.py`) sends it only for products with `IsSecureEnabled`, as the last read request.
  The read path allows no other function property request. PIDs 52 to 62 and A_Authorize are never sent.
  The result is in `security_mode` = `{return_code, data_hex, state}`. Without an answer, `state` is `unknown` with
  `reason`. The readout then stays complete. `decode_snapshot` checks the log entry and the state.
- The image (version 7) of a Secure-capable product carries `security_mode_required: "off"`. The execution
  queries again directly after `Identity` (`downloads/engine.py`, `verify_security_mode`). If the device does not report
  "off", it aborts before any write command. Keys are never tried.
- The stored state is only a readout checked for consistency. The actual security lock is
  the live query of PID 51 before the first write command.
- `PartialExecution` rejects stored images before version 7 without this query for Secure-capable products.
  The programming job and `build_image --project` also check linked `data_secure` group addresses.
  The System 7 path cannot send the query and aborts with a Secure message before any write command.
- Products that are not Secure capable receive no additional request. Their readouts and flows stay the same.
- The System B models answer the query in a configurable way with `off`, `on` or `unsupported` (no answer).

The real security state is not proven on any device. Whether devices of mask `07B0` answer the ext query
is clarified only by a released real readout.

Pure parameter images of such devices stay unchanged. A
parameter change that activates group objects also rebuilds the tables and is
rejected. The dry run (`projects/dry_run.py`) does not know the application and
therefore cannot report these devices in advance.

### Sending Associations

Project format 6 stores no `Send` per link. knxplain derives it as follows:

1. A link that the read tables contain keeps their
   send state. System1 and System2 show it in the reserved slot
   (entry `i` with object `i`). The other formats sort sending
   associations first. In ETS, each linked object has exactly one sending
   link. The sending block at the front therefore contains exactly one entry per linked object.
   It ends at the first entry whose object repeats
   or whose order (object, address index) descends. If an entry is missing
   in the block for a linked object, the readout contradicts
   this rule. The rebuild is then rejected. The order of the
   readout is preserved.
2. A new link is sending in this case: No link of its object
   is sending yet. Of several new links of an object, the first
   in project order is sending. The transmit flag plays no role
   (`Knx.Ets.ObjectModel.dll/…/LinkGroupAddressOperation.cs:711`, `:796`).
3. If the project removes the read sending link of an object and
   keeps other read links, the first of them in
   project order becomes sending (`UnlinkGroupAddressOperation.cs:2013` to `:2026`,
   `ConnectorUndoRedoManager.cs:1277`, `:1322`).

The associations are in the model in project order (object, then
link). System1 and System2 move them into the
reserved slots without further sorting. The other formatters sort with `SortAssociationTable`.
`Acknowledge` still comes from the read responders.

### Reading and Warnings

knxplain reads priority 0 as system priority according to KNX, not as `Alert` like
`UnpackObjectFlags`. A rebuild therefore writes code 0 again for undecided active
objects. A warning is dropped (decision K2).

An undecided object accepts flag changes under two conditions.
The read association table links it with at least one group address.
The read object table shows it as active. ETS writes associations only for active
objects. A flag, an object table entry or a type byte alone prove nothing. New
links on undecided objects stay locked.

### Object Activation from the Device (Decision K4)

knxplain first reads the device and then adds the manufacturer defaults of the
`.knxprod`. ETS proceeds the other way around. An ETS project is not required for this.
Device data always takes precedence. With a contradiction, knxplain assumes nothing.
`configuration/activation_resolution.py` decides in this order:

1. Read memory values apply and are never overwritten.
2. Each object with an association in the read table must stay active.
   Values of open selection parameters that switch off such an object
   are dropped. Selection parameters with a shared linked object are
   checked together, up to 4096 combinations per group. A larger group stays open.
3. Manufacturer defaults apply only to parameters without a storage location and only if
   they match the remaining values. An unreadable memory parameter
   receives no default.
4. If exactly one value remains, it counts as evidence.
5. If a read value switches off a linked object or no
   value remains, this is a conflict. The object stays open. Image and
   preview report the reason in the language of KNXplain.

The source of each decision (`device`, `link`, `default`, `conflict`) is in
the configuration response. Without a readout, only memory values and
defaults decide. No real write path uses this view. The job request applies on top of
the values resolved for the device. A change that switches off a linked object
is permitted. If a decision from step 2 or 3 contradicts the
read object table (size, priority or activity), the object stays
open and keeps its bytes. A real job with table configuration
additionally requires: The rebuild without changes yields the readout byte-exact
(`programming/scope.py`).

### System300 and SystemB

System300 removes the `WriteProp` control of an empty table (OT 1, OT 2
PID 23, OT 9 PID 51). The `WriteProp` control of OT 9 PID 52 stays only in the
partial download `par` (ETS `PartialLoadParameters`) with at least one object. Its
`Count` is then the object count (`:1976`, `:1713`). Otherwise it is removed
(`:1451`). On SystemB with resource
`GroupAcknowledgeTable` (17B0), the readout reads the bit field as
`tables.acknowledge_hex`. The rebuild writes it according to the responders. The
`WriteProp` control of the resource receives `Count` = bytes of the bit field and
its data. At 0 bytes, it is removed. The element is one byte
(`PDT_BITSET8`). The resource length 2 of the mask is no element width.

### Deviations and Rejections by knxplain

| Case | ETS | knxplain |
| --- | --- | --- |
| System1 `Bcu1PL`, group address with bit 15 (main groups 16 to 31) | masks bit 15 and writes a different address | rejects. This is the only deliberate deviation in the write direction. |
| Read association table without sending entry for a linked object | cannot occur | rejects |
| Ex-factory image of the application | evaluates it | rejects |
| Router filter table `09xx` (`LcFilterMemory`) | writes it | builds it offline (image, load plan, simulation, `table_formats/router.py`). The real `09xx` mask procedures also write parameter memory (`Standard`, `LcSlave`). Their plan stays locked with `incomplete_transfer_image`. Only a procedure with pure filter table steps runs through completely (synthetic mask `0910`). Real execution locked (E6) |
| Router filter table `1900`, `2920` | writes it | rejects (address space not implemented offline) |
| Router filter table with `GroupFilterTableUse` = 0 | does not write it | rejects the coupler image |
| System300 without flavour `GroupObjectTable_System300` or `_Bcu2` | System300 | rejects |
| System2 dynamic with inline CRC | includes the CRC byte | rejects |
| Dynamic tables outside the checked location | writes | rejects (geometry checks) |
| More objects than the read object table | writes beyond the table end | rejects (range check) |
| KNX Data Secure active or unknown, security proxy, KNX RF Multi | adds security and RF data | rejects (see above) |
| Secure capable, Secure switched off | skips `SecureOnly` steps, tables as without Secure | builds the same tables |

## 5. Open Items

| No. | Item |
| --- | --- |
| 1 | **Open:** The GUID for System300Legacy is encrypted (`CommunicationTableFormatter.cs:1403`). The mapping to `{2C37063B-…}` is an assumption. |
| 2 | **Clarified** (KNX Resources §4.18.5.2.4): Byte 0 contains the reserved configuration bits 8 to 15, bytes 2 to 5 the DPT (main and sub number, each U16). There is no size code. |
| 3 | **Clarified** (KNX Resources §4.18.3.1.2.1): With realization type 1, bit 7 must always be 1. According to note 84, mask 0010h has no transmit enable, and bit 6 must always be 1 there. |
| 4 | **Partly clarified:** Realization type 1 also applies to 1012h/1013h, so bit 7 must be 1 there. ETS preserves it from the device. The PL responder semantics of address bit 15 are not proven. |
| 5 | **Open:** Scope and delivery form of the ex-factory image (`GetExFactoryImage`) are not examined. |
| 6 | **Open:** `ApplyDataSecurity`, `ApplySecurityProxy` and `ApplyRfMulti` are not described. |
| 7 | **Open:** The second profile group of mask 07B0/17B0 with M112 flavours is not used by the SystemB formatter. Its purpose is unclear. |
| 8 | **Open:** The read paths (`ReadAsync`, `ExtractDefault`) are evaluated only for the Active rule. |
