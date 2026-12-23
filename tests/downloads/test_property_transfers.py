"""Whole-element property transfers: the data of an operation, the write plan and the write with bit preservation."""
import asyncio

import pytest

from configuration.conftest import refused
from downloads.resource_images import BIG, SMALL, FakeEngine, attrs, op, write_operation
from knxplain.downloads.property_transfers import (comparison_data, data_bytes, declaration, plan_write,
                                                   write_property)
from knxplain.downloads.runtime import PropertyAccessError, PropertyDataLengthError
from knxplain.transport.apdu import APDUError

CONTRACT = {'properties': {(0, 52): {'pdt': 2, 'width': 1}}}
MCB = bytes.fromhex('00000010' '00' '00' '1234')


def write(engine, operation):
    asyncio.run(write_property(engine, operation))


class TestDataBytes:
    def test_the_prepared_data_wins_over_the_inline_data(self):
        assert data_bytes(op('x', prepared_data_hex='0102', inline_data_hex='ff')) == b'\x01\x02'

    def test_the_inline_data_is_used_without_prepared_data(self):
        assert data_bytes(op('x', inline_data_hex='0a')) == b'\x0a'

    def test_empty_prepared_data_is_data_and_not_a_missing_value(self):
        assert data_bytes(op('x', prepared_data_hex='', inline_data_hex='ff')) == b''

    def test_an_operation_without_data_is_refused(self):
        with pytest.raises(APDUError):
            data_bytes(op('x'))


class TestComparisonData:
    def test_without_masks_every_bit_is_compared(self):
        operation = op('x', prepared_data_hex='0102')

        assert comparison_data(operation) == (b'\x01\x02', b'\xff\xff')

    def test_the_compare_mask_of_the_attributes_and_the_write_mask_are_combined(self):
        operation = op('x', {'Mask': 'f0ff'}, prepared_data_hex='0102', write_mask_hex='3cff')

        assert comparison_data(operation) == (b'\x01\x02', b'\x30\xff')

    def test_the_prepared_attributes_replace_the_original_attributes(self):
        operation = op('x', {'Mask': '0000'}, prepared_attributes={'Mask': 'ff0f'}, prepared_data_hex='0102')

        assert comparison_data(operation)[1] == b'\xff\x0f'

    def test_the_prepared_mask_wins_over_the_mask_attribute(self):
        operation = op('x', {'Mask': '0000'}, prepared_mask_hex='0ff0', prepared_data_hex='0102')

        assert comparison_data(operation)[1] == b'\x0f\xf0'

    def test_a_compare_mask_of_another_width_is_refused(self):
        with pytest.raises(APDUError):
            comparison_data(op('x', {'Mask': 'ff'}, prepared_data_hex='0102'))

    def test_a_write_mask_of_another_width_is_refused_with_a_translated_text(self):
        with refused():
            comparison_data(op('x', prepared_data_hex='0102', write_mask_hex='ff'))

    def test_the_data_is_required(self):
        with pytest.raises(APDUError):
            comparison_data(op('x'))


