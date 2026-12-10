# ETS download markers

A download marker is a memory area that ETS writes during an application download and that the device firmware changes after the restart. `src/knxplain/downloads/markers.py` registers the markers. A real job writes no other marker. Each entry needs a capture of an ETS download as evidence.

For a registered marker, two rules apply:

- The scope check admits the marker, although the reading holds it only as a supplemental segment (`supplemental_segments`, mapping not verified). The image must write exactly the registered bytes. The same rule applies to the unchanged rebuild of a job with table configuration (`_require_unchanged_rebuild`).
- The readback after the restart (`final_check`) and the check after the job accept the written bytes and the reset bytes. Every other value fails.

`mapping_verified` stays `false`. The marker proves the bytes and the firmware behavior, not the mapping of the segment.

## Gira 2160 00, AS-4BAD

Device `1.1.4`, serial number `000A06842A14`, mask `0705`, application `M-0008_A-20CD-11-777D-O000A`, gateway `10.10.1.61`. The user captured an ETS 6 application download with Wireshark on 9 December 2026 at 22:27. ETS used an unencrypted TCP tunnel.

| Time | `0x4BAD` `0x4BAE` | Source |
| --- | --- | --- |
| Before the download, 22:20 | `00 01` | knxplain reading |
| ETS writes | `01 01` | `A_Memory_Write` in the capture |
| The device echoes | `01 01` | `A_Memory_Response`, `Verify Mode` (PID 14 = `04`) |
| After the restart, 22:30 | `00 01` | knxplain reading |

ETS wrote 2152 bytes. The reading covers 2102 of them. All covered bytes equal the reading except `0x4BAD`. The readings before and after the download are equal byte for byte.

ETS allocates AS-4BAD with `LdCtrlAbsDataSeg` `03 00 4bad 0002 f2 03 00 00`. The other segments carry `80 00` in the last two bytes. The memory control blocks (object 3, PID 27) have three entries: `0x43FF`/875, `0x476A`/1091 and `0x4BAF`/134. None covers AS-4BAD.

The ETS sequence on this device is as follows:

1. `A_IndividualAddressSerial_Read`, then `A_Restart`.
2. `A_Authorize` with the key `FFFFFFFF`. The device grants level 0.
3. Unload of the load state machines 1 to 3 with PID 5 event `04`.
4. For each machine: load start `01`, segment allocation `03 00`, memory writes, end of data `03 02` with the program `000820CD11`, then load end `02`.
5. Read of PID 27, then `A_Restart`.

The raw captures and their evaluation stay outside the repository.

### Real zero job of 10 December 2026

Job `525e10e8`, mode `real`, download mode `full`, no parameter changes, 26 operations, 3124 absolute bytes. Mask `0705` was already proven, so the job was no first hardware trial. The user approved the preview. Before the job, a fresh reading gave `00 01` at `0x4BAD`.

| Time | `0x4BAD` `0x4BAE` | Source |
| --- | --- | --- |
| Before the job, 22:42 | `00 01` | knxplain reading |
| knxplain writes | `01 01` | `A_Memory_Write` |
| Readback before the restart | `01 01` | `A_Memory_Response`, two times |
| Readback after the restart, 22:52 | `00 01` | `A_Memory_Response` |
| Recovery reading, 23:04 | `00 01` | knxplain reading |

The job wrote all segments and restarted the device. All 1023 memory reads after the restart equalled the image up to `0x4BAD`. The readback at `0x4BAD` stopped the job with `Response/readback mismatch` and the status `delivery_unknown`, because `final_check` compared the marker with the written bytes only. Commit `a4e8b9d` lets that readback accept the reset value. The System 7 model now resets the marker at the restart, so the simulation of `1.1.4` covers the case.

The read-only recovery of the job with the corrected server gave `completed`, `verified` and `hardware_verified`. It sent no write and no restart. The device state equals the image, with the marker reset by the firmware.
