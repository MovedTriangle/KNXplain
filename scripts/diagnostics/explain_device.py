"""Explain one device without any ETS project: ask the device for its application and links, name them from a .knxprod.

Read-only. The device reports which application it runs; the .knxprod with that application gives the object names.
Usage: explain_device.py ADDRESS KNXPROD_OR_DIRECTORY [--ip IP] [--limit N]
"""
import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from xknx import XKNX  # noqa: E402
from xknx.io import ConnectionConfig, ConnectionType  # noqa: E402
from xknx.telegram import IndividualAddress  # noqa: E402

from knxplain.products.application import Application, find_application  # noqa: E402
from knxplain.devices.reader import read_device_mask, read_program_version, read_raw_tables


async def main(args: argparse.Namespace) -> None:
    source = Path(args.source)
    from knxplain.products.database import product_files
    candidates = product_files([source]) if source.is_dir() else [source]
    config = ConnectionConfig(connection_type=ConnectionType.TUNNELING, gateway_ip=args.ip, route_back=True, auto_reconnect=False)
    async with XKNX(connection_config=config) as xknx:
        async with xknx.management.connection(IndividualAddress(args.address)) as conn:
            mask = await read_device_mask(conn)
            program = await read_program_version(conn, mask)
            raw = await read_raw_tables(conn, mask)
    print(f"device {args.address}: mask {mask:#06x}, layout {raw.layout}")
    if program is None:
        print("the device does not report its application")
        return
    print(f"application in the device: manufacturer {program.manufacturer:#06x}, number {program.number}, version {program.version}")
    tables = raw.decode()
    print(f"tables: {len(tables.group_addresses)} group addresses, {len(tables.links)} links")
    match = find_application(candidates, program.manufacturer, program.number, program.version)
    if match is None:
        print("no .knxprod with this application found, links shown by object number only")
        names = {}
    else:
        path, app_id = match
        app = Application.load(path, app_id)
        print(f"description: {app.name} [{app_id}] from {path.name}")
        names = {}
        for ref in app._objects.values():
            names.setdefault(ref.number, ref)
    unknown = [number for number, _ in tables.links if number not in names] if names else []
    print(f"object numbers not known to the application: {len(unknown)}")
    for number, address in sorted(tables.links)[: args.limit]:
        ref = names.get(number)
        label = f"{ref.text} | {ref.function_text}".strip(" |") if ref else "(unknown)"
        print(f"  object {number:>4}  {address:<8} {label[:70]}")
    if len(tables.links) > args.limit:
        print(f"  ... {len(tables.links) - args.limit} more")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("address")
    parser.add_argument("source")
    parser.add_argument("--ip", default="10.10.1.61")
    parser.add_argument("--limit", type=int, default=25)
    asyncio.run(main(parser.parse_args()))