class TestPlanWrite:
    def test_a_write_becomes_requests_with_the_full_mask(self):
        operation = write_operation(b'\x01\x02\x03')

        requests, mask = plan_write(operation, CONTRACT, BIG)

        assert mask == b'\xff\xff\xff'
        assert [(r['start_index'], r['count'], r['data']) for r in requests] == [(1, 3, b'\x01\x02\x03')]

    def test_the_write_mask_of_the_operation_is_returned(self):
        operation = write_operation(b'\x01\x02', mask=b'\x0f\xff')

        assert plan_write(operation, CONTRACT, BIG)[1] == b'\x0f\xff'

    def test_the_budget_of_the_path_splits_the_elements_into_requests(self):
        operation = write_operation(bytes(range(12)), start_index=5)

        requests, _ = plan_write(operation, CONTRACT, SMALL)

        assert [(r['start_index'], r['count']) for r in requests] == [(5, 10), (15, 2)]

    def test_a_control_property_needs_an_atomic_load_event(self):
        contract = {'properties': {(0, 52): {'pdt': 0, 'width': 10}}}

        with pytest.raises(APDUError):
            plan_write(write_operation(bytes(10), count=1), contract, BIG)

    def test_the_datatype_after_the_control_datatype_is_an_ordinary_property(self):
        contract = {'properties': {(0, 52): {'pdt': 1, 'width': 1}}}

        assert len(plan_write(write_operation(b'\x01'), contract, BIG)[0]) == 1

    @pytest.mark.parametrize('property_id', [5, 6, 27])
    def test_a_device_generated_property_cannot_use_a_write_mask(self, property_id):
        contract = {'properties': {(0, property_id): {'pdt': 2, 'width': 1}}}
        operation = write_operation(b'\x01', property_id=property_id, mask=b'\xff')

        with pytest.raises(APDUError):
            plan_write(operation, contract, BIG)

    @pytest.mark.parametrize('property_id', [5, 6, 27])
    def test_a_device_generated_property_can_be_written_without_a_mask(self, property_id):
        contract = {'properties': {(0, property_id): {'pdt': 2, 'width': 1}}}

        requests, mask = plan_write(write_operation(b'\x01', property_id=property_id), contract, BIG)

        assert len(requests) == 1 and mask == b'\xff'

    @pytest.mark.parametrize('property_id', [4, 7, 26, 28, 52])
    def test_any_other_property_can_use_a_write_mask(self, property_id):
        contract = {'properties': {(0, property_id): {'pdt': 2, 'width': 1}}}

        assert plan_write(write_operation(b'\x01', property_id=property_id, mask=b'\x0f'), contract, BIG)[1] == b'\x0f'

    def test_an_atomic_property_must_fit_into_one_request(self):
        contract = {'properties': {(0, 52): {'pdt': 2, 'width': 1, 'atomic': True}}}

        assert len(plan_write(write_operation(bytes(10)), contract, SMALL)[0]) == 1
        with pytest.raises(APDUError):
            plan_write(write_operation(bytes(11)), contract, SMALL)

    def test_a_property_is_not_atomic_unless_the_contract_says_so(self):
        assert len(plan_write(write_operation(bytes(11)), CONTRACT, SMALL)[0]) == 2

    def test_data_of_another_width_than_the_contract_is_refused(self):
        contract = {'properties': {(0, 52): {'pdt': 4, 'width': 2}}}

        with pytest.raises(APDUError):
            plan_write(write_operation(b'\x01\x02\x03', count=2), contract, BIG)

    def test_the_wire_checks_use_the_given_capacity(self):
        with pytest.raises(APDUError):
            plan_write(write_operation(b'\x01'), CONTRACT, 'capacity')


