"""Verified archive input of the offline workflow: the image of an archive and the profile contract of its product."""
import io
import json
import zipfile

import pytest

from configuration.conftest import APP, make_app, refused
from configuration.image_snapshots import ADDRESS, Product, knxprod, product_xml, reading
from knxplain.configuration import archive as archive_module
from knxplain.configuration import decoding
from knxplain.configuration.archive import package_image
from knxplain.configuration.image import build_image
from knxplain.downloads import candidate
from knxplain.downloads.candidate import CONTRACT_MODELS, archive_input, contract_or_none
from knxplain.downloads.runtime import profile_contract
from knxplain.downloads.typed_contract import typed_contract


@pytest.fixture(autouse=True)
def fresh_caches():
    """The archive keeps verified archives in a module dictionary and the decoder keeps readings; a mutated module
    must verify and decode again."""
    archive_module._VERIFIED.clear()
    decoding._CACHE.clear()
    yield
    archive_module._VERIFIED.clear()
    decoding._CACHE.clear()


def write(obj, pid, index=0):
    return {'operation': 'LdCtrlWriteProp', 'index': index, 'attributes': {'ObjIdx': str(obj), 'PropId': str(pid)},
            'property_request': {'object_index': obj, 'property_id': pid, 'start_index': 1, 'count': 1}}


def image_of(*operations):
    return {'bound_load_plan': {'operations': list(operations)}}


def zipped(parts):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as handle:
        for name, data in parts.items():
            handle.writestr(name, data)
    return buffer.getvalue()


class TestArchiveInput:
    def offline(self):
        product = Product()
        snapshot = reading(product)
        image = build_image(product.app, snapshot, {}, address=ADDRESS, product_sha256=product.sha256)
        return image, package_image(image, product.bytes, json.dumps(snapshot).encode())

    def test_the_image_of_the_verified_archive_is_returned(self):
        image, raw = self.offline()

        result, _ = archive_input(raw)

        assert result == json.loads(json.dumps(image))

    def test_a_memory_product_has_no_profile_contract(self):
        _, raw = self.offline()

        assert archive_input(raw)[1] is None

    def test_an_archive_that_is_no_valid_archive_is_refused(self):
        with refused():
            archive_input(b'not an archive')

    def test_an_archive_with_missing_parts_is_refused(self):
        with refused():
            archive_input(zipped({'offline-image.json': b'{}'}))

    def test_an_archive_with_changed_checksums_is_refused(self):
        _, raw = self.offline()
        with zipfile.ZipFile(io.BytesIO(raw)) as handle:
            parts = {name: handle.read(name) for name in handle.namelist()}
        parts['reading.json'] = parts['reading.json'] + b' '

        with refused():
            archive_input(zipped(parts))

    def test_the_verification_runs_before_anything_is_read(self, monkeypatch):
        seen = []

        def refusing(raw):
            seen.append(raw)
            raise ValueError('refused by the verification')

        monkeypatch.setattr(candidate, 'verify_archive', refusing)

        with pytest.raises(ValueError, match='refused by the verification'):
            archive_input(b'x')

        assert seen == [b'x']


class TestArchiveInputWithContract:
    """A System B product: the verification is replaced (the archive tests own it), the wiring is the unit."""

    def archive(self, image):
        xml = product_xml(mask='MV-07B0')
        raw = zipped({'offline-image.json': json.dumps(image).encode(), 'product.knxprod': knxprod(xml)})
        return raw

    def test_the_contract_belongs_to_the_product_of_the_archive(self, monkeypatch):
        monkeypatch.setattr(candidate, 'verify_archive', lambda raw: {})
        image = {'application': APP} | image_of(write(4, 13))

        result, contract = archive_input(self.archive(image))

        assert result == image
        assert contract == profile_contract(make_app('MV-07B0'), image)
        assert contract['properties'][4, 13] == {'pdt': 21, 'width': 5}

    def test_the_archive_is_verified_once_with_its_bytes(self, monkeypatch):
        seen = []
        monkeypatch.setattr(candidate, 'verify_archive', lambda raw: seen.append(raw))
        raw = self.archive({'application': APP} | image_of())

        archive_input(raw)

        assert seen == [raw]


class TestContractModels:
    def test_the_contract_is_for_property_mapped_models(self):
        assert CONTRACT_MODELS == frozenset({'SystemB', 'PropertyBased'})

    @pytest.mark.parametrize('mask', ['MV-0010', 'MV-0020', 'MV-0701', 'MV-091A'])
    def test_other_management_models_have_no_contract(self, mask):
        assert contract_or_none(make_app(mask), image_of()) is None

    @pytest.mark.parametrize('mask', ['MV-07B0', 'MV-0300-01000001000000000000'])
    def test_a_property_mapped_product_gets_the_profile_contract(self, mask):
        app, image = make_app(mask), image_of()

        assert contract_or_none(app, image) == profile_contract(app, image)

    def test_an_application_without_mask_definition_has_no_contract(self):
        app = make_app('MV-07B0')
        app.mask_definition = None

        assert contract_or_none(app, image_of()) is None

    def test_a_plan_with_standard_properties_gets_the_typed_contract(self):
        app, image = make_app('MV-07B0'), image_of(write(0, 51), write(4, 13, 1))

        contract = contract_or_none(app, image)

        assert contract == typed_contract(app, image)
        assert contract['properties'][0, 51] == {'pdt': 2, 'width': 1}

    def test_a_plan_that_no_contract_can_type_gives_none(self):
        assert contract_or_none(make_app('MV-07B0'), image_of(write(3, 99))) is None

    def test_a_malformed_image_is_no_reason_to_hide_the_error(self):
        with pytest.raises(KeyError):
            contract_or_none(make_app('MV-07B0'), {})

    def test_the_resource_contract_is_preferred_when_it_exists(self):
        app, image = make_app('MV-07B0'), image_of(write(4, 13))

        contract = contract_or_none(app, image)

        assert 'supports_memory_verify_mode' not in contract

    def test_the_typed_contract_names_the_verify_mode_support(self):
        contract = contract_or_none(make_app('MV-07B0'), image_of(write(0, 51)))

        assert contract['supports_memory_verify_mode'] is True
