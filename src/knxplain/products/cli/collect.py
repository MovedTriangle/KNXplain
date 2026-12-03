"""Copy the product databases (.knxprod) a project uses into the project's own `product-data` folder.

A file counts as used if it contains the exact application (same id, which includes version and hash) of a
project device. Files are only read and copied, never changed. Without --apply nothing is copied.
Usage: python -m knxplain.products.cli.collect SOURCE_DIRECTORY... [--project projects/haus/project.json] [--apply]
"""
import argparse
import shutil
import sys
from collections import defaultdict
from pathlib import Path


from knxplain.products.database import register_conversion, xml_database
from knxplain.projects.storage import ProjectStore

from knxplain.products.collection import PRODUCTS_FOLDER, sha256, used_applications, index_files


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("sources", nargs="*", help="directories to search for product databases")
    parser.add_argument("--project", default="projects/haus/project.json")
    parser.add_argument(
        "--also",
        action="append",
        default=[],
        help="copy this file as well, for example a newer version of a used application",
    )
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    store = ProjectStore.open(Path(args.project))
    target = store.folder / PRODUCTS_FOLDER
    index = index_files([Path(source) for source in args.sources])
    needed: dict[Path, list[str]] = defaultdict(list)
    for extra in args.also:
        if not Path(extra).is_file():
            sys.exit(f"{extra} does not exist, nothing copied")
        needed[Path(extra)].append("requested explicitly")
        print(f"requested {extra}")
    for app_id, addresses in sorted(used_applications(store.data).items() if args.sources else []):
        files = index.get(app_id, [])
        label = f"{app_id}  <- {', '.join(sorted(addresses))}"
        if not files:
            print(f"no file   {label}")
            continue
        for path in files:
            needed[path].append(app_id)
        print(f"found     {label}  in {', '.join(p.name for p in files)}")
    print(f"\n{len(needed)} product databases used by the project")
    if not args.apply:
        print("dry run, nothing copied (use --apply)")
        return
    converted = {path: xml_database(path) for path in needed}
    target.mkdir(parents=True, exist_ok=True)
    for path in sorted(needed):
        destination = target / path.name
        if destination.exists() and sha256(destination) != sha256(path):
            sys.exit(f"{destination} exists and differs from {path}, nothing more copied")
        if not destination.exists():
            shutil.copy2(path, destination)
        if converted[path] != path:
            register_conversion(destination, converted[path])
        assert sha256(destination) == sha256(path)
        print(f"copied    {path.name}  ({destination.stat().st_size} bytes, sha256 verified)")
    store.save("collect_products", [f"{len(needed)} product databases copied to {PRODUCTS_FOLDER}/"])


if __name__ == "__main__":
    main()