class TestWriteProperty:
    def test_the_elements_are_written_and_read_back(self):
        engine = FakeEngine()

        write(engine, write_operation(b'\x01\x02\x03', start_index=4))

        assert [engine.device[0, 52, i] for i in (4, 5, 6)] == [b'\x01', b'\x02', b'\x03']
        assert engine.calls[0][0] == 'WriteProperty'
        assert engine.calls[0][2] == {'object_index': 0, 'property_id': 52, 'start_index': 4, 'count': 3,
                                      'data': b'\x01\x02\x03'}
        assert engine.reads == [(0, 52, 4, 3, b'\x01\x02\x03')]

    def test_the_report_names_the_write_and_its_completed_chunks(self):
        engine = FakeEngine()

        write(engine, write_operation(bytes(range(1, 13)), count=12, start_index=1))

        assert engine.report['property_writes'] == [
            {'operation_index': 7, 'object_index': 0, 'property_id': 52, 'count': 12, 'completed_chunks': 1,
             'completed': True}]

    def test_the_chunks_of_a_short_path_are_written_one_by_one(self):
        engine = FakeEngine(capacity=SMALL)

        write(engine, write_operation(bytes(range(1, 13))))

        assert [(c[2]['start_index'], c[2]['count']) for c in engine.calls] == [(1, 10), (11, 2)]
        assert engine.report['property_writes'][0]['completed_chunks'] == 2
        assert [engine.device[0, 52, i] for i in range(1, 13)] == [bytes([i]) for i in range(1, 13)]

    def test_every_element_is_remembered_for_a_reconnect(self):
        engine = FakeEngine(pdt=4)
        engine.contract['properties'][0, 52] = {'pdt': 4, 'width': 2}

        write(engine, write_operation(b'\x00\x01\x00\x02', count=2, start_index=3))

        assert engine.written_properties == {(0, 52, 3): b'\x00\x01', (0, 52, 4): b'\x00\x02'}

    def test_the_logical_object_is_translated_to_the_runtime_object(self):
        engine = FakeEngine(object_index=5)

        write(engine, write_operation(b'\x01'))

        assert engine.calls[0][2]['object_index'] == 5 and (5, 52, 1) in engine.device

    def test_an_element_with_a_zero_mask_is_not_written(self):
        engine = FakeEngine()

        write(engine, write_operation(b'\x01\x02\x03', mask=b'\xff\x00\xff'))

        assert [(c[2]['start_index'], c[2]['count']) for c in engine.calls] == [(1, 1), (3, 1)]
        assert (0, 52, 2) not in engine.device
        assert engine.report['property_writes'][0]['completed_chunks'] == 2
        assert engine.written_properties == {(0, 52, 1): b'\x01', (0, 52, 3): b'\x03'}

    def test_a_run_after_a_zero_element_is_remembered_at_its_own_indexes(self):
        engine = FakeEngine()

        write(engine, write_operation(b'\x01\x02\x03', mask=b'\x00\xff\xff', start_index=4))

        assert engine.written_properties == {(0, 52, 5): b'\x02', (0, 52, 6): b'\x03'}

    def test_the_baseline_of_a_run_covers_all_its_elements(self):
        engine = FakeEngine(device={(0, 52, 2): b'\xa0', (0, 52, 3): b'\x0b'})

        write(engine, write_operation(b'\xff\xff\xff', mask=b'\x00\x0f\xf0'))

        assert engine.reads[0] == (0, 52, 2, 2, None)
        assert engine.device[0, 52, 2] == b'\xaf' and engine.device[0, 52, 3] == b'\xfb'

    def test_a_run_of_elements_with_a_mask_is_written_in_one_call(self):
        engine = FakeEngine()

        write(engine, write_operation(b'\x01\x02\x03\x04', mask=b'\xff\xff\x00\xff'))

        assert [(c[2]['start_index'], c[2]['count'], c[2]['data']) for c in engine.calls] == [
            (1, 2, b'\x01\x02'), (4, 1, b'\x04')]

    def test_a_zero_run_at_the_start_and_end_moves_the_written_range(self):
        engine = FakeEngine()

        write(engine, write_operation(b'\x01\x02\x03\x04', mask=b'\x00\xff\xff\x00'))

        assert [(c[2]['start_index'], c[2]['count']) for c in engine.calls] == [(2, 2)]

    def test_a_write_without_any_mask_bit_sends_nothing(self):
        engine = FakeEngine()

        write(engine, write_operation(b'\x01\x02', mask=b'\x00\x00'))

        assert engine.calls == [] and engine.reads == []
        assert engine.report['property_writes'][0]['completed'] is True

    def test_the_bits_outside_the_mask_keep_the_value_of_a_fresh_read(self):
        engine = FakeEngine(device={(0, 52, 1): b'\xa5'})

        write(engine, write_operation(b'\xff', mask=b'\x0f'))

        assert engine.device[0, 52, 1] == b'\xaf'
        assert engine.reads[0] == (0, 52, 1, 1, None) and engine.reads[1] == (0, 52, 1, 1, b'\xaf')

    def test_a_full_mask_needs_no_baseline_read(self):
        engine = FakeEngine()

        write(engine, write_operation(b'\x01\x02'))

        assert [r[4] is None for r in engine.reads] == [False]

    def test_the_mask_of_a_later_chunk_follows_the_chunk_and_not_the_first_elements(self):
        engine = FakeEngine(capacity=SMALL, device={(0, 52, 12): b'\x00'})
        mask = b'\xff' * 10 + b'\x00\x0f'

        write(engine, write_operation(bytes([0xff] * 12), mask=mask))

        assert [(c[2]['start_index'], c[2]['count']) for c in engine.calls] == [(1, 10), (12, 1)]
        assert engine.device[0, 52, 12] == b'\x0f' and (0, 52, 11) not in engine.device

    def test_a_mask_bit_in_any_byte_of_a_wide_element_selects_the_element(self):
        engine = FakeEngine(pdt=4, device={(0, 52, 1): b'\x12\x34'})
        engine.contract['properties'][0, 52] = {'pdt': 4, 'width': 2}

        write(engine, write_operation(b'\xff\xff\xff\xff', count=2, mask=b'\x00\xf0\x00\x00'))

        assert engine.device[0, 52, 1] == b'\x12\xf4'
        assert (0, 52, 2) not in engine.device

    def test_the_mask_offset_of_a_wide_element_uses_the_element_width(self):
        engine = FakeEngine(pdt=4)
        engine.contract['properties'][0, 52] = {'pdt': 4, 'width': 2}

        write(engine, write_operation(b'\x11\x11\x22\x22\x33\x33', count=3, mask=b'\xff\xff\x00\x00\xff\xff'))

        assert [(c[2]['start_index'], c[2]['data']) for c in engine.calls] == [(1, b'\x11\x11'), (3, b'\x33\x33')]

    def test_a_property_that_is_not_writable_is_refused_before_any_call(self):
        engine = FakeEngine(writable=False)

        with pytest.raises(APDUError):
            write(engine, write_operation(b'\x01'))

        assert engine.calls == []

    def test_a_session_level_below_the_write_level_is_refused(self):
        engine = FakeEngine(write_level=1, session_level=2)

        with pytest.raises(PropertyAccessError):
            write(engine, write_operation(b'\x01'))

        assert engine.calls == []

    def test_a_write_beyond_the_described_capacity_is_refused(self):
        engine = FakeEngine(max_count=2)

        with pytest.raises(APDUError):
            write(engine, write_operation(b'\x01\x02\x03'))

        assert engine.calls == []

    def test_the_data_must_match_the_described_element_width(self):
        engine = FakeEngine(pdt=4)

        with pytest.raises(PropertyDataLengthError):
            write(engine, write_operation(b'\x01\x02\x03', count=3))

    def test_a_read_back_that_differs_stops_the_write(self):
        engine = FakeEngine()

        async def lying_call(service, expected=None, **fields):
            engine.calls.append((service, expected, fields))
            return fields['data']

        engine.call = lying_call

        with pytest.raises(ValueError):
            write(engine, write_operation(b'\x01'))

        assert engine.report['property_writes'][0]['completed'] is False


