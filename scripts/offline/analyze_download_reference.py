"""Compare archived PID27/CRC evidence without changing images or execution rules."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'src'))
from knxplain.diagnostics.download_reference import analyze_reference_archive  # noqa: E402


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path)
    parser.add_argument('--source',type=Path,action='append',default=[],help='Additional existing product/project archive')
    parser.add_argument('--sdk-xml',type=Path)
    parser.add_argument('--output',type=Path,required=True,help='New evidence report; never an executable image')
    args=parser.parse_args()
    if args.output.exists(): parser.error('Report already exists')
    report=analyze_reference_archive(args.archive.read_bytes(),source_archives=args.source,
        sdk_xml=args.sdk_xml.read_bytes() if args.sdk_xml else None)
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with args.output.open('x') as stream: json.dump(report,stream,ensure_ascii=False,indent=2)
    print(json.dumps({key:report[key] for key in ('status','crc_match_counts','selected_execution_crc','download_ready')},indent=2))
    return 0


if __name__=='__main__': raise SystemExit(main())
