"""Bind an ed .knxprod to its original .vd4/.vd5, without touching the project or bus.

Usage: python -m knxplain.products.cli.register_conversion ORIGINAL.vd5 CONVERTED.knxprod
"""
import argparse
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree


from knxplain.products.application import Application, list_applications
from knxplain.products.database import ProductDatabaseError, register_conversion


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("converted", type=Path)
    args = parser.parse_args()
    try:
        for header in list_applications(args.converted):
            Application.load(args.converted, header["Id"])
        path = register_conversion(args.source, args.converted)
    except (
        ProductDatabaseError,
        OSError,
        zipfile.BadZipFile,
        ElementTree.ParseError,
        RuntimeError,
        ValueError,
    ) as error:
        parser.exit(1, f"Not imported: {error}\n")
    print(f"Conversion registered: {args.source.name} -> {path}")
    for header in list_applications(args.source):
        print(f"  {header['Id']}: {header['Name']}")


if __name__ == "__main__":
    main()