class TestPartialWriteOfTheProgramIdentity:
    def engine(self, stored, **options):
        engine = FakeEngine(partial_context=object(), device={(0, 13, 1): stored}, **options)
        engine.contract['properties'][0, 13] = {'pdt': 2, 'width': 1}
        engine.add_description(0, 13, pdt=2)
        return engine

    def test_an_unchanged_identity_is_skipped_and_reported(self):
        engine = self.engine(b'\x05')

        write(engine, write_operation(b'\x05', property_id=13))

        assert engine.calls == []
        assert engine.report['skipped_unchanged_properties'] == [
            {'object_index': 0, 'property_id': 13, 'start_index': 1, 'count': 1, 'data_hex': '05',
             'source': 'fresh_equal_read; local no-op policy'}]
        assert engine.written_properties == {} and engine.report['property_writes'][0]['completed_chunks'] == 0

    def test_a_changed_identity_is_written(self):
        engine = self.engine(b'\x04')

        write(engine, write_operation(b'\x05', property_id=13))

        assert [c[0] for c in engine.calls] == ['WriteProperty'] and engine.device[0, 13, 1] == b'\x05'
        assert engine.report['skipped_unchanged_properties'] == []

    def test_every_run_decides_for_itself_whether_it_is_unchanged(self):
        engine = self.engine(b'\x01')
        engine.device[0, 13, 3] = b'\x09'

        write(engine, write_operation(b'\x01\x02\x03', property_id=13, mask=b'\xff\x00\xff'))

        assert [c[2]['start_index'] for c in engine.calls] == [3]
        assert [e['data_hex'] for e in engine.report['skipped_unchanged_properties']] == ['01']

    def test_the_comparison_reads_exactly_the_elements_of_the_run(self):
        engine = self.engine(b'\x00')
        engine.device[0, 13, 2], engine.device[0, 13, 3] = b'\x02', b'\x03'

        write(engine, write_operation(b'\x01\x02\x03', property_id=13, mask=b'\x00\xff\xff'))

        assert engine.reads[0] == (0, 13, 2, 2, None)
        assert engine.calls == []
        assert [e['data_hex'] for e in engine.report['skipped_unchanged_properties']] == ['0203']

    def test_another_property_is_written_even_when_it_holds_the_value(self):
        engine = FakeEngine(partial_context=object(), device={(0, 52, 1): b'\x05'})

        write(engine, write_operation(b'\x05'))

        assert [c[0] for c in engine.calls] == ['WriteProperty']

    def test_without_a_partial_context_an_equal_identity_is_written_again(self):
        engine = FakeEngine(device={(0, 13, 1): b'\x05'})
        engine.contract['properties'][0, 13] = {'pdt': 2, 'width': 1}
        engine.add_description(0, 13, pdt=2)

        write(engine, write_operation(b'\x05', property_id=13))

        assert [c[0] for c in engine.calls] == ['WriteProperty']


