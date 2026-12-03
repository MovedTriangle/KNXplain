"""Build a NEW offline archive with explicit project parameter policy; no device access."""
import argparse
from collections import Counter
import io
import json
from pathlib import Path
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from knxplain.products.application import Application
from knxplain.configuration.archive import package_image
from knxplain.configuration.image import build_image, verify_image
from knxplain.downloads.candidate import archive_input
from knxplain.products.comparison import readable_member


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('project', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    raw = args.archive.read_bytes()
    image, _ = archive_input(raw)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        product, reading = archive.read('product.knxprod'), archive.read('reading.json')
    with zipfile.ZipFile(io.BytesIO(product)) as archive:
        app = Application.from_archive(archive, image['application'])
    source, _ = readable_member(args.project.read_bytes(), app.id.rsplit('-', 1)[0] + '-')
    corrected = build_image(app, image['source_snapshot'], image['parameters'], address=image['address'],
        product_sha256=image['product_sha256'], table_additions=image.get('table_additions'), project_application_xml=source)
    verify_image(app, corrected, address=image['address'], product_sha256=image['product_sha256'])
    prepared = package_image(corrected, product, reading)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('xb') as stream:
        stream.write(prepared)
    print(json.dumps({'output': str(args.output), 'project_download_policy': corrected['project_download_policy'],
        'policy_blocker_counts': dict(Counter(b['code'] for b in corrected['legacy_parameter_image']['blockers'])),
        'download_ready': False, 'written': False}, indent=2))


if __name__ == '__main__':
    main()
