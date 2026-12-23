"""The mask profile: the declared data of a mask and the capabilities that an implementation admits."""
from types import MappingProxyType

import pytest

from configuration.conftest import refused
from devices.mask_master import isolated_masks, profile, resource_bytes, resource_xml  # noqa: F401
from downloads.ids import safe_id
from knxplain.devices.masks.errors import UnsupportedMask
from knxplain.devices.masks.model import MaskProfile


def application_id(**changes):
    """The ApplicationId resource as a mask declares it: PID 13 of the system property, 5 bytes at offset 0."""
    options = {'space': 'SystemProperty', 'start': 0, 'length': 5, 'pid': 13, 'ref': 3}
    options.update(changes)
    return resource_xml('ApplicationId', **options)


def objects_of(*resources):
    return profile(*resources).application_objects((9,))


class TestDefaults:
    def test_a_profile_without_optional_data_is_empty(self):
        bare = MaskProfile(1, None, None)

        assert bare.resources == () and bare.provenance == () and bare.capabilities == frozenset()
        assert dict(bare.features) == {} and dict(bare.object_types) == {}
        assert bare.schema_source == 'unavailable'
        assert bare.definition_id is None and bare.definition_variants == () and bare.product_deviations == ()

    def test_the_default_mappings_cannot_be_changed(self):
        bare = MaskProfile(1, None, None)

        assert isinstance(bare.features, MappingProxyType) and isinstance(bare.object_types, MappingProxyType)

    def test_a_profile_is_frozen(self):
        with pytest.raises(AttributeError):
            MaskProfile(1, None, None).mask = 2


class TestCapabilities:
    def test_a_capability_of_the_profile_is_supported(self):
        assert profile(capabilities=frozenset({'tables'})).supports('tables')

    def test_another_capability_is_not_supported(self):
        assert not profile(capabilities=frozenset({'tables'})).supports('serial_identity')

    def test_a_supported_capability_is_required_without_an_error(self):
        profile(capabilities=frozenset({'tables'})).require('tables')

    def test_a_missing_capability_is_refused_with_a_translated_text(self):
        with refused(UnsupportedMask):
            profile().require('tables')

    def test_the_refusal_names_the_mask_the_model_and_the_capability(self):
        with refused(UnsupportedMask) as caught:
            MaskProfile(0x07B0, 'SystemB', 'system_b').require('tables')

        assert caught.value.args[0].values == {'mask': '07B0', 'model': "'SystemB'", 'capability': 'tables'}

    def test_a_profile_without_a_model_names_none(self):
        with refused(UnsupportedMask) as caught:
            MaskProfile(0x0001, None, None).require('tables')

        assert caught.value.args[0].values['model'] == 'None'


class TestResource:
    def test_a_resource_is_found_by_its_name(self):
        found = profile(resource_xml('GroupAddressTable'), resource_xml('Other')).resource('GroupAddressTable')

        assert found.get('Name') == 'GroupAddressTable'

    def test_an_undeclared_resource_is_none(self):
        assert profile(resource_xml('Other')).resource('GroupAddressTable') is None

    def test_a_profile_without_resources_has_none(self):
        assert profile().resource('GroupAddressTable') is None

    def test_a_resource_declared_twice_is_ambiguous(self):
        with refused(UnsupportedMask) as caught:
            profile(resource_xml('Table'), resource_xml('Table')).resource('Table')

        assert caught.value.args[0].source == 'Ambiguous mask resource {name}.'
        assert caught.value.args[0].values == {'name': 'Table'}

    def test_a_resource_without_remote_access_is_refused(self):
        with refused(UnsupportedMask) as caught:
            profile(resource_xml('Table', access='local')).resource('Table')

        assert caught.value.args[0].source == 'Mask resource {name} does not allow remote access.'
        assert caught.value.args[0].values == {'name': 'Table'}

    def test_a_resource_without_an_access_attribute_is_refused(self):
        with refused(UnsupportedMask):
            profile(resource_xml('Table', access=None)).resource('Table')

    def test_a_resource_that_only_looks_like_remote_is_refused(self):
        with refused(UnsupportedMask):
            profile(resource_xml('Table', access='nonremote')).resource('Table')

    def test_remote_among_several_rights_is_enough(self):
        assert profile(resource_xml('Table', access='local remote')).resource('Table') is not None

    def test_the_name_of_another_resource_is_not_checked_for_access(self):
        found = profile(resource_xml('Hidden', access='local'), resource_xml('Table')).resource('Table')

        assert found.get('Name') == 'Table'