class TestMcbWrittenByTheDevice:
    def engine(self, confirmation=MCB, owner='device_on_loaded', **options):
        engine = FakeEngine(confirmation=confirmation, contract={'mcb_crc_owner': owner}, **options)
        engine.contract['properties'][0, 27] = {'pdt': 24, 'width': 8}
        engine.add_description(0, 27, pdt=24)
        return engine

    def operation(self, raw=MCB, **attributes):
        operation = write_operation(raw, property_id=27, count=1)
        operation['attributes'].update(attributes)
        return operation

    def test_the_device_computes_the_crc_so_the_write_expects_no_echo(self):
        engine = self.engine()

        write(engine, self.operation())

        assert engine.calls[0][1] is None and engine.reads == []

    def test_a_confirmation_with_another_crc_is_accepted(self):
        engine = self.engine(confirmation=MCB[:6] + b'\xab\xcd')

        write(engine, self.operation())

        assert engine.written_properties == {(0, 27, 1): MCB}

    def test_a_confirmation_with_other_descriptors_is_refused(self):
        engine = self.engine(confirmation=bytes.fromhex('00000020' '00' '00' '1234'))

        with refused():
            write(engine, self.operation())

    def test_the_verify_attribute_reads_back_all_descriptors_of_the_write(self):
        engine = self.engine(confirmation=MCB + MCB)
        engine.device[0, 27, 1] = MCB
        engine.device[0, 27, 2] = MCB
        operation = write_operation(MCB + MCB, property_id=27, count=2)
        operation['attributes']['Verify'] = 'true'

        write(engine, operation)

        assert engine.reads[0][:4] == (0, 27, 1, 2)

    def test_the_verify_attribute_reads_the_descriptors_back(self):
        engine = self.engine()
        engine.device[0, 27, 1] = MCB[:6] + b'\x55\x66'

        write(engine, self.operation(Verify='true'))

        assert len(engine.reads) == 1 and engine.reads[0][:4] == (0, 27, 1, 1)

    def test_a_read_back_with_other_descriptors_is_refused(self):
        engine = self.engine()

        async def other_read(obj, pid, start=1, count=1, expected=None):
            return bytes.fromhex('00000030' '00' '00' '1234')

        engine.prop = other_read

        with refused():
            write(engine, self.operation(Verify='true'))

    @pytest.mark.parametrize('attributes', ['', 'Verify=false', 'Verify=True'])
    def test_without_the_verify_attribute_nothing_is_read_back(self, attributes):
        engine = self.engine()

        write(engine, self.operation(**attrs(attributes)))

        assert engine.reads == []

    def test_the_crc_belongs_to_the_device_only_for_the_named_owner(self):
        engine = self.engine(owner='host')

        write(engine, self.operation())

        assert engine.calls[0][1] == MCB and engine.reads[0][4] == MCB

    def test_only_property_27_is_computed_by_the_device(self):
        engine = FakeEngine(contract={'mcb_crc_owner': 'device_on_loaded'})

        write(engine, write_operation(b'\x01'))

        assert engine.calls[0][1] == b'\x01'


