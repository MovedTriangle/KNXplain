"""Profile contract of a System B plan that also writes standard configuration properties (typed, never inferred)."""
import copy
from types import SimpleNamespace

import pytest

from configuration.conftest import make_app
from knxplain.downloads import typed_contract as module
from knxplain.downloads.runtime import profile_contract
from knxplain.downloads.typed_contract import STANDARD_CONFIGURATION_PROPERTIES, typed_contract
from knxplain.transport.apdu import APDUError


def write(obj, pid, index=0, **attributes):
    attrs = {'ObjIdx': str(obj), 'PropId': str(pid)} | attributes
    return {'operation': 'LdCtrlWriteProp', 'index': index, 'attributes': attrs,
            'property_request': {'object_index': obj, 'property_id': pid, 'start_index': 1, 'count': 1}}


def image_of(*operations):
    return {'bound_load_plan': {'operations': list(operations)}}


def app():
    return make_app('MV-07B0')


class TestStandardProperties:
    def test_the_standard_table_names_the_five_properties_with_pdt_and_width(self):
        assert STANDARD_CONFIGURATION_PROPERTIES == {(0, 51): (2, 1), (0, 52): (17, 1), (0, 85): (4, 2),
                                                     (0, 86): (4, 2), (4, 16): (2, 1)}

    @pytest.mark.parametrize(('obj', 'pid', 'pdt', 'width'), [(0, 51, 2, 1), (0, 52, 17, 1), (0, 85, 4, 2),
                                                              (0, 86, 4, 2), (4, 16, 2, 1)])
    def test_a_standard_property_gets_its_normative_type(self, obj, pid, pdt, width):
        contract = typed_contract(app(), image_of(write(obj, pid)))

        assert contract['properties'][obj, pid] == {'pdt': pdt, 'width': width}

    def test_the_plan_alone_cannot_be_typed_by_the_resource_contract(self):
        with pytest.raises(APDUError):
            profile_contract(app(), image_of(write(0, 51)))

    def test_all_five_properties_together(self):
        ops = [write(0, 51), write(0, 52, 1), write(0, 85, 2), write(0, 86, 3), write(4, 16, 4)]

        contract = typed_contract(app(), image_of(*ops))

        assert {k: v for k, v in contract['properties'].items() if k in STANDARD_CONFIGURATION_PROPERTIES} == {
            key: {'pdt': pdt, 'width': width} for key, (pdt, width) in STANDARD_CONFIGURATION_PROPERTIES.items()}


class TestObjectTypes:
    def test_the_device_object_has_type_0(self):
        assert typed_contract(app(), image_of(write(0, 51)))['types'] == {0: 0}

    def test_object_4_has_type_3(self):
        assert typed_contract(app(), image_of(write(4, 16)))['types'] == {4: 3}

    def test_every_property_gets_its_type_read_entry(self):
        contract = typed_contract(app(), image_of(write(0, 51), write(4, 16, 1)))

        assert contract['properties'][0, 1] == {'pdt': 4, 'width': 2}
        assert contract['properties'][4, 1] == {'pdt': 4, 'width': 2}

    def test_the_type_read_entry_is_not_added_for_an_untouched_object(self):
        assert (4, 1) not in typed_contract(app(), image_of(write(0, 51)))['properties']

    @pytest.mark.parametrize('attrs', [{'ObjIdx': '3'}, {'ObjIdx': '1'}, {'ObjIdx': '4'}])
    def test_a_device_property_at_an_object_of_another_type_is_refused(self, attrs):
        with pytest.raises(APDUError):
            typed_contract(app(), image_of(write(0, 51, **attrs)))

    @pytest.mark.parametrize('attrs', [{'ObjIdx': '0'}, {'ObjIdx': '3'}, {'ObjIdx': '5'}])
    def test_a_property_of_object_4_at_an_object_of_another_type_is_refused(self, attrs):
        with pytest.raises(APDUError):
            typed_contract(app(), image_of(write(4, 16, **attrs)))

    def test_a_target_without_any_object_is_refused(self):
        op = write(0, 51)
        op['attributes'] = {'PropId': '51'}

        with pytest.raises(APDUError):
            typed_contract(app(), image_of(op))

    def test_an_object_type_attribute_names_the_type_directly(self):
        op = write(0, 51)
        op['attributes'] = {'ObjType': '0', 'PropId': '51'}

        assert typed_contract(app(), image_of(op))['properties'][0, 51] == {'pdt': 2, 'width': 1}

    @pytest.mark.parametrize(('obj', 'pid', 'kind'), [(0, 51, '3'), (4, 16, '0'), (4, 16, '9')])
    def test_a_wrong_object_type_attribute_is_refused(self, obj, pid, kind):
        op = write(obj, pid)
        op['attributes'] = {'ObjType': kind, 'PropId': str(pid)}

        with pytest.raises(APDUError):
            typed_contract(app(), image_of(op))

    def test_an_object_type_attribute_of_the_third_kind_serves_object_4(self):
        op = write(4, 16)
        op['attributes'] = {'ObjType': '3', 'PropId': '16'}

        assert typed_contract(app(), image_of(op))['properties'][4, 16] == {'pdt': 2, 'width': 1}


