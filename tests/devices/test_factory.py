"""Factory-new devices: recognition in a bus search result, product candidates and the check before the adoption."""
import asyncio
from types import SimpleNamespace

import pytest

from configuration.conftest import refused
from devices.adoption_fakes import APP, FakeManagement, write_product
from downloads.ids import safe_id
from knxplain.configuration.reader import ReadOnlyConnection
from knxplain.devices import discovery, factory
from knxplain.devices.factory import candidates_for, check_same_device, is_factory_new, read_factory_identity

SERIAL = '000112345678'


class TestIsFactoryNew:
    @pytest.mark.parametrize('observation', [
        {'program': {'number': 0xFFFF, 'version': 0xFF}},
        {'program': {'number': 0xFFFF, 'version': 0xFF, 'manufacturer': 1}},
        {'program': {'number': 0xFFFF, 'version': 0xFF}, 'reason': 'something else'},
    ], ids=safe_id)
    def test_an_empty_program_identity_is_a_factory_new_device(self, observation):
        assert is_factory_new(observation) is True

    @pytest.mark.parametrize('observation', [
        {'program': {'number': 311, 'version': 32}},
        {'program': {'number': 0xFFFF, 'version': 32}},
        {'program': {'number': 311, 'version': 0xFF}},
        {'program': {'number': 0xFFFF}},
        {'program': {'version': 0xFF}},
        {'program': {}},
        {'program': {'number': 311, 'version': 32}, 'reason': 'not_loaded'},  # the program decides
        {'program': {}, 'reason': 'not_loaded'},
        {'program': {'number': '65535', 'version': '255'}},
    ], ids=safe_id)
    def test_a_device_with_another_program_is_not(self, observation):
        assert is_factory_new(observation) is False

    @pytest.mark.parametrize('observation', [
        {'reason': 'not_loaded'},
        {'program': None, 'reason': 'not_loaded'},
        {'program': 'x', 'reason': 'not_loaded'},
    ], ids=safe_id)
    def test_without_a_program_the_reason_decides(self, observation):
        assert is_factory_new(observation) is True

    @pytest.mark.parametrize('observation', [
        {}, {'program': None}, {'reason': 'timeout'}, {'reason': None}, {'reason': 'NOT_LOADED'},
    ], ids=safe_id)
    def test_without_a_program_and_another_reason_it_is_not(self, observation):
        assert is_factory_new(observation) is False


class TestCandidatesFor:
    @staticmethod
    def observation(**changes):
        return {'serial_number': SERIAL, 'mask': '0x07B0'} | changes

    def test_the_products_of_the_manufacturer_and_the_mask_are_the_candidates(self, tmp_path):
        products = (('Hw One', 'Product One', 'ORD1'), ('Hw Two', 'Product Two', 'ORD2'))
        files = [write_product(tmp_path, products=products)]

        found = candidates_for(self.observation(), files)

        assert [(c.file, c.application_id, c.product_text, c.order_number) for c in found] == [
            ('db.knxprod', APP, 'Product One', 'ORD1'), ('db.knxprod', APP, 'Product Two', 'ORD2')]

    def test_the_mask_is_read_as_hex_with_or_without_prefix(self, tmp_path):
        files = [write_product(tmp_path)]

        assert len(candidates_for(self.observation(mask='07B0'), files)) == 1
        assert len(candidates_for(self.observation(mask='0x07b0'), files)) == 1

    @pytest.mark.parametrize('changes', [
        {'mask': '0x0020'},  # another mask
        {'serial_number': '000212345678'},  # another manufacturer
        {'serial_number': None},
        {'serial_number': '001'},
    ], ids=safe_id)
    def test_a_product_of_another_manufacturer_or_mask_is_no_candidate(self, tmp_path, changes):
        assert candidates_for(self.observation(**changes), [write_product(tmp_path)]) == []

    @pytest.mark.parametrize('mask', ['', None, 'zz', 'not hex'], ids=safe_id)
    def test_an_unreadable_or_missing_mask_gives_no_candidates(self, tmp_path, mask):
        observation = self.observation(mask=mask)
        if mask is None:
            del observation['mask']

        assert candidates_for(observation, [write_product(tmp_path)]) == []

    def test_a_missing_serial_number_gives_no_candidates(self, tmp_path):
        observation = self.observation()
        del observation['serial_number']

        assert candidates_for(observation, [write_product(tmp_path)]) == []

    def test_without_product_files_there_are_no_candidates(self):
        assert candidates_for(self.observation(), []) == []

    def test_a_mask_of_zero_is_read_as_zero_and_matches_nothing_here(self, tmp_path):
        assert candidates_for(self.observation(mask='0'), [write_product(tmp_path)]) == []


