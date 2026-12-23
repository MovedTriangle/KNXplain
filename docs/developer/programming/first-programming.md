# First programming: ETS reference for mask 07B0

Evidence for phase 2 of `docs/ai/plans/2026-12-13-first-programming.md`. The user recorded two ETS 6 runs with the
ETS bus monitor on 13 December 2026. The device is the GVS KNX Smart Touch `CHTFB-3.0` at `1.1.5`. Its serial number
is `0085:5B0A04DD`, its mask is `07B0` and its application is `M-0085_A-0063-11-708F`. ETS used the TCP tunnel of
`10.10.1.61` with tunnel address `1.1.255`.

The files are ETS `CommunicationLog` exports (XML, raw cEMI). ETS logs its own requests as `L_Data.con`, not as
`L_Data.req`. `scripts/diagnostics/compare_capture.py FILE.xml --device 1.1.5` lists the steps.

## Unload (`gvs_entladen.xml`, 20 steps)

1. ETS connects and reads the device descriptor: `07B0`.
2. ETS reads PID 56 of object 0 (maximum APDU length): `0037`, which is 55 bytes.
3. ETS sends `A_Authorize` with the free key `FFFFFFFF`. The device answers level `00`.
4. ETS sends the load event Unload (`04`) to the load state machines 1 to 5. Each one answers `00` (Unloaded).
5. ETS writes `00` to PID 54 of object 0 and disconnects.

## First programming (`gvs_new_device.xml`, 446 steps)

The device was Unloaded before the run.

1. Identification. ETS reads descriptor `07B0`, PID 56, PID 11 (serial number), PID 12, 25, 78 and 15 (order info
   `1CHTFB21AA`). ETS reads PID 66 of object 4 (`006311`, program number and version). ETS restarts the device once
   before it authorizes.
2. Authorization: `A_Authorize` with `FFFFFFFF`, level `00`.
3. Unload of the load state machines 5, 4, 3, 2 and 1 (event `04`), in this order.
4. Start loading and allocation, per load state machine, in the order 4, 3, 1, 2:

   | LSM | Object | Start | Allocation event | Size |
   | --- | --- | --- | --- | --- |
   | 4 | application program | `01` | `03 0B 00002400 01 FF 0000` | `0x2400` |
   | 3 | group object table | `01` | `03 0B 00000800 00 00 0000` | `0x0800` |
   | 1 | address table | `01` | `03 0B 00000002 00 00 0000` | `0x0002` |
   | 2 | association table | `01` | `03 0B 00000002 00 00 0000` | `0x0002` |

5. The device chooses the addresses. Before each memory area, ETS reads PID 7 (table reference) of the object:

   | LSM | PID 7 | Memory writes |
   | --- | --- | --- |
   | 4 | `0x6000` | `0x6000` to `0x83FF` |
   | 3 | `0x5000` | `0x5000` to `0x57FF` |
   | 2 | `0x3000` | `0x3000`, 2 bytes `0000` |
   | 1 | `0x2000` | `0x2000`, 2 bytes `0000` |

6. Before the memory writes, ETS sets PID 14 of object 0 (verify mode) to `04`. Every `A_Memory_Write` is then
   answered with an `A_Memory_Response` of the same data. A write carries at most 52 bytes.
7. ETS writes PID 13 of object 4 (program identity): `0085 0063 11`.
8. Load completed (`02`) to the load state machines 4, 3, 2 and 1. Each one answers `01` (Loaded).
9. ETS reads PID 27 (memory control block) of the objects 1 to 4, restarts the device and disconnects.

The project had no group links, so the address table and the association table are empty (count `0000`).

## Consequences for phase 2

- The allocation is relative: the device chooses the address, and the image cannot know it in advance. The load
  plan must read PID 7 after the allocation and before the memory writes.
- Load state machine 5 (a second program) is only unloaded, never loaded.
- The order of the load state machines differs between unload (5 to 1), loading (4, 3, 1, 2) and completion
  (4, 3, 2, 1). The comparison makes sure that KNXplain uses the same order.
- Open points (see also the section "Second program (LSM 5)" below): the meaning of PID 54, the restart before the
  authorization, and the fill byte `FF` of the application program. Make sure that the product data and the KNX
  specification explain them.

## Second program (LSM 5)

Rule (`downloads/first_programming.py`, `first_programming_plan` only): a load state machine that the product
procedure loads, but for which the plan has no segment and no memory data, is only unloaded. KNXplain sends
`LdCtrlUnload` and drops its `LdCtrlLoad`, its `LdCtrlLoadCompleted` and its PID 13 write. The shared compiler, restore,
partial and difference plans keep the product procedure unchanged.

