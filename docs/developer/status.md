# Supported operations and limits

[Developer documentation](README.md) · [Programming contract](programming/service.md)

Use this page to distinguish support for reading, building an image, running
a local model and programming hardware. Each stage has separate inputs and
checks. For hardware jobs the release gate and the current job review are
authoritative.

## Programming service: simulation and real limit

| Execution | Availability |
| --- | --- |
| Local full | The active mask profile needs `offline_download`, an execution model in `programming/execution_registry.py` and a candidate that passes preview. The model's fresh read-back verifies the simulation. |
| Local partial | Supports `par`, `grp`, `par,grp` or `auto` where the product, reading and plan allow it. |
| Real full | `programming/execution_policy.py` admits masks `0705` and `07B0`. The specific device still needs the required evidence and an explicit job approval. |
| Real partial | The System B path uses the same candidate as the local run. A completed real job on the same device must establish the exact mode, or the job must qualify as a first hardware trial. |
| Address assignment | Uses a separate [commissioning service](commissioning/serial-address.md) and its own review and recovery. |

Hardware results include a full null job on `07B0`, `par` and `grp` on
the Schneider device, and `par` on the Busch-Jaeger device. Combined partial hardware execution
still lacks a documented trial. The browser's real Jobs flow uses full scope.

Before executing a real job, the service binds the device, application,
reading, path and reviewed scope. Read-only preflight evidence for the
path is gateway- and connection-specific. After interruption, clarify the
job state before any new execution. See the [hardware release gate](programming/hardware-release-gate.md).

A real job can write a registered ETS download marker that the reading holds only as a supplemental segment. The
first entry is AS-4BAD of the Gira 2160 00 (`1.1.4`). A real zero job `full` on `1.1.4` completed with a full
readback (10 December 2026). See [ETS download markers](programming/download-markers.md).
With a table configuration, the unchanged rebuild of `1.1.4` equals the reading except the marker. The scope check
admits real jobs with table changes on this device. No such job ran on hardware yet.

## Address assignment for factory-new devices

