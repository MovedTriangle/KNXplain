"""Compare an imported-recipe export offline; never apply it to a device."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))
from knxplain.diagnostics.ets_reference import compare_imported_recipe  # noqa: E402


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    parser.add_argument('capture_directory',type=Path)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    if args.output.exists():parser.error('Report already exists')
    try:report=compare_imported_recipe(args.archive.read_bytes(),args.capture_directory)
    except (ValueError,OSError) as error:parser.error(str(error))
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open('x') as stream:json.dump(report,stream,ensure_ascii=False,indent=2)
    print(json.dumps({key:report[key] for key in ('status','changed_targets','prepared_standard_image_proven','download_ready')},indent=2))
    return 0


if __name__=='__main__':raise SystemExit(main())