class TestOtherOperations:
    def test_the_other_operations_stay_with_the_resource_contract(self):
        contract = typed_contract(app(), image_of(write(0, 51), write(4, 13, 1)))

        assert contract['properties'][4, 13] == {'pdt': 21, 'width': 5}
        assert contract['properties'][0, 51] == {'pdt': 2, 'width': 1}

    def test_the_other_operations_must_still_be_valid(self):
        with pytest.raises(APDUError):
            typed_contract(app(), image_of(write(0, 51), write(3, 99, 1)))

    def test_an_operation_without_property_request_is_left_to_the_resource_contract(self):
        op = {'operation': 'LdCtrlConnect', 'index': 0, 'attributes': {}}

        contract = typed_contract(app(), image_of(op, write(0, 51, 1)))

        assert (0, 51) in contract['properties']

    def test_a_plan_without_standard_properties_gives_the_resource_contract(self):
        image = image_of(write(4, 13))

        contract = typed_contract(app(), image)
        expected = profile_contract(app(), image)

        assert {k: v for k, v in contract.items() if k != 'supports_memory_verify_mode'} == expected

    def test_an_empty_plan_gives_an_empty_contract(self):
        contract = typed_contract(app(), image_of())

        assert contract['types'] == {} and contract['properties'] == {}

    def test_the_contract_keeps_the_fields_of_the_resource_contract(self):
        contract = typed_contract(app(), image_of(write(0, 51)))

        assert contract['mcb_crc_owner'] == 'device_on_loaded' and contract['lsms'] == []

    def test_the_input_image_is_not_changed(self):
        image = image_of(write(0, 51), write(4, 13, 1))
        before = copy.deepcopy(image)

        typed_contract(app(), image)

        assert image == before

    def test_a_standard_key_at_another_object_is_not_a_standard_property(self):
        with pytest.raises(APDUError):
            typed_contract(app(), image_of(write(3, 51)))


class TestVerifyMode:
    def with_features(self, monkeypatch, features):
        monkeypatch.setattr(module, 'profile_for_application', lambda app: SimpleNamespace(features=features))

    def test_the_mask_feature_selects_the_verify_mode(self):
        assert typed_contract(app(), image_of())['supports_memory_verify_mode'] is True

    def test_a_feature_value_of_1_supports_it(self, monkeypatch):
        self.with_features(monkeypatch, {'VerifyMode': '1'})

        assert typed_contract(app(), image_of())['supports_memory_verify_mode'] is True

    @pytest.mark.parametrize('features', [{}, {'VerifyMode': '0'}, {'VerifyMode': 1}, {'VerifyMode': ''},
                                          {'VerifyMode': 'true'}, {'Other': '1'}], ids=repr)
    def test_any_other_feature_value_does_not(self, monkeypatch, features):
        self.with_features(monkeypatch, features)

        assert typed_contract(app(), image_of())['supports_memory_verify_mode'] is False
