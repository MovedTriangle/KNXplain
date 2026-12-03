import hashlib
import io
import json
import zipfile

import pytest

from cross_cutting.test_parameter_memory import fixture
from knxplain.configuration.archive import package_image, verify_archive
from knxplain.configuration.image import build_image


def _packaged_archive(tmp_path):
    product,app,snapshot=fixture(tmp_path)
    image=build_image(app,snapshot,{},address='1.1.1',product_sha256=snapshot['source_sha256'])
    return product,package_image(image,product.read_bytes(),json.dumps({'snapshot':snapshot}).encode())


def test_archive_reproduces_image_with_its_embedded_product(tmp_path):
    product,raw=_packaged_archive(tmp_path)
    result=verify_archive(raw)
    assert result['address']=='1.1.1' and not result['restore_ready']
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        assert archive.read('product.knxprod')==product.read_bytes()


def test_archive_with_a_modified_reading_json_is_rejected_by_the_checksums(tmp_path):
    _,raw=_packaged_archive(tmp_path)
    buffer=io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as source,zipfile.ZipFile(buffer,'w') as changed:
        for name in source.namelist():
            data=source.read(name)
            changed.writestr(name,data+b' ' if name=='reading.json' else data)
    with pytest.raises(ValueError,match='Prüfsummen'):verify_archive(buffer.getvalue())


def test_same_content_gives_the_same_archive_bytes(tmp_path, monkeypatch):
    # A4: the archive hash in the release gate must change only with the content, not with the clock
    product,app,snapshot=fixture(tmp_path)
    image=build_image(app,snapshot,{},address='1.1.1',product_sha256=snapshot['source_sha256'])
    reading=json.dumps({'snapshot':snapshot}).encode()
    first=package_image(image,product.read_bytes(),reading)
    monkeypatch.setattr('time.time', lambda: 2_000_000_000.0)
    assert package_image(image,product.read_bytes(),reading)==first


def test_archive_rejects_changed_source_even_with_updated_manifest_hashes(tmp_path):
    product,app,snapshot=fixture(tmp_path)
    image=build_image(app,snapshot,{},address='1.1.1',product_sha256=snapshot['source_sha256'])
    changed=dict(snapshot,address='1.1.2')
    with pytest.raises(ValueError,match='unterschiedliche Rohdaten'):
        package_image(image,product.read_bytes(),json.dumps(changed).encode())
