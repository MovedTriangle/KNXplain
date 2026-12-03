"""Read-only: list the interface objects and properties of one device. Usage: inspect_device.py IA [--ip IP]."""
import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from xknx import XKNX  # noqa: E402
from xknx.io import ConnectionConfig, ConnectionType  # noqa: E402
from xknx.management.procedures import dmp_connect_r_co, dmp_interface_object_scan_r  # noqa: E402
from xknx.profile.const import ResourceObjectType  # noqa: E402
from xknx.telegram import IndividualAddress  # noqa: E402

TYPE_NAMES = {int(t): t.name for t in ResourceObjectType}


async def main(args: argparse.Namespace) -> None:
    config = ConnectionConfig(connection_type=ConnectionType.TUNNELING, gateway_ip=args.ip, route_back=True, auto_reconnect=False)
    async with XKNX(connection_config=config) as xknx:
        async with xknx.management.connection(IndividualAddress(args.address)) as conn:
            print(f"mask version: {await dmp_connect_r_co(conn):#06x}")
            try:
                objects = await asyncio.wait_for(dmp_interface_object_scan_r(conn), 120)
            except Exception as err:
                print(f"interface object scan failed: {type(err).__name__}: {err}")
                return
            for obj in objects:
                print(f"object {obj.object_index}: type {obj.object_type} {TYPE_NAMES.get(obj.object_type, '?')}")
                for prop in obj.properties:
                    print(f"    pid={prop.property_id:3d} type={prop.type_} max={prop.max_count} access={prop.access}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("address")
    parser.add_argument("--ip", default="10.10.1.61")
    asyncio.run(main(parser.parse_args()))
