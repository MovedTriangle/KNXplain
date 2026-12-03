"""Read-only: check that the table image reproduces the bytes of every readable device exactly.

For each device: serialize(parse(bytes)) must equal the stored bytes, addresses must be sorted ascending,
associations must be sorted by object number. Usage: check_table_format.py [--ip IP] [--project projects/haus/project.json]
"""
import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from xknx import XKNX  # noqa: E402
from xknx.io import ConnectionConfig, ConnectionType  # noqa: E402
from xknx.telegram import IndividualAddress  # noqa: E402

from knxplain.devices.reader import read_device_mask, read_raw_tables
from knxplain.projects.model import ProjectModel  # noqa: E402
from knxplain.devices.table_image import add_links, serialize
from knxplain.devices.table_data import RawTables


def check(raw) -> list[str]:
    if not isinstance(raw, RawTables):
        return ['This read-only format has no image serialization.']
    image = raw.image()
    problems = []
    if serialize(image) != (raw.address, raw.association):
        problems.append("serialize(parse(bytes)) differs from the stored bytes")
    if list(image.addresses) != sorted(image.addresses):
        problems.append("addresses are not sorted ascending")
    asaps = [asap for _, asap in image.associations]
    if asaps != sorted(asaps):
        problems.append("associations are not sorted by object number")
    if add_links(image, [(asap, image.addresses[tsap - 1]) for tsap, asap in image.associations]) != image:
        problems.append("adding existing links changed the image")
    return problems


async def main(args: argparse.Namespace) -> None:
    model = ProjectModel.load(Path(args.project))
    config = ConnectionConfig(connection_type=ConnectionType.TUNNELING, gateway_ip=args.ip, route_back=True, auto_reconnect=False)
    ok = bad = skipped = 0
    async with XKNX(connection_config=config) as xknx:
        for address in model.scannable_devices():
            try:
                async with xknx.management.connection(IndividualAddress(model.individual_address(address))) as conn:
                    raw = await asyncio.wait_for(read_raw_tables(conn, await read_device_mask(conn)), 120)
            except Exception as err:
                skipped += 1
                print(f"{address:<8}skipped  {type(err).__name__}: {str(err)[:70]}")
                continue
            problems = check(raw)
            ok, bad = ok + (not problems), bad + bool(problems)
            print(f"{address:<8}{raw.layout:<9}{len(raw.address):>4}+{len(raw.association):<4} bytes  {'OK' if not problems else 'PROBLEM: ' + '; '.join(problems)}")
    print(f"\nok={ok} problems={bad} skipped={skipped}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--ip", default="10.10.1.61")
    parser.add_argument("--project", default="projects/haus/project.json")
    asyncio.run(main(parser.parse_args()))
