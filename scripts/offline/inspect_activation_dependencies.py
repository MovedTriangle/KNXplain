"""Inspect archived activation dependencies offline without replacing decoder gates."""
import argparse
import io
import json
from pathlib import Path
import sys
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'src'))
from knxplain.diagnostics.activation import inspect_activation
from knxplain.products.application import Application
from knxplain.downloads.candidate import archive_input
from knxplain.diagnostics.download_reference import digest
from knxplain.configuration.decoding import decode_snapshot


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    raw = args.archive.read_bytes()
    image, _ = archive_input(raw)
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        with zipfile.ZipFile(io.BytesIO(archive.read('product.knxprod'))) as product:
            app = Application.from_archive(product, image['application'])
    decoded = decode_snapshot(app, image['source_snapshot'], address=image['address'], product_sha256=image['product_sha256'])
    report = inspect_activation(app, decoded)
    report['archive_sha256'] = digest(raw)
    report['snapshot_sha256'] = image['snapshot_sha256']
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open('x') as stream:
        json.dump(report, stream, indent=2, ensure_ascii=False)
        stream.write('\n')
    print(json.dumps({key: report[key] for key in ('global_unverified_selector_count', 'occurrence_status_counts',
        'diagnostic_dependencies_resolved', 'decoder_visibility_reliable', 'decoder_gate_changed')}, indent=2))


if __name__ == '__main__':
    main()
