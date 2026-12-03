"""Show or change the settings stored in a project file. Changes keep a backup and a history entry.

Usage: python -m knxplain.projects.cli.settings show [--project FILE]
"""
import argparse
import json
import sys
from pathlib import Path


from knxplain.projects.storage import ProjectStore


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["show"])
    parser.add_argument("--project", default="projects/haus/project.json")
    args = parser.parse_args()
    store = ProjectStore.open(Path(args.project))
    print(json.dumps(store.settings, indent=1, ensure_ascii=False))
    print("resolved:", [str(p) for p in store.product_directories()])


if __name__ == "__main__":
    main()
