"""Extract product data from an ETS project. Usage: extract_product_data.py INPUT.knxproj OUTPUT.knxprod [--application ID]."""
import argparse
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from knxplain.products.extraction import extract_product_data  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--application", action="append", help="Extract only this application and its manufacturer resources")
    args = parser.parse_args()
    try:
        result = extract_product_data(args.source, args.destination, args.application)
    except (OSError, ValueError, RuntimeError, zipfile.BadZipFile) as error:
        parser.exit(1, f"Not extracted: {error}\n")
    print(f"{len(result['applications'])} applications in {args.destination}")


if __name__ == "__main__":
    main()
