"""Package supplied recipe XML in Python; does not read ETS or use its SDK."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))
from knxplain.downloads.candidate import archive_input  # noqa: E402
from knxplain.diagnostics.ets_reference import export_recipe_xml  # noqa: E402


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path,help='Verified candidate supplying comparison identity')
    parser.add_argument('xml',type=Path,help='Already available XML, not an automatic ETS export')
    parser.add_argument('--output-directory',type=Path,required=True,help='New directory')
    args=parser.parse_args()
    try:
        image,contract=archive_input(args.archive.read_bytes())
        if contract is None:raise ValueError('Unsupported reference candidate')
        manifest=export_recipe_xml(args.xml.read_bytes(),args.output_directory,
            application_id=image['application'],product_sha256=image['product_sha256'])
    except (ValueError,OSError) as error:parser.error(str(error))
    print(json.dumps({key:manifest[key] for key in ('stage','source_api','collection_method')},indent=2))
    return 0


if __name__=='__main__':raise SystemExit(main())
