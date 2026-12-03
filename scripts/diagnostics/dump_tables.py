"""Dump one device's raw tables using its mask family. Usage: dump_tables.py IA --ip IP."""
import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from xknx import XKNX  # noqa: E402
from xknx.io import ConnectionConfig, ConnectionType  # noqa: E402
from xknx.telegram import IndividualAddress  # noqa: E402
from knxplain.devices.reader import read_device_mask, read_raw_tables, resolve_live_profile  # noqa: E402


async def main(args: argparse.Namespace) -> None:
    config = ConnectionConfig(connection_type=ConnectionType.TUNNELING, gateway_ip=args.ip, route_back=True, auto_reconnect=False)
    async with XKNX(connection_config=config) as xknx:
        async with xknx.management.connection(IndividualAddress(args.address)) as conn:
            mask = await read_device_mask(conn)
            profile = await resolve_live_profile(conn, mask)
            raw = await read_raw_tables(conn, profile)
            print(f"mask {mask:#06x}, family {profile.family}, layout {raw.layout}")
            for name, data, address in (("address table", raw.address, raw.address_location),
                                        ("association table", raw.association, raw.association_location)):
                location = f", memory {address:#06x}" if address is not None else ""
                print(f"{name}: {len(data)} bytes{location}")
                print("  ", data.hex(" "))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("address")
    parser.add_argument("--ip", required=True)
    asyncio.run(main(parser.parse_args()))