class TestReadFactoryIdentity:
    @pytest.fixture
    def bus(self, monkeypatch):
        calls = SimpleNamespace(connections=[], profiles=[], serial_profiles=[], serial=SERIAL)

        async def mask(conn):
            calls.connections.append(conn)
            return 0x07B0

        async def profile(conn, found_mask, catalog):
            calls.profiles.append((conn, found_mask, catalog))
            return 'the profile'

        async def serial(conn, found_profile):
            calls.serial_profiles.append((conn, found_profile))
            return calls.serial

        monkeypatch.setattr(factory, 'read_device_mask', mask)
        monkeypatch.setattr(factory, 'resolve_live_profile', profile)
        monkeypatch.setattr(discovery, 'read_serial_number', serial)
        return calls

    def test_mask_and_serial_number_are_read_at_the_address(self, bus):
        management = FakeManagement()

        found = asyncio.run(read_factory_identity(management, '1.1.7'))

        assert found == (0x07B0, SERIAL)
        assert management.opened == ['1.1.7'] and management.closed == ['1.1.7']

    def test_every_read_goes_through_the_read_only_wrapper(self, bus):
        asyncio.run(read_factory_identity(FakeManagement(), '1.1.7'))

        wrapper = bus.connections[0]
        assert type(wrapper) is ReadOnlyConnection and wrapper.connection.marker == 'connection'
        assert bus.profiles[0][0] is wrapper and bus.serial_profiles[0][0] is wrapper

    def test_the_serial_number_is_read_with_the_profile_of_the_mask(self, bus):
        asyncio.run(read_factory_identity(FakeManagement(), '1.1.7'))

        assert bus.profiles[0][1] == 0x07B0
        assert bus.serial_profiles[0][1] == 'the profile'

    def test_the_catalogue_is_handed_on(self, bus):
        catalog = object()

        asyncio.run(read_factory_identity(FakeManagement(), '1.1.7', catalog=catalog))

        assert bus.profiles[0][2] is catalog

    def test_without_a_catalogue_the_default_is_none(self, bus):
        asyncio.run(read_factory_identity(FakeManagement(), '1.1.7'))

        assert bus.profiles[0][2] is None

    def test_a_mask_without_serial_number_gives_none(self, bus):
        bus.serial = None

        assert asyncio.run(read_factory_identity(FakeManagement(), '1.1.7')) == (0x07B0, None)


class TestCheckSameDevice:
    @staticmethod
    def observation(**changes):
        return {'address': '1.1.7', 'mask': '0x07B0', 'serial_number': SERIAL} | changes

    def test_the_same_mask_and_serial_number_pass(self):
        check_same_device(self.observation(), 0x07B0, SERIAL)

    def test_the_mask_may_be_written_without_prefix(self):
        check_same_device(self.observation(mask='07b0'), 0x07B0, SERIAL)

    @pytest.mark.parametrize('mask, serial', [
        (0x0020, SERIAL),
        (0x07B0, '000112345679'),
        (0x07B0, None),
        (0x07B0, ''),
        (0x0020, '000112345679'),
        (0x0020, None),
    ], ids=safe_id)
    def test_another_mask_or_serial_number_means_another_device(self, mask, serial):
        with refused():
            check_same_device(self.observation(), mask, serial)

    def test_the_refusal_names_the_address_of_the_search_result(self):
        with refused() as caught:
            check_same_device(self.observation(address='1.1.9'), 0x0020, SERIAL)

        assert caught.value.args[0].values == {'address': '1.1.9'}

    @pytest.mark.parametrize('missing', ['mask', 'serial_number'])
    def test_a_search_result_without_mask_or_serial_number_never_matches(self, missing):
        observation = self.observation()
        del observation[missing]

        with refused():
            check_same_device(observation, 0x07B0, SERIAL)

    def test_a_search_result_without_a_serial_number_does_not_match_a_missing_serial(self):
        observation = self.observation()
        del observation['serial_number']

        with refused():
            check_same_device(observation, 0x07B0, None)

    def test_an_unreadable_mask_of_the_search_result_never_matches(self):
        with refused():
            check_same_device(self.observation(mask='zz'), 0x07B0, SERIAL)