The serial path and the button path for devices at `15.15.255` pass synthetic tests
and the simulation. See [Factory-new devices](commissioning/serial-address.md#factory-new-devices).
No hardware run exists yet. Each real run needs its own explicit approval. These checks
are open:

- One new device: the query at `15.15.255` gives `single`, and the serial path ends `verified`.
- Two new devices: the query gives `ambiguous`. If the hardware behaves differently, the
  query rules change.
- Button path with one device: the job ends `verified`, and the programming LED is off
  after the restart.
- Button path with two pressed buttons: the job stops and writes nothing.

A Secure device cannot be refused before the write. A device in another line can get an
address in the tunnel line. See [Factory-new devices](commissioning/serial-address.md#factory-new-devices).

## Communication tables per mask

The candidate builder checks links, flags and activation against the
reading. [Formatter selection](configuration/communication-tables.md#implementation-in-knxplain)
follows resources in the active mask.

| Masks | Formatter | Local execution | Real execution |
| --- | --- | --- | --- |
| `0010` | System1, `Bcu10` | `Bcu1` | no |
| `0011` to `0013` | System1, `Bcu11` | `Bcu1` | no |
| `1011` to `1013` (PL) | System1, `Bcu1PL` | `Bcu1` | no |
| `0020`, `0021`, `0025` | System2 | `Bcu2` (`0025` only with a product procedure) | no |
| `0700`, `0701`, `2705`, `5705` | System7 | `BimM112` | no |
| `0705` | System7 | `BimM112` | yes, table change only with a byte-identical rebuild (flag change and rollback on `1.1.10` proven on hardware) |
| `07B0` | SystemB | `SystemB` | yes, full download (null job on `1.1.7` proven on hardware) and partial jobs `par`, `grp` |
| `17B0`, `27B0`, `57B0` | SystemB | `SystemB` | no |
| `0300`, descriptor `01000000…` | System300Legacy | `PropertyBased` | no |
| `0300`, descriptor `01000001…` | System300 | `PropertyBased` | no |
| `0300` without descriptor | none | none | no |
| `09xx` (coupler, filter table in `LcFilterMemory`) | Router, filter table only | `Router`, plan of the real masks locked (`incomplete_transfer_image`), only the synthetic filter procedure runs | no (E6) |
| `1900`, `2920` (coupler) | Router, not implemented | none | no |

Table edits require a supported layout and known object descriptions. The
real scope check checks changes against the rebuild from the saved reading
and limits them to the table regions. The image refuses unsupported
communication security and RF Multi changes. Unknown activation, missing
table data or unrequested rewrites can prevent a candidate from passing
preview. Look up the corresponding rule in the
[communication table reference](configuration/communication-tables.md).

System 2 with fixed tables on `0025` requires a product load procedure.
Dynamic tables on that mask lack the captured pointer evidence. For
`17B0`, a procedure writing the ambiguous PID 73 resource can still fail
the type contract.

The `09xx` local router model runs the synthetic filter-table procedure.
Real-mask procedures also require parameter memory excluded from that
image, so they stop with `incomplete_transfer_image`. The filter table
formatters for `1900` and `2920` are absent.

### Simulation assumptions without hardware evidence

All local executions except the historical cases rely on
synthetic device models. None of these assumptions is proven on a device:

- BCU2: The completion of LSM 3 sets unloaded LSM 1 and 2 to "loaded"
  (coupling, see System 2).
- BCU1 and BCU2: The model accepts direct memory write commands only from the
  mask procedure (`LdCtrlWriteMem`). The rules are listed under System 1 and System 2.
- BCU1 and BCU2: Bytes of the EEPROM area of the mask that were not read start with 0.
- Absolute memory: Image bytes take priority. The device reading fills only
  bytes that the image does not define.
- System 1: no interface objects, no load state machines, run state from
  the reading (see System 1).
- System 300: object types, IO list, table capacity and bytes 0, 2 to 5 of the
  object entries (see System 300).
- Coupler: `ClearLCFilterTable` sets the whole filter table to 0. The model knows
  only the filter table steps of the mask procedure, no parameters and no
  `LcSlave`. The router object always reports Loaded.
- System 7 without `0705`: The width of the PID 7 pointer comes from the `Length` of the
  mask resource. If the resource is missing, 4 bytes apply. A real PID 7 evidence on
  `0705` needs a released bus reading.

### System 2 (BCU2) local only

The masks `0020`, `0021` and `0025` have a local execution (management model
`Bcu2`). A real execution does not exist. The device model relies on these
assumptions without hardware evidence:

- The mask procedure unloads the load state machines 1 and 2 and does not load them
  again. At the end of loading of machine 3, the model sets them to "loaded".
  This coupling is synthetic (`simulation/system2.py`, `coupled_lsms`). Only a released
  reading of PID 5 of objects 1 and 2 on
  a BCU2 after an ETS download can provide the evidence.
- Bytes of the EEPROM area of the mask that were not read start with 0 in the model.
  One example is RunError `0x10D`.
- In the model, PID 7 follows the pointer byte in memory, for example `0x111` for the
  association table.
- The model accepts direct memory write commands in three cases only. The range
  is in an `LdCtrlWriteMem` of the mask procedure after the completion of loading
  of machine 3. It lies in the writable EEPROM area of the mask. Machine 3
  is loaded. The firmware of the BCU2 can differ from this. The model checks the payload of absolute
  transfers as for System 7: Their machine must be in the loading state.

After a link change with dynamic tables, the association table lies at
a new address. The fresh reading follows the location that the device reports, within
the limits of the dynamic management ([communication tables](configuration/communication-tables.md)). Tables and
memory of the reading then equal the image.

### System 1 (BCU1) local only

The masks `0010` to `0013` (TP) and `1011` to `1013` (PL) have a local
execution (management model `Bcu1`). A real execution does not exist. The
execution uses the System 7 execution without load state machines
(`simulation/system1.py`). The device model relies on these assumptions without
hardware evidence:

- The BCU1 has no interface objects. The model rejects property services. For this reason, the
  flow reads no Device Control (PID 14) and uses no Memory Verify Mode.
  Each write command is checked with a read command.
- The mask procedure knows no load state machines. It only writes memory and
  restarts the device.
- The run state is the resource `ApplicationRunStatus` (address from the
  mask file, `0x60`). The model starts with the value of the reading. The
  mask procedure does not write this address. For this reason, the value is kept.
  The procedure writes RunError `0x10D` first with `00` and at the end with `FF`.
- Bytes of the EEPROM area of the mask that were not read start with 0 in the model, as
  with System 2.
- The model accepts a write command in two cases only. Case 1: The command lies
  in an `LdCtrlWriteMem` of the mask procedure without `InlineData`. It also lies in the writable
  EEPROM area of the mask. It writes exactly the bytes of the image. Case 2: The command writes exactly the
  `InlineData` bytes of an `LdCtrlWriteMem` of the procedure at its address. Case 2 also applies
  outside the EEPROM area. The procedure uses it to clear RAM at `0xCE` to
  `0xDF`, and the mask file names no memory segment for it. The model rejects all other
  write commands, for example to the own address `0x117`.
- RAM that the procedure clears with `InlineData` starts with 0 in the model.
- For PL, bit 15 of an address entry sets the group responder. An unchanged
  image writes the bit back. A link change rebuilds the tables from the
  project. The project knows no responder information. For this reason, the rebuild takes over the
  bit from the reading for every group address that stays in the table. A new
  address gets no bit. A removed address is dropped with its bit
  (`configuration/tables.py`, `_model`).

### System 300 local only

The mask `0300` has a local execution with both management descriptors
(management model `PropertyBased`, `simulation/system300.py`). A real execution
does not exist. The mask without descriptor has no table formatter and no
execution. The mask file has no load procedure. Without a product procedure, the
plan stays locked with `mask_without_load_procedure`. The execution uses the
System 7 execution with PID 5 load control.

- Legacy (`01000000…`): The tables are in memory. The image machines 1, 2
  and 3 are the objects of the `ImgLocation`. The device runs them on the objects of the
  `Location`: 1, 6 and 7 (`downloads/targets.lsm_locations`).
- Property (`01000001…`): Load controls and tables are addressed through the object
  type. The type is the reference in the plan. The runtime resolves it through the
  IO list of the device.

The device model relies on these assumptions without hardware evidence:

- Legacy: The image object with number n has object type n (1 address table,
  2 association table, 3 application), as with the BCU2. The mask file names no
  object types. The runtime checks the type through PID 1 on the fixed object.
- Legacy: PID 23 of objects 1 and 6 points to the byte table in memory at the location of the
  reading (count, then two bytes per entry).
- Property: The IO list results from the object indexes of the reading
  (table objects and application object).
- Property: The group object table (type 9, PID 51) has no load control of its own in the mask.
  The model assigns it to the machine of the application.
- Property: A table write command needs the matching machine in the loading state. It
  follows the existing elements without a gap. The element count ends with the
  last element written. An unload sets the element count to 0.
- Property: The reading does not capture the capacity of the tables. The model reports
  the protocol maximum 4095.
- Property: The data types of the tables come from the mask file. Reader, contract and
  model use the same types (`devices/masks/system300/reader.table_types`): type 1,
  PID 23 `PDT_GENERIC_02` and type 9, PID 51 `PDT_GENERIC_06`. For the association table
  (type 2), the mask declares no type. `PDT_GENERIC_04` with four bytes
  per entry applies to it. A device with a different type is rejected.
- Property: In each object entry, the rebuild changes only byte 1. Bytes 0 and 2
  to 5 stay as in the reading.


## Repeat the offline evidence

Run the programming flows with the local device model:
`.venv/bin/python -m pytest -q -m e2e tests/programming`. The [first result report](../specs/knx-specifications/data/offline-programming-evidence.json)
records six full cases and three System B partial cases. Its input archives
and the script that made it are removed, so nobody can repeat this report.

## Reading and data formats

The [mask reader map](source-structure.md#mask-driven-device-reading) covers
application, coupler, cEMI and IoT device types. The active mask registry
gates read operations. IoT readers require an explicitly bound CoAP
connection. Older captures without the evidence required by the current
decoder need a new reading.

Projects use [format 6](projects/project-format.md). The offline image format
is defined separately in the [configuration reference](configuration/planning.md).
