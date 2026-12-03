"""Verify and decode an existing device snapshot, without contacting the bus.

Usage: python -m knxplain.configuration.cli.decode SNAPSHOT --product FILE --device IA --output FILE
"""
import argparse
import hashlib
import json
from pathlib import Path
import sys


from knxplain.products.application import Application
from knxplain.configuration.decoding import decode_snapshot
from knxplain.products.database import xml_database


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("--product", required=True, type=Path)
    parser.add_argument("--device-id", required=True)
    parser.add_argument("--profile-name", required=True)
    parser.add_argument("--device", required=True)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.exit(1, "The target file already exists; nothing was overwritten.\n")
    snapshot_bytes = args.snapshot.read_bytes()
    snapshot = json.loads(snapshot_bytes)
    app = Application.load(args.product, snapshot["application"])
    if app is None:
        parser.exit(1, "No matching application found.\n")
    report = decode_snapshot(
        app,
        snapshot,
        address=args.device,
        product_sha256=hashlib.sha256(xml_database(args.product).read_bytes()).hexdigest(),
    )
    from knxplain.devices.keys import reading_name
    device = {'device_id': args.device_id, 'profile_name': args.profile_name}
    reading_name(device)
    record = {"format": "knxplain-device-reading", "version": 2,
              "device_id": args.device_id, "profile_name": args.profile_name, "source_snapshot": args.snapshot.name,
              "source_snapshot_sha256": hashlib.sha256(snapshot_bytes).hexdigest(), "snapshot": snapshot}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(record, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    print(
        f"{report['decoded_count']}/{report['reference_count']} parameter references decoded; "
        f"visible parameters complete: {report['visible_parameters_complete']}"
    )
    for row in report["parameters"]:
        if row["visible"]:
            print(f"  {row['text']}: {row.get('display', 'unknown')} ({row['value']})")
    print(args.output)


if __name__ == "__main__":
    main()
