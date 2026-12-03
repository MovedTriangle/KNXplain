"""Compare readable project/product application XML offline; never normalizes inputs."""
import argparse
import io
import json
from pathlib import Path
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from knxplain.products.comparison import compare_application_xml, readable_member
from knxplain.downloads.candidate import archive_input
from knxplain.diagnostics.download_reference import digest




def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('project', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    args = parser.parse_args()
    raw, project = args.archive.read_bytes(), args.project.read_bytes()
    image, contract = archive_input(raw)
    if contract is None:
        raise ValueError('Verified reference archive contract required')
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        product = archive.read('product.knxprod')
    family = image['application'].rsplit('-', 1)[0] + '-'
    left, left_member = readable_member(project, family)
    right, right_member = readable_member(product, family)
    report = compare_application_xml(left, right)
    if report['sources'][1]['application_id'] != image['application']:
        raise ValueError('Embedded application differs from verified reference')
    if not report['sources'][0]['application_id'].startswith(family):
        raise ValueError('Project application family mismatch')
    report['archive_sha256'] = digest(raw)
    report['sources'][0].update(archive_sha256=digest(project), member=left_member)
    report['sources'][1].update(archive_sha256=digest(product), member=right_member)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x') as stream:
        json.dump(report, stream, indent=2, ensure_ascii=False)
        stream.write('\n')
    print(json.dumps({'output': str(args.output),
        'different_projected_sections': [row['section'] for row in report['sections'] if not row['projected_equal']],
        'download_compatibility_proven': False}, indent=2))


if __name__ == '__main__':
    main()
