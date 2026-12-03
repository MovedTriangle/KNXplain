"""Parse a .knxproj with xknxproject and print a summary. Usage: summarize_project.py FILE [--dump OUT.json]."""
import json
import os
import sys
from collections import Counter

from xknxproject import XKNXProj


def main() -> None:
    path = sys.argv[1]
    dump = sys.argv[sys.argv.index("--dump") + 1] if "--dump" in sys.argv else None
    project = XKNXProj(path, password=os.environ.get("KNXPROJ_PASSWORD")).parse()

    if dump:
        with open(dump, "w") as f:
            json.dump(project, f, indent=1, ensure_ascii=False)

    devices = project["devices"]
    gas = project["group_addresses"]
    info = project["info"]
    print(f"project: {info.get('name')}  ets: {info.get('tool_version')}  schema: {info.get('xknxproject_version')}")
    print(f"devices={len(devices)} group_addresses={len(gas)} locations={len(project['locations'])} topology={len(project['topology'])}")

    by_type = Counter((d["manufacturer_name"], d["hardware_name"]) for d in devices.values())
    print("\ndevices by manufacturer/hardware:")
    for (manu, hw), n in sorted(by_type.items()):
        print(f"  {n:3d}x {manu} | {hw}")

    first = next(iter(devices.values()))
    print("\ndevice keys:", sorted(first))
    if dump:
        print(f"full dump -> {dump}")


if __name__ == "__main__":
    main()
