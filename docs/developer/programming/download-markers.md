# ETS download markers

A download marker is a memory area that ETS writes during an application download and that the device firmware changes after the restart. `src/knxplain/downloads/markers.py` registers the markers. A real job writes no other marker. Each entry needs a capture of an ETS download as evidence.

For a registered marker, two rules apply:

- The scope check admits the marker, although the reading holds it only as a supplemental segment (`supplemental_segments`, mapping not verified). The image must write exactly the registered bytes.
- The check after the job accepts the written bytes and the reset bytes. Every other value fails.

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
