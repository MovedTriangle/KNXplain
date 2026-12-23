"""Read a device over the bus and take it over into the project. The part the script and the app share. Read-only on the
bus."""

from __future__ import annotations

import copy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from xknx.management import Management
from xknx.telegram import IndividualAddress

from knxplain.configuration.decoding import decode_snapshot
from knxplain.configuration.reader import ReadOnlyConnection
from knxplain.configuration.table_formats import fixed_flags
from knxplain.configuration.tables import captured_object_flags
from knxplain.devices.adoption import adopt_device, adopt_identity_device
from knxplain.devices.identity import attach_serial_identity, read_serial_identity
from knxplain.products.application import (
    Application,
    find_application,
    list_applications,
    pick_product,
    read_manufacturer_name,
    read_products,
)
from knxplain.devices.reader import (
    ProgramVersion,
    read_device_mask,
    read_order_info,
    read_program_version,
    read_raw_tables,
)
from knxplain.devices.reader import resolve_live_profile
from knxplain.devices.tables import DeviceTables
from knxplain.i18n import message, t
from knxplain.products.database import ProductDatabaseError, product_files
from knxplain.projects.object_flags import reconcile_flag_changes

Raw = dict[str, Any]
EMPTY_APPLICATION = (0xFFFF, 0xFF)


class AdoptionError(ValueError):
    """The device cannot be taken over. The message is meant for the user."""


@dataclass(frozen=True, slots=True)
class DeviceReport:
    """What a device reports about itself."""

    mask: int
    program: ProgramVersion | None
    order_info: str
    tables: DeviceTables


@dataclass(frozen=True, slots=True)
class IdentityReport:
    """What a device without program identity (a coupler) reports: mask and serial number, no application.

    `description` (KNXnet/IP) and `local_identity` (local device management) belong to the gateway and are only
    candidates until `adoption_from_identity` finds serial number and address equal.
    """

    mask: int
    serial_number: str
    identity: Raw
    order_info: str
    description: Raw | None
    local_identity: Raw | None


async def read_device_report(management: Management, address: str, *, catalog=None, description: Raw | None = None,
                             local_identity: Raw | None = None) -> DeviceReport | IdentityReport:
    async with management.connection(IndividualAddress(address)) as connection:
        conn = ReadOnlyConnection(connection)  # only read requests reach the device
        mask = await read_device_mask(conn)
        profile = await resolve_live_profile(conn, mask, catalog)
        identity_only = profile.supports('serial_identity') and not profile.supports('program_identity')
        if not identity_only:
            profile.require('program_identity')
            order_info = await read_order_info(conn, profile) if profile.supports('order_info') else ''
            program = await read_program_version(conn, profile)
            raw = await read_raw_tables(conn, profile)
            return DeviceReport(mask, program, order_info, raw.decode())
    identity = await read_serial_identity(management, address, expected_mask=mask, expected_program=None)
    return IdentityReport(mask, identity['serial_number'], identity, '', description, local_identity)