class TestApplicationObjects:
    def test_without_the_resource_the_fallback_is_used(self):
        assert objects_of() == (9,)

    def test_the_declared_object_index_is_used(self):
        assert objects_of(application_id(ref=3)) == (3,)

    def test_a_resource_with_namespaced_children_is_read(self):
        assert profile(application_id().replace('<Resource ', '<Resource xmlns="urn:x" ')).application_objects(
            (9,)) == (3,)

    @pytest.mark.parametrize('index', [0, 255])
    def test_the_bounds_of_the_object_index_are_valid(self, index):
        assert objects_of(application_id(ref=index)) == (index,)

    @pytest.mark.parametrize('index', [-1, 256])
    def test_an_object_index_outside_the_byte_range_is_refused(self, index):
        with refused(UnsupportedMask) as caught:
            objects_of(application_id(ref=index))

        assert caught.value.args[0].source == 'Invalid ApplicationId object reference.'

    @pytest.mark.parametrize('reference', ['x', '', '1.5'], ids=safe_id)
    def test_an_object_reference_that_is_no_number_is_refused(self, reference):
        with refused(UnsupportedMask) as caught:
            objects_of(application_id(ref=reference))

        assert caught.value.args[0].source == 'Invalid ApplicationId object reference.'

    def test_a_missing_object_reference_is_refused(self):
        with refused(UnsupportedMask) as caught:
            objects_of(application_id(ref=None))

        assert caught.value.args[0].source == 'Invalid ApplicationId object reference.'

    @pytest.mark.parametrize('change', [{'length': 4}, {'length': 6}, {'space': 'Property'}, {'pid': 14},
                                        {'start': 1}, {'start': None}], ids=safe_id)
    def test_another_location_than_the_application_id_property_is_refused(self, change):
        with refused(UnsupportedMask) as caught:
            objects_of(application_id(**change))

        assert caught.value.args[0].source == 'Unsupported ApplicationId mask resource.'

    def test_a_resource_without_a_location_is_refused(self):
        bare = '<Resource Name="ApplicationId" Access="remote"><ResourceType Length="5"/></Resource>'

        with refused(UnsupportedMask) as caught:
            objects_of(bare)

        assert caught.value.args[0].source == 'Unsupported ApplicationId mask resource.'

    def test_a_resource_without_a_type_is_refused(self):
        bare = ('<Resource Name="ApplicationId" Access="remote"><Location AddressSpace="SystemProperty" '
                'PropertyID="13" StartAddress="0" InterfaceObjectRef="3"/></Resource>')

        with refused(UnsupportedMask) as caught:
            objects_of(bare)

        assert caught.value.args[0].source == 'Unsupported ApplicationId mask resource.'

    def test_a_resource_without_remote_access_is_refused_before_the_location_is_read(self):
        with refused(UnsupportedMask) as caught:
            objects_of(application_id().replace('Access="remote"', 'Access="local"'))

        assert caught.value.args[0].source == 'Mask resource {name} does not allow remote access.'


class TestDescribe:
    def full(self):
        return MaskProfile(
            0x0701, 'BimM112', 'system7', 'MT-0', MappingProxyType({'a': '1'}),
            (resource_bytes('B'), resource_bytes('A')), ({'source': 'x#MV-0701', 'sha256': 'ab'},),
            frozenset({'tables', 'serial_identity'}), 'verified_implementation', 'MV-0701-AA', '0123', 'MT-1',
            ('MV-0701-AA',), ({'reason': 'r'},), MappingProxyType({3: 9}))

    def test_the_description_lists_every_field(self):
        assert self.full().describe() == {
            'mask': '0x0701', 'management_model': 'BimM112', 'family': 'system7', 'medium': 'MT-0',
            'features': {'a': '1'}, 'capabilities': ['serial_identity', 'tables'],
            'schema_source': 'verified_implementation', 'provenance': [{'source': 'x#MV-0701', 'sha256': 'ab'}],
            'definition_id': 'MV-0701-AA', 'management_descriptor': '0123', 'other_medium': 'MT-1',
            'definition_variants': ['MV-0701-AA'], 'product_deviations': [{'reason': 'r'}],
            'declared_resources': ['B', 'A']}

    def test_the_mask_number_has_four_hex_digits(self):
        assert MaskProfile(0x1F, None, None).describe()['mask'] == '0x001F'

    def test_the_description_of_a_bare_profile_is_empty(self):
        described = MaskProfile(1, None, None).describe()

        assert described['features'] == {} and described['capabilities'] == []
        assert described['provenance'] == [] and described['declared_resources'] == []

    def test_the_description_holds_copies_that_the_caller_may_change(self):
        source = self.full()

        described = source.describe()
        described['provenance'][0]['source'] = 'changed'
        described['product_deviations'][0]['reason'] = 'changed'
        described['features']['a'] = 'changed'

        assert source.provenance[0]['source'] == 'x#MV-0701'
        assert source.product_deviations[0]['reason'] == 'r'
        assert source.features['a'] == '1'