class TestDeclaration:
    TYPES = {0: 0, 1: 9, 2: 9, 3: 4}

    def attrs(self, **changes):
        return {'PropType': 'PDT_UNSIGNED_CHAR', 'ObjIdx': '1', 'PropId': '52', 'Writable': 'true',
                'MaxElements': '8', 'ReadAccess': '2', 'WriteAccess': '3'} | changes

    def test_the_declaration_describes_the_property_of_the_object(self):
        (desc,) = declaration(self.attrs(), self.TYPES)

        assert (desc.object_index, desc.property_id, desc.property_index, desc.pdt) == (1, 52, 0, 2)
        assert (desc.writable, desc.max_count, desc.read_level, desc.write_level) == (True, 8, 2, 3)

    def test_a_property_that_is_not_writable_stays_read_only(self):
        (desc,) = declaration(self.attrs(Writable='false'), self.TYPES)

        assert desc.writable is False

    def test_an_object_type_declares_every_object_of_that_type_in_order(self):
        attributes = self.attrs(ObjType='9')
        del attributes['ObjIdx']

        result = declaration(attributes, self.TYPES)

        assert [d.object_index for d in result] == [1, 2]

    def test_an_object_type_without_an_object_is_refused(self):
        attributes = self.attrs(ObjType='7')
        del attributes['ObjIdx']

        with pytest.raises(APDUError):
            declaration(attributes, self.TYPES)

    def test_an_index_and_a_type_together_are_refused(self):
        with pytest.raises(APDUError):
            declaration(self.attrs(ObjType='9'), self.TYPES)

    def test_an_object_that_the_device_does_not_have_is_refused(self):
        with pytest.raises(APDUError):
            declaration(self.attrs(ObjIdx='8'), self.TYPES)

    @pytest.mark.parametrize('flag', ['True', 'yes', '1', ''])
    def test_a_write_flag_that_is_no_boolean_text_is_refused(self, flag):
        with pytest.raises(APDUError):
            declaration(self.attrs(Writable=flag), self.TYPES)

    def test_a_missing_write_flag_is_refused(self):
        attributes = self.attrs()
        del attributes['Writable']

        with pytest.raises(APDUError):
            declaration(attributes, self.TYPES)

    @pytest.mark.parametrize('token', ['PDT_NOT_THERE', 'pdt_unsigned_char', None])
    def test_a_datatype_that_is_not_supported_is_refused_with_a_translated_text(self, token):
        attributes = self.attrs()
        if token is None:
            del attributes['PropType']
        else:
            attributes['PropType'] = token

        with refused():
            declaration(attributes, self.TYPES)

    def test_a_datatype_without_a_fixed_width_is_refused(self):
        with pytest.raises(APDUError):
            declaration(self.attrs(PropType='PDT_VARIABLE_LENGTH'), self.TYPES)

    def test_a_property_with_one_element_is_valid(self):
        (desc,) = declaration(self.attrs(MaxElements='1'), self.TYPES)

        assert desc.max_count == 1

    def test_a_property_without_elements_is_refused(self):
        with pytest.raises(APDUError):
            declaration(self.attrs(MaxElements='0'), self.TYPES)

    @pytest.mark.parametrize('name', ['PropId', 'MaxElements', 'ReadAccess', 'WriteAccess'])
    def test_a_missing_number_is_refused_with_a_translated_text(self, name):
        attributes = self.attrs()
        del attributes[name]

        with refused():
            declaration(attributes, self.TYPES)

    @pytest.mark.parametrize(('name', 'limit'), [('PropId', 255), ('MaxElements', 4095), ('ReadAccess', 15),
                                                 ('WriteAccess', 15)])
    def test_every_number_has_its_limit(self, name, limit):
        assert declaration(self.attrs(**{name: str(limit)}), self.TYPES)
        with refused():
            declaration(self.attrs(**{name: str(limit + 1)}), self.TYPES)

    def test_an_object_type_over_its_limit_is_refused(self):
        attributes = self.attrs(ObjType='65536')
        del attributes['ObjIdx']

        with refused():
            declaration(attributes, self.TYPES)

    def test_the_highest_object_type_is_accepted_as_a_target(self):
        attributes = self.attrs(ObjType='65535')
        del attributes['ObjIdx']

        with pytest.raises(APDUError):
            declaration(attributes, self.TYPES)  # valid number, but no object has this type