def adoption_from_stored(
    raw: Raw, device_id: str, directories: list[Path], snapshot: Raw | None
) -> tuple[Raw, list[str]]:
    """Add the product data to a device that was taken over without it. Needs no bus. Raises AdoptionError.

    `snapshot` is its stored reading. It decides which objects are active and which links the device has. Without a
    reading the defaults of the product decide and the device has no links yet.
    """
    device = raw["devices"][device_id]
    info = device.get("adopted_from_device")
    if device.get("product_source") != "device" or not info:
        raise AdoptionError(t("This device has its manufacturer data already or was not taken over from the bus."))
    manufacturer = int(device["application"][2:6], 16)
    program = ProgramVersion(manufacturer, info["application_number"], info["application_version"])
    try:
        match = find_application(product_files(directories), manufacturer, program.number, program.version)
    except ProductDatabaseError as error:
        raise AdoptionError(message(error)) from error
    if match is None:
        raise AdoptionError(
            t(
                "The project folder still has no product database for application {number} in version {version}.",
                number=program.number,
                version=program.version,
            )
        )
    path, app_id = match
    order_info = info.get("order_info", "")
    app = Application.load(path, app_id)
    links = ((snapshot or {}).get("tables") or {}).get("links", [])
    tables = DeviceTables(None, (), frozenset((int(number), group) for number, group in links))
    values = None
    if snapshot is not None:
        try:
            values = decode_snapshot(
                app, snapshot, address=device["individual_address"], product_sha256=snapshot["source_sha256"]
            )["values"]
        except (ValueError, KeyError):
            values = None  # A reading that cannot be decoded does not decide which objects are active.
    new, messages = adopt_device(
        raw, device["individual_address"], mask=int(info["mask"], 16), program=program, tables=tables, app=app,
        product=pick_product(read_products(path, app_id), order_info), order_info=order_info, device_id=device_id,
        manufacturer_name=read_manufacturer_name(path, f"M-{manufacturer:04X}"), values=values,
    )
    captured = None if snapshot is None else captured_object_flags(app, snapshot)
    if captured is not None:  # the reading is the actual state: the objects take the flags the device reports
        new, flag_notes = reconcile_flag_changes(new, device_id, captured, fixed_flags(app))
        messages = messages + flag_notes
    kept = ("knx_serial_number", "knx_identity", "previous_knx_identities", "address_changes", "work_excluded")
    new["devices"][device_id].update({key: device[key] for key in kept if key in device})
    return new, messages


def _chosen_header(path: Path, application_id: str, mask: int) -> Raw:
    header = next((h for h in list_applications(path) if h["Id"] == application_id), None)
    if header is None:
        raise AdoptionError(t("The product file has no application {application}.", application=application_id))
    if header["MaskVersion"] != f"MV-{mask:04X}":
        raise AdoptionError(t("The chosen application does not fit the mask of the device."))
    return header


def adoption_from_choice(
    raw: Raw, address: str, *, mask: int, order_info: str, path: Path, application_id: str, order_number: str,
    device_id: str | None = None,
) -> tuple[Raw, list[str]]:
    """Describe a factory-new device by the product the user chose. The device has no application yet, so the project
    takes the defaults of the product and the device has no links. Raises AdoptionError."""
    header = _chosen_header(path, application_id, mask)
    product = next((p for p in read_products(path, application_id) if p.order_number == order_number), None)
    if product is None:
        raise AdoptionError(t("The application has no product with order number {order}.", order=order_number))
    manufacturer = int(application_id[2:6], 16)
    program = ProgramVersion(manufacturer, int(header["ApplicationNumber"]), int(header["ApplicationVersion"]))
    new, messages = adopt_device(
        raw, address, mask=mask, program=program, tables=DeviceTables(None, (), frozenset()),
        app=Application.load(path, application_id), product=product, order_info=order_info, device_id=device_id,
        manufacturer_name=read_manufacturer_name(path, f"M-{manufacturer:04X}"),
    )
    identifier = next(key for key, row in new["devices"].items() if row["individual_address"] == address)
    new["devices"][identifier]["adopted_from_device"]["application_loaded"] = False
    return new, [*messages, not_loaded_message()]


def not_loaded_message() -> str:
    return t("The application is not loaded in the device yet. KNXplain cannot load it into a new device yet: "
             "program the device once with the ETS, then read it.")


def identity_message() -> str:
    return t("Taken over as identity device: no parameters, tables or downloads.")


def _gateway_binding(report: IdentityReport, address: str) -> tuple[Raw | None, list[str]]:
    """The KNXnet/IP description only when it describes this very device: same serial number and same address."""
    from knxplain.transport.knxnetip_description import description_problem, secure_problem
    description = report.description
    if description is None:
        return None, []
    problem = description_problem(description, address=address, serial=report.serial_number)
    if problem is not None:
        return None, [t("{problem} The device is not bound as a gateway.", problem=problem)]
    if secure_problem(description):
        raise AdoptionError(secure_problem(description))
    from knxplain.transport.knxnetip_description import secure_notice
    notice = secure_notice(description)
    return description, [notice] if notice else []


