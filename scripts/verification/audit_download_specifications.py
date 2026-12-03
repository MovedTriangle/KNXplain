"""Verify source hashes and requirement/test links without modifying their evidence."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from knxplain.diagnostics.specifications import audit  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--junit', type=Path, help='JUnit XML from an actual pytest run')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--require-conformance', action='store_true', help='Exit 2 if any requirement or corpus review remains open')
    args = parser.parse_args()
    result = audit(Path(__file__).resolve().parents[2], junit=args.junit)
    if args.output:
        with args.output.open('x') as stream: json.dump(result, stream, ensure_ascii=False, indent=2)
    print(json.dumps({k: v for k, v in result.items() if k != 'requirements'}, ensure_ascii=False, indent=2))
    if not result['metadata_valid'] or args.junit is not None and not result['tests_passed']: return 1
    return 2 if args.require_conformance and not result['all_applicable_rules_verified'] else 0


if __name__ == '__main__':
    raise SystemExit(main())