The product procedure of the GVS device and of the Schneider device is the same here, because both come from the
mask profile: Unload, Load, a PID 13 write of `0000000000` (empty program identity) and LoadCompleted for object 5.

Evidence:

| Source | What it shows |
| --- | --- |
| `gvs-1.1.5-first-programming.xml` and `gvs-1.1.5-unload.xml` (ETS bus monitor) | ETS sends only the Unload event to LSM 5. No load, no PID 13 write, no completion. LSM 5 was Unloaded before the run. |
| Schneider `1.1.7`, read-only preflight of 10 November 2026 (KaGe "First real download preflight on 1.1.7", `preflight.md` "Second Program") | AP2 (object 5, type 4) answers `00` (Unloaded). The product data knows no second program. |
| Schneider `1.1.7`, KNXplain full jobs of 24 November 2026 (`engine.py` `_plan_reloads`) | KNXplain ran the product procedure with the load of AP2 and an empty program identity. The device accepted it. The job `bdd000c1` is `verified`. |

What the evidence says:

- Both devices have an Unloaded AP2 before the run. The Schneider run was therefore not a restore of a loaded AP2. The
  idea that ETS ran a restore of a loaded AP2 on the Schneider has no source in the repository.
- No ETS capture of the Schneider exists. The only ETS bus logs are the two GVS logs. The comments "as ETS does" in
  `engine.py` and in the test come from the product procedure, not from an ETS log. The record of the 24 November trial
  is not in the repository (`docs/archive/hardware-trials/2026-11-24-07b0-system-b.md`). The final state of AP2 on the
  device cannot be verified here.
- No source contradicts the rule for a first programming. What differs is who made the run: ETS unloads only (GVS),
  KNXplain loaded AP2 (Schneider) and the device accepted both.
- The rule is a hypothesis for the ETS behaviour of every device with such a machine. It holds for one device and one
  mask (`07B0`). Do not widen it to a restore or a partial download.

Decision of the user (13 December 2026): KNXplain follows the ETS. A first programming can only unload a load state
machine. Such a machine must end Unloaded (`00`). Every other machine must end Loaded (`01`). `downloads/sessions.py` `unload_only_lsms`
finds these machines in the plan. `validate_sections`, the state test after the restart and `final_check` in
`engine.py` accept them only in the operating case `first_programming`. A restore never accepts them.

Condition of the user: the rule rests on one device. Before KNXplain programs another device type for the first time,
record an ETS first programming of that type with the ETS bus monitor. Compare it with
`scripts/diagnostics/compare_capture.py`. If the ETS loads the second program there, the rule does not hold for it.

## Result of phase 2: simulation against the ETS log

A test ran the first programming of the GVS device on
`SimulatedSystemBDevice` and compared it with `gvs-1.1.5-first-programming.xml`.
This test and its reference files are removed. `tests/downloads/test_first_programming.py` now tests the load plan
with synthetic data.

The device memory after the run equaled the ETS result:

- Every byte that the ETS writes has the same value in KNXplain.
- KNXplain also writes ranges that no parameter covers. They hold `FF`, the fill byte of the allocation of LSM 4
  (`LdCtrlRelSegment` mode 1, fill 255). The ETS leaves them out, so the memory content is the same.

Rules for the parameter memory, derived from the ETS log (`build_project_image(..., inactive_defaults=True)`):

- An inactive parameter with memory holds the default of the parameter itself (`Parameter@Value`), not of a reference.
  The ETS writes one value per parameter.
- An inactive member of a parameter union is not written.
- The active values are written last.
- A text that the text encoding cannot hold is written in its compatibility form (NFKC). The ETS writes `℃` as `°C`
  (`b0 43`).
- A color parameter (`TypeColor`) holds `#RRGGBB` as red, green, blue.

Accepted protocol differences (`ACCEPTED` in the test):

| Difference | Reason |
| --- | --- |
| 3 connections, 1 restart missing before the load | The ETS identifies the device and ends programming mode before the load. KNXplain identifies the device in its preflight. |
| Verify mode (PID 14 = `04`) at another place | The ETS sets it once after the allocation. KNXplain sets the same value at the start of each connection. |
| 1 connection and 1 `A_Authorize` more at the end | KNXplain reconnects after the restart for its final checks, which only read. |
| More `PropertyDescriptionRead` | KNXplain describes every property of its contract before the first write. |

The engine reads PID 66 of the application object, which the mask data does not list, like the ETS: the device
describes it at runtime (`first_programming_contract`). If the width differs from the plan, no write happens.

The simulator gets the device facts from the ETS log: maximum APDU 55 bytes, access level `00` after `A_Authorize`,
PID 66 (PDT 19, value `006311`), and one memory control block for the whole application program.