def _tunnel_addresses(report: IdentityReport, description: Raw) -> list[str] | None:
    local = report.local_identity or {}
    if local.get('serial_number') == report.serial_number and local.get('additional_addresses') is not None:
        return list(local['additional_addresses'])
    slots = description.get('tunnelling_slots')
    return sorted(slot['address'] for slot in slots) if slots else None


def adoption_from_identity(
    raw: Raw, address: str, report: IdentityReport, *, device_id: str | None = None
) -> tuple[Raw, list[str]]:
    """Describe a coupler by mask, serial number and address. Gateway facts only when the description matches. Raises
    AdoptionError."""
    if report.identity.get('address') != address:
        raise AdoptionError(
            t(
                "The identity recording belongs to address {recorded}, not to {address}.",
                recorded=report.identity.get('address'),
                address=address,
            )
        )
    if report.identity.get('serial_number') != report.serial_number:
        raise AdoptionError(t("The serial number of the report does not match the identity recording."))
    description, messages = _gateway_binding(report, address)
    hardware = (
        description['name']
        if description and description.get('name')
        else t("Coupler (mask {mask})", mask=f"0x{report.mask:04X}")
    )
    try:
        new, notes = adopt_identity_device(raw, address, manufacturer_name=f'M-{report.serial_number[:4].upper()}',
                                           hardware_name=hardware, device_id=device_id)
        identifier = next(key for key, row in new['devices'].items() if row['individual_address'] == address)
        new = attach_serial_identity(new, identifier, report.identity)
    except (ValueError, KeyError) as error:
        raise AdoptionError(message(error)) from error
    if description is not None:
        new['devices'][identifier]['knxnetip_description'] = copy.deepcopy(description)
        tunnel = _tunnel_addresses(report, description)
        if tunnel is not None:
            new['devices'][identifier]['tunnel_addresses'] = tunnel
    return new, notes + messages + [identity_message()]


def adoption_for_report(raw: Raw, address: str, report: DeviceReport | IdentityReport, directories: list[Path],
                        *, device_id: str | None = None) -> tuple[Raw, list[str]]:
    if isinstance(report, IdentityReport):
        return adoption_from_identity(raw, address, report, device_id=device_id)
    return adoption_from_report(raw, address, report, directories, device_id=device_id)


def adoption_from_report(
    raw: Raw, address: str, report: DeviceReport, directories: list[Path], *, device_id: str | None = None
) -> tuple[Raw, list[str]]:
    """Describe the device in the project from its report and the product databases. Raises AdoptionError."""
    program = report.program
    if program is None:
        raise AdoptionError(t("The device does not report its application."))
    if (program.number, program.version) == EMPTY_APPLICATION:
        raise AdoptionError(t("No application is loaded in the device, so it cannot be described."))
    try:
        match = find_application(product_files(directories), program.manufacturer, program.number, program.version)
    except ProductDatabaseError as error:
        raise AdoptionError(message(error)) from error
    if match is None:
        new, messages = adopt_device(
            raw,
            address,
            mask=report.mask,
            program=program,
            tables=report.tables,
            app=None,
            order_info=report.order_info,
            device_id=device_id,
            manufacturer_name=None,
        )
        messages.append(
            t(
                "The project folder has no product database (.knxprod/.vd4/.vd5) for application {number} in version "
                "{version}. As soon as it is in product-data, “Take over manufacturer data” takes over the product "
                "data.",
                number=program.number,
                version=program.version,
            )
        )
        return new, messages
    path, app_id = match
    products = read_products(path, app_id)
    product = pick_product(products, report.order_info)
    new, messages = adopt_device(
        raw,
        address,
        mask=report.mask,
        program=program,
        tables=report.tables,
        app=Application.load(path, app_id),
        product=product,
        order_info=report.order_info,
        device_id=device_id,
        manufacturer_name=read_manufacturer_name(path, f"M-{program.manufacturer:04X}"),
    )
    if product is None and products:
        messages.append(
            t(
                "Several products use this application, the order information does not decide clearly: {orders}",
                orders=", ".join(p.order_number for p in products),
            )
        )
    return new, messages
