# Read the serial number of a device

The route reads the KNX serial number of a project device
and stores it in the project. It writes nothing to the device.

## Call

`POST /api/devices/{device_id}/identity/read` with the body
`{"fingerprint": "aktueller Fingerprint"}`. `GET /api/devices/{device_id}/configuration`
returns the fingerprint. The server must have an open project
and a bus connection. The route uses the existing tunnel and the
shared bus lock. It does not run while another bus access or a
device job is active.

## What the route reads

All requests are read services: Device Descriptor, Property Description and
Property Value Read. The route checks mask and application of the device against the
product file. It reads PID_SERIAL_NUMBER (object 0, PID 11) several times and
compares the responses. Then it queries the serial number by broadcast
`IndividualAddressSerialRead`. It collects all responders and reads the
serial number under the known address again.

## What is stored

On success, the serial number is in the device record as `knx_serial_number` and the observation as
`knx_identity`. The project is secured with backup and history. A different serial number
that is already stored is not replaced. A serial number that another device already holds is
rejected. The same applies to empty values, values filled completely with zero or FF, and
contradictory values. A read error leaves the project unchanged.

## Identity devices

An [identity device](../projects/project-format.md#identity-devices) has no application, for
example a coupler with mask `0x091A`. This route rejects it because it checks the application
from the product file. The identity is created during adoption with
`python -m knxplain.devices.cli.adopt ADRESSE --project <Projekt> --ip <Gateway>`. Without
`--apply`, the command stores nothing. Adoption reads mask and serial number without
program identity (`identity_kind: "serial_only"`). This is allowed only for masks with the capability
`serial_identity` and without `program_identity`. For the gateway itself, it additionally reads
the KNXnet/IP description. It binds the description only if description
and bus report the same serial number under the same address. It rejects Secure gateways.

## Limits

The serial number is identity evidence and not a write release. It replaces
neither the product binding nor the locks in the [real profile gate](../programming/hardware-release-gate.md).
The route reads no order identifier. Manufacturers write it differently,
and for Schneider the value is not readable as text.
