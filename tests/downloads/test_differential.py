"""Immutable difference baselines and reviewable sparse transfer decisions (no transfer, no device)."""
import copy
import hashlib
import json

import pytest

from configuration.conftest import refused
from downloads.ids import safe_id
from downloads.partial_images import (DEVICE_ID, absolute_transfer, difference_image, property_row, resource_segment,
                                      session)
from knxplain.downloads.differential import (baseline_state, difference_plan, digest, load_state, resources,
                                              save_state, validate_state)
from knxplain.transport.apdu import APDUError

PARAMETERS = bytes.fromhex('01020304')
GROUPS = bytes.fromhex('0102')


def state_of(image, *, device=DEVICE_ID, context=None, **options):
    return baseline_state(image, device_id=device, session=context or session(), **options)


def signed(state):
    """The state with its digest made again, so that only the field under test is wrong."""
    body = {k: v for k, v in state.items() if k != 'sha256'}
    return body | {'sha256': digest(body)}


def plan_for(image, state, **options):
    return difference_plan(image, state, device_id=DEVICE_ID, session=session(), **options)


def with_resource_bytes(image, index, raw):
    """A copy of the image whose relative resource `index` carries other bytes (the reading stays the same)."""
    changed = copy.deepcopy(image)
    row = changed['download_resources']['relative_segments'][index]
    row.update(data_hex=raw.hex(), size=len(raw))
    return changed


class TestDigest:
    def test_the_digest_is_the_sha256_of_the_compact_sorted_json(self):
        expected = hashlib.sha256(b'{"a":[2,{"c":3,"d":4}],"b":1}').hexdigest()

        assert digest({'b': 1, 'a': [2, {'d': 4, 'c': 3}]}) == expected

    def test_the_order_of_the_keys_does_not_matter(self):
        assert digest({'a': 1, 'b': 2}) == digest({'b': 2, 'a': 1})

    def test_a_different_value_gives_a_different_digest(self):
        assert digest({'a': 1}) != digest({'a': 2})


class TestResources:
    def test_a_relative_segment_is_keyed_by_object_and_offset(self):
        image = difference_image(relative=[resource_segment(4, PARAMETERS, offset=8)])

        assert resources(image) == [{'key': ['relative', 4, 8], 'data_hex': '01020304',
                                     'write_mask_hex': 'ffffffff'}]

    def test_a_relative_segment_without_offset_lies_at_0(self):
        image = difference_image(relative=[resource_segment(4, PARAMETERS)])
        del image['download_resources']['relative_segments'][0]['offset']

        assert resources(image)[0]['key'] == ['relative', 4, 0]

    def test_an_absolute_transfer_is_keyed_by_its_address(self):
        image = difference_image(absolute=[absolute_transfer(0x1234, b'\x05\x06')])

        assert resources(image) == [{'key': ['absolute', 0x1234], 'data_hex': '0506', 'write_mask_hex': 'ffff'}]

    def test_a_write_mask_is_carried_along(self):
        image = difference_image(relative=[resource_segment(4, PARAMETERS, mask=bytes.fromhex('00ff00ff'))],
                                 absolute=[absolute_transfer(8, b'\x01\x02', mask=bytes.fromhex('ff00'))])

        assert {tuple(r['key']): r['write_mask_hex'] for r in resources(image)} == {
            ('relative', 4, 0): '00ff00ff', ('absolute', 8): 'ff00'}

    def test_a_property_is_keyed_by_object_property_and_start_index(self):
        image = difference_image(properties=[property_row(2, 9, b'\xaa\xbb', start_index=3)])

        assert resources(image) == [{'key': ['property', 2, 9, 3], 'data_hex': 'aabb', 'write_mask_hex': 'ffff'}]

    def test_a_property_without_start_index_starts_at_1(self):
        image = difference_image(properties=[property_row(2, 9, b'\xaa')])

        assert resources(image)[0]['key'] == ['property', 2, 9, 1]

    def test_the_hex_of_a_property_is_normalised_to_lower_case(self):
        image = difference_image(properties=[property_row(2, 9, b'\xab')])
        image['properties'][0]['data_hex'] = 'AB'

        assert resources(image)[0]['data_hex'] == 'ab'

    @pytest.mark.parametrize('pid', [5, 6, 27])
    def test_the_state_properties_are_not_resources(self, pid):
        image = difference_image(properties=[property_row(2, pid, b'\x01')])

        assert resources(image) == []

    def test_a_state_property_does_not_hide_the_properties_after_it(self):
        image = difference_image(properties=[property_row(2, 5, b'\x01'), property_row(2, 9, b'\x02'),
                                             property_row(2, 27, b'\x03'), property_row(2, 10, b'\x04')])

        assert [r['key'] for r in resources(image)] == [['property', 2, 10, 1], ['property', 2, 9, 1]]

    @pytest.mark.parametrize('pid', [4, 7, 26, 28])
    def test_the_neighbours_of_the_state_properties_are_resources(self, pid):
        image = difference_image(properties=[property_row(2, pid, b'\x01')])

        assert len(resources(image)) == 1

    def test_an_image_without_resources_gives_an_empty_list(self):
        assert resources({}) == []

    def test_the_resources_are_sorted_by_their_key_text(self):
        image = difference_image(relative=[resource_segment(4, b'\x01'), resource_segment(1, b'\x02')],
                                 absolute=[absolute_transfer(9, b'\x03')], properties=[property_row(2, 9, b'\x04')])

        assert [r['key'] for r in resources(image)] == [['absolute', 9], ['property', 2, 9, 1],
                                                        ['relative', 1, 0], ['relative', 4, 0]]

    def test_the_input_is_not_changed(self):
        image = difference_image(relative=[resource_segment(4, PARAMETERS)])
        before = copy.deepcopy(image)

        resources(image)

        assert image == before

    def test_a_mask_of_the_wrong_size_is_refused(self):
        image = difference_image(relative=[resource_segment(4, PARAMETERS, mask=b'\xff')])
        image['download_resources']['relative_segments'][0]['write_mask_hex'] = 'ff'

        with refused():
            resources(image)

    def test_a_key_that_occurs_twice_is_refused(self):
        image = difference_image(relative=[resource_segment(4, b'\x01'), resource_segment(4, b'\x02')])

        with pytest.raises(APDUError):
            resources(image)

    def test_a_property_that_occurs_twice_is_refused(self):
        image = difference_image(properties=[property_row(2, 9, b'\x01'), property_row(2, 9, b'\x02')])

        with pytest.raises(APDUError):
            resources(image)

    def test_the_same_object_at_other_offsets_is_no_duplicate(self):
        image = difference_image(relative=[resource_segment(4, b'\x01'), resource_segment(4, b'\x02', offset=1)])

        assert len(resources(image)) == 2

    def test_4096_resources_are_allowed(self):
        image = difference_image(absolute=[absolute_transfer(n, b'\x01') for n in range(4096)])

        assert len(resources(image)) == 4096

    def test_4097_resources_are_refused(self):
        image = difference_image(absolute=[absolute_transfer(n, b'\x01') for n in range(4097)])

        with pytest.raises(APDUError):
            resources(image)

    def test_65536_bytes_are_allowed(self):
        image = difference_image(relative=[resource_segment(4, bytes(65536))])

        assert len(resources(image)) == 1

    def test_65537_bytes_are_refused(self):
        image = difference_image(relative=[resource_segment(4, bytes(65537))])

        with pytest.raises(APDUError):
            resources(image)

    def test_the_byte_budget_counts_all_resources_together(self):
        image = difference_image(relative=[resource_segment(4, bytes(40000)), resource_segment(5, bytes(25537))])

        with pytest.raises(APDUError):
            resources(image)

    def test_both_budgets_count_in_the_same_run(self):
        image = difference_image(relative=[resource_segment(4, bytes(65000))],
                                 absolute=[absolute_transfer(n, b'\x01') for n in range(536)])

        assert len(resources(image)) == 537


class TestBaselineState:
    def image(self):
        return difference_image(relative=[resource_segment(4, PARAMETERS), resource_segment(1, GROUPS)],
                                absolute=[absolute_transfer(0x200, b'\x07\x08')],
                                properties=[property_row(2, 9, b'\xaa')])

    def test_the_state_names_device_product_session_capture_and_resources(self):
        image = self.image()

        state = state_of(image)

        assert state['format'] == 'knxplain-difference-baseline'
        assert state['version'] == 1
        assert state['device_id'] == DEVICE_ID
        assert (state['application'], state['product_sha256']) == (image['application'], image['product_sha256'])
        assert state['session'] == session()
        assert state['capture_sha256'] == digest(image['source_snapshot'])
        assert state['resources'] == resources(image)
        assert state['delivery_known'] is True

    def test_the_state_carries_its_own_digest(self):
        state = state_of(self.image())

        assert state['sha256'] == digest({k: v for k, v in state.items() if k != 'sha256'})

    def test_the_state_keeps_its_own_copy_of_the_session(self):
        context = session()
        state = state_of(self.image(), context=context)

        context['apdu_capacity']['request_limit'] = 99

        assert state['session']['apdu_capacity']['request_limit'] == 16

    def test_an_observed_snapshot_replaces_the_one_of_the_image(self):
        image = self.image()
        observed = copy.deepcopy(image['source_snapshot']) | {'finished': 'later'}

        state = state_of(image, observed_snapshot=observed)

        assert state['capture_sha256'] == digest(observed)

    def test_an_empty_observed_snapshot_is_still_the_observed_one(self):
        with pytest.raises(APDUError):
            state_of(self.image(), observed_snapshot={})

    @pytest.mark.parametrize('device', ['', 'AB' * 16, 'ab' * 15, 'ab' * 17, 'zz' * 16, '1.1.5', None, 5],
                             ids=safe_id)
    def test_a_device_without_permanent_identifier_is_refused(self, device):
        with refused():
            state_of(self.image(), device=device)

    @pytest.mark.parametrize('known', [False, None, 1, 'yes'], ids=safe_id)
    def test_an_uncertain_delivery_cannot_establish_a_baseline(self, known):
        with pytest.raises(APDUError):
            state_of(self.image(), delivery_known=known)

    @pytest.mark.parametrize('context', [lambda: None, lambda: [], lambda: 'text', lambda: ()],
                             ids=['none', 'list', 'text', 'tuple'])
    def test_a_session_that_is_no_dict_is_refused(self, context):
        with pytest.raises(APDUError):
            baseline_state(self.image(), device_id=DEVICE_ID, session=context())

    def test_a_session_subclass_is_no_session(self):
        class Mapping(dict):
            pass

        with pytest.raises(APDUError):
            baseline_state(self.image(), device_id=DEVICE_ID, session=Mapping(session()))

    @pytest.mark.parametrize('epoch', [None, '', 0, False])
    def test_a_session_without_connection_epoch_is_refused(self, epoch):
        with pytest.raises(APDUError):
            state_of(self.image(), context=session(connection_epoch=epoch))

    def test_a_session_with_missing_epoch_key_is_refused(self):
        context = session()
        del context['connection_epoch']

        with pytest.raises(APDUError):
            state_of(self.image(), context=context)

    @pytest.mark.parametrize('flag', [False, None, 1, 'true'], ids=safe_id)
    def test_a_session_must_be_simulation_only(self, flag):
        with pytest.raises(APDUError):
            state_of(self.image(), context=session(simulation_only=flag))

    @pytest.mark.parametrize('digest_', [None, '', 5, b'abc'], ids=safe_id)
    def test_a_session_needs_route_evidence(self, digest_):
        with pytest.raises(APDUError):
            state_of(self.image(), context=session(route_evidence_digest=digest_))

    @pytest.mark.parametrize('capacity', [None, 5, 'x', ()], ids=safe_id)
    def test_a_session_needs_a_capacity_record(self, capacity):
        with pytest.raises(APDUError):
            state_of(self.image(), context=session(apdu_capacity=capacity))

    @pytest.mark.parametrize('capacity', [{'request_limit': 1, 'response_limit': 16},
                                          {'request_limit': 16, 'response_limit': 256}], ids=safe_id)
    def test_an_invalid_capacity_is_refused(self, capacity):
        with pytest.raises(APDUError):
            state_of(self.image(), context=session(apdu_capacity=capacity))

    def test_a_capacity_with_an_unknown_field_is_refused(self):
        with pytest.raises(TypeError):
            state_of(self.image(), context=session(apdu_capacity={'request_limit': 16, 'other': 1}))

    @pytest.mark.parametrize('complete', [False, None, 1, 'yes'], ids=safe_id)
    def test_an_incomplete_capture_cannot_establish_a_baseline(self, complete):
        image = self.image()
        image['source_snapshot']['complete'] = complete

        with pytest.raises(APDUError):
            state_of(image)

    @pytest.mark.parametrize('captured', [None, [], 'text'], ids=safe_id)
    def test_a_capture_that_is_no_dict_is_refused(self, captured):
        image = self.image()
        image['source_snapshot'] = captured

        with pytest.raises(APDUError):
            state_of(image)

    def test_a_missing_capture_is_refused(self):
        image = self.image()
        del image['source_snapshot']

        with pytest.raises(APDUError):
            state_of(image)

    def test_bytes_that_differ_from_the_candidate_cannot_establish_a_baseline(self):
        image = self.image()
        image['source_snapshot']['segments'][0]['data_hex'] = '01020305'

        with pytest.raises(APDUError):
            state_of(image)

    def test_a_relative_resource_that_the_capture_lacks_is_refused(self):
        image = self.image()
        image['source_snapshot']['segments'].pop(0)

        with pytest.raises(APDUError):
            state_of(image)

    def test_a_relative_segment_at_another_offset_does_not_match(self):
        image = self.image()
        image['source_snapshot']['segments'][0]['offset'] = 4

        with pytest.raises(APDUError):
            state_of(image)

    def test_a_relative_capture_without_offset_lies_at_offset_0(self):
        image = self.image()
        del image['source_snapshot']['segments'][0]['offset']

        assert state_of(image)['version'] == 1

    def test_an_absolute_resource_needs_every_byte(self):
        image = self.image()
        image['source_snapshot']['segments'][2]['data_hex'] = '07'

        with pytest.raises(APDUError):
            state_of(image)

    def test_an_absolute_resource_may_come_from_several_captured_blocks(self):
        image = self.image()
        image['source_snapshot']['segments'][2:3] = [
            {'kind': 'absolute', 'address': 0x200, 'data_hex': '07'},
            {'kind': 'absolute', 'address': 0x201, 'data_hex': '08'}]

        assert state_of(image)['resources'] == resources(image)

    def test_an_absolute_byte_that_differs_is_refused(self):
        image = self.image()
        image['source_snapshot']['segments'][2]['data_hex'] = '0709'

        with pytest.raises(APDUError):
            state_of(image)

    def test_overlapping_captured_blocks_must_agree(self):
        image = self.image()
        image['source_snapshot']['segments'].append({'address': 0x201, 'data_hex': '09'})

        with pytest.raises(APDUError):
            state_of(image)

    def test_overlapping_captured_blocks_that_agree_are_fine(self):
        image = self.image()
        image['source_snapshot']['segments'].append({'address': 0x201, 'data_hex': '08'})

        assert state_of(image)['version'] == 1

    def test_a_captured_block_without_kind_but_with_address_is_absolute(self):
        image = self.image()
        del image['source_snapshot']['segments'][2]['kind']

        assert state_of(image)['version'] == 1

    def test_a_relative_block_that_has_an_address_is_taken_as_relative(self):
        image = self.image()
        image['source_snapshot']['segments'][0]['address'] = 0x200

        assert state_of(image)['version'] == 1

    def test_a_captured_block_of_unknown_kind_without_address_is_ignored(self):
        image = self.image()
        image['source_snapshot']['segments'].append({'kind': 'other', 'data_hex': 'ff'})

        assert state_of(image)['version'] == 1

    @pytest.mark.parametrize('key', ['table_segments', 'supplemental_segments'])
    def test_table_and_supplemental_segments_count_too(self, key):
        image = difference_image(absolute=[absolute_transfer(0x300, b'\x01\x02')])
        block = image['source_snapshot']['segments'].pop()
        image['source_snapshot'][key] = [block]

        assert state_of(image)['resources'] == resources(image)

    def test_a_property_that_differs_is_refused(self):
        image = self.image()
        image['source_snapshot']['properties'][0]['data_hex'] = 'ab'

        with pytest.raises(APDUError):
            state_of(image)

    def test_a_property_start_index_must_match(self):
        image = self.image()
        image['source_snapshot']['properties'][0]['start_index'] = 2

        with pytest.raises(APDUError):
            state_of(image)

    def test_a_property_of_the_capture_with_the_start_index_is_found(self):
        image = difference_image(properties=[property_row(2, 9, b'\xaa', start_index=3)])

        assert state_of(image)['resources'][0]['key'] == ['property', 2, 9, 3]

    def test_a_capture_without_segment_lists_is_read_as_empty(self):
        image = difference_image(properties=[property_row(2, 9, b'\xaa')])
        del image['source_snapshot']['segments']

        assert state_of(image)['resources'][0]['key'] == ['property', 2, 9, 1]

    def test_a_capture_without_property_list_is_read_as_empty(self):
        image = difference_image(relative=[resource_segment(4, PARAMETERS)])
        del image['source_snapshot']['properties']

        assert state_of(image)['resources'][0]['key'] == ['relative', 4, 0]

    def test_a_capture_that_needs_no_resource_is_fine(self):
        image = difference_image()

        assert state_of(image)['resources'] == []

    def test_the_captured_state_is_not_changed(self):
        image = self.image()
        before = copy.deepcopy(image)

        state_of(image)

        assert image == before


class TestPropertyTables:
    """With property tables the capture holds the table bytes next to the segments, as the formatter writes them."""

    def tables(self, layout, *, association='00010002'):
        return {'layout': layout, 'address_hex': '11050801', 'association_hex': association}

    def image(self, layout, *, object_index=1, raw=None, group=None, **parts):
        """The resource is `raw` of the table of `object_index`; the capture holds only the table fields."""
        raw = raw if raw is not None else (2).to_bytes(2, 'big') + bytes.fromhex('11050801')
        image = difference_image(relative=[resource_segment(object_index, raw)], tables=self.tables(layout, **parts),
                                 group=group)
        image['source_snapshot']['segments'].clear()
        return image

    @pytest.mark.parametrize('layout', ['property', 'property_compact'])
    def test_the_address_table_gets_its_entry_count_in_front(self, layout):
        assert state_of(self.image(layout))['resources'][0]['data_hex'] == '000211050801'

    def test_the_association_table_counts_entries_of_four_bytes(self):
        raw = (2).to_bytes(2, 'big') + bytes.fromhex('00010002' '00030004')

        image = self.image('property', object_index=2, raw=raw, association=raw[2:].hex())

        assert state_of(image)['resources'][0]['key'] == ['relative', 2, 0]

    def test_a_compact_association_table_counts_entries_of_two_bytes(self):
        raw = (4).to_bytes(2, 'big') + bytes.fromhex('00010002' '00030004')

        image = self.image('property_compact', object_index=2, raw=raw, association=raw[2:].hex())

        assert state_of(image)['resources'][0]['key'] == ['relative', 2, 0]

    def test_the_wrong_count_width_does_not_match(self):
        raw = (4).to_bytes(2, 'big') + bytes.fromhex('00010002' '00030004')

        image = self.image('property', object_index=2, raw=raw, association=raw[2:].hex())

        with pytest.raises(APDUError):
            state_of(image)

    def test_the_group_object_table_gets_its_count_in_front(self):
        raw = (3).to_bytes(2, 'big') + bytes.fromhex('aabbcc')

        image = self.image('property', object_index=3, raw=raw, group={'count': 3, 'data_hex': 'aabbcc'})

        assert state_of(image)['resources'][0]['data_hex'] == '0003aabbcc'

    def test_an_empty_group_object_table_adds_nothing(self):
        image = self.image('property', object_index=3, raw=b'\x00\x00', group={})

        with pytest.raises(APDUError):
            state_of(image)

    def test_another_layout_adds_no_table_entries(self):
        with pytest.raises(APDUError):
            state_of(self.image('memory'))

    def test_a_missing_layout_adds_no_table_entries(self):
        image = self.image('property')
        del image['source_snapshot']['tables']['layout']

        with pytest.raises(APDUError):
            state_of(image)

    def test_a_capture_without_tables_is_fine(self):
        image = difference_image(relative=[resource_segment(4, PARAMETERS)])
        image['source_snapshot']['tables'] = None

        assert state_of(image)['version'] == 1

    def test_a_captured_segment_that_differs_is_not_replaced_by_the_table_entry(self):
        image = self.image('property')
        image['source_snapshot']['segments'].append(
            {'kind': 'relative', 'object_reference': 1, 'offset': 0, 'data_hex': 'ffff'})

        with pytest.raises(APDUError):
            state_of(image)

    def test_a_captured_segment_that_agrees_with_the_table_entry_is_fine(self):
        image = self.image('property')
        image['source_snapshot']['segments'].append(
            {'kind': 'relative', 'object_reference': 1, 'offset': 0, 'data_hex': '000211050801'})

        assert state_of(image)['resources'][0]['data_hex'] == '000211050801'

    def test_the_group_table_does_not_replace_a_captured_segment(self):
        raw = (1).to_bytes(2, 'big') + b'\xaa'
        image = self.image('property', object_index=3, raw=raw, group={'count': 1, 'data_hex': 'bb'})
        image['source_snapshot']['segments'].append(
            {'kind': 'relative', 'object_reference': 3, 'offset': 0, 'data_hex': raw.hex()})

        assert state_of(image)['resources'][0]['data_hex'] == raw.hex()


class TestValidateState:
    def state(self):
        return state_of(difference_image(relative=[resource_segment(4, PARAMETERS)]))

    def check(self, state, *, device=DEVICE_ID, context=None):
        return validate_state(state, device_id=device, session=context or session())

    def test_a_state_of_this_device_and_session_is_valid(self):
        assert self.check(self.state()) is None

    @pytest.mark.parametrize('device', ['', 'AB' * 16, None], ids=safe_id)
    def test_a_device_without_permanent_identifier_is_refused(self, device):
        with refused():
            self.check(self.state(), device=device)

    @pytest.mark.parametrize('make', [lambda: None, lambda: [], lambda: 'text'], ids=['none', 'list', 'text'])
    def test_a_state_that_is_no_dict_is_refused(self, make):
        with pytest.raises(APDUError):
            self.check(make())

    @pytest.mark.parametrize(('field', 'value'), [('format', 'other'), ('version', 2), ('version', None)],
                             ids=safe_id)
    def test_another_format_or_version_is_refused(self, field, value):
        with pytest.raises(APDUError):
            self.check(signed(self.state() | {field: value}))

    def test_a_missing_format_is_refused(self):
        state = self.state()
        del state['format']

        with pytest.raises(APDUError):
            self.check(signed(state))

    def test_a_changed_field_breaks_the_digest(self):
        state = self.state() | {'application': 'other'}

        with pytest.raises(APDUError):
            self.check(state)

    def test_a_missing_digest_is_refused(self):
        state = self.state()
        del state['sha256']

        with pytest.raises(APDUError):
            self.check(state)

    def test_another_device_is_refused(self):
        with pytest.raises(APDUError):
            self.check(self.state(), device='cd' * 16)

    def test_another_session_is_refused(self):
        with pytest.raises(APDUError):
            self.check(self.state(), context=session(connection_epoch='epoch-2'))

    @pytest.mark.parametrize('known', [False, None, 1], ids=safe_id)
    def test_an_uncertain_delivery_is_refused(self, known):
        with pytest.raises(APDUError):
            self.check(signed(self.state() | {'delivery_known': known}))

    def test_a_state_without_delivery_flag_is_refused(self):
        state = self.state()
        del state['delivery_known']

        with pytest.raises(APDUError):
            self.check(signed(state))

    @pytest.mark.parametrize('flag', [False, None, 1], ids=safe_id)
    def test_a_physical_session_is_refused(self, flag):
        context = session(simulation_only=flag)
        state = signed(self.state() | {'session': context})

        with pytest.raises(APDUError):
            self.check(state, context=context)

    @pytest.mark.parametrize('capacity', [None, 5, 'x'], ids=safe_id)
    def test_a_session_without_capacity_record_is_refused(self, capacity):
        context = session(apdu_capacity=capacity)
        state = signed(self.state() | {'session': context})

        with pytest.raises(APDUError):
            self.check(state, context=context)

    def test_an_invalid_capacity_is_refused(self):
        context = session(apdu_capacity={'request_limit': 1, 'response_limit': 16})
        state = signed(self.state() | {'session': context})

        with pytest.raises(APDUError):
            self.check(state, context=context)

    def test_the_digest_ignores_the_digest_field_itself(self):
        state = self.state()

        assert state['sha256'] == digest({k: v for k, v in state.items() if k != 'sha256'})


class TestSaveAndLoad:
    def state(self):
        return state_of(difference_image(relative=[resource_segment(4, PARAMETERS)]))

    def test_the_state_is_stored_under_its_device_and_digest(self, tmp_path):
        state = self.state()

        path = save_state(tmp_path, state)

        assert path == tmp_path / DEVICE_ID / (state['sha256'] + '.json')
        assert json.loads(path.read_text()) == state

    def test_the_file_is_sorted_indented_json_with_a_final_newline(self, tmp_path):
        state = self.state()

        text = save_state(tmp_path, state).read_text()

        assert text == json.dumps(state, sort_keys=True, indent=2) + '\n'

    def test_a_missing_directory_is_made_with_its_parents(self, tmp_path):
        path = save_state(tmp_path / 'states' / 'local', self.state())

        assert path.exists()

    def test_the_directory_may_be_given_as_text(self, tmp_path):
        assert save_state(str(tmp_path), self.state()).exists()

    def test_the_same_state_can_be_stored_again(self, tmp_path):
        state = self.state()
        first = save_state(tmp_path, state)
        stamp = first.stat().st_mtime_ns

        second = save_state(tmp_path, state)

        assert second == first
        assert second.stat().st_mtime_ns == stamp

    def test_a_file_with_other_content_is_never_replaced(self, tmp_path):
        state = self.state()
        path = save_state(tmp_path, state)
        path.write_text('{}')

        with pytest.raises(APDUError):
            save_state(tmp_path, state)

        assert path.read_text() == '{}'

    def test_an_invalid_state_is_not_stored(self, tmp_path):
        state = self.state() | {'application': 'tampered'}

        with pytest.raises(APDUError):
            save_state(tmp_path, state)

        assert list(tmp_path.iterdir()) == []

    def test_a_stored_state_can_be_loaded_again(self, tmp_path):
        state = self.state()
        path = save_state(tmp_path, state)

        assert load_state(path, device_id=DEVICE_ID, session=session()) == state

    def test_the_path_may_be_given_as_text(self, tmp_path):
        path = save_state(tmp_path, self.state())

        assert load_state(str(path), device_id=DEVICE_ID, session=session())['device_id'] == DEVICE_ID

    def test_a_state_of_another_session_is_not_loaded(self, tmp_path):
        path = save_state(tmp_path, self.state())

        with pytest.raises(APDUError):
            load_state(path, device_id=DEVICE_ID, session=session(connection_epoch='epoch-2'))

    def test_a_state_of_another_device_is_not_loaded(self, tmp_path):
        path = save_state(tmp_path, self.state())

        with pytest.raises(APDUError):
            load_state(path, device_id='cd' * 16, session=session())

    def padded(self, tmp_path, size):
        path = save_state(tmp_path, self.state())
        raw = path.read_bytes().rstrip(b'\n')
        path.write_bytes(raw + b' ' * (size - len(raw)))
        return path

    def test_a_file_of_2_million_bytes_is_still_read(self, tmp_path):
        path = self.padded(tmp_path, 2_000_000)

        assert load_state(path, device_id=DEVICE_ID, session=session())['device_id'] == DEVICE_ID

    def test_a_larger_file_is_refused_before_it_is_read(self, tmp_path):
        path = self.padded(tmp_path, 2_000_001)

        with pytest.raises(APDUError):
            load_state(path, device_id=DEVICE_ID, session=session())

    def test_a_missing_file_is_an_error(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            load_state(tmp_path / 'none.json', device_id=DEVICE_ID, session=session())


class TestDifferencePlan:
    """Which resources change between the baseline and the candidate decides the download mode."""

    def image(self):
        return difference_image(relative=[resource_segment(4, PARAMETERS), resource_segment(1, GROUPS)],
                                absolute=[absolute_transfer(0x200, b'\x07\x08')],
                                properties=[property_row(2, 9, b'\xaa')])

    def state(self, image=None):
        return state_of(image or self.image())

    def test_an_unchanged_candidate_has_nothing_to_transfer(self):
        image = self.image()

        plan = plan_for(image, self.state(image))

        assert plan['transfers'] == []
        assert plan['mode'] == 'none'
        assert plan['payload_bytes'] == 0

    def test_the_plan_is_reviewable_and_authorizes_nothing(self):
        image = self.image()
        state = self.state(image)

        plan = plan_for(image, state)

        assert plan['baseline_sha256'] == state['sha256']
        assert plan['scope_fixed_at_preview'] is True
        assert plan['fallback_on_invalid_baseline'] is False
        assert plan['write_authorized'] is False

    def test_a_changed_parameter_segment_makes_a_parameter_transfer(self):
        image = self.image()
        changed = with_resource_bytes(image, 0, bytes.fromhex('01020999'))

        plan = plan_for(changed, self.state(image), available_modes=('par',))

        assert plan['mode'] == 'par'
        [transfer] = plan['transfers']
        assert transfer['key'] == ['relative', 4, 0]
        assert transfer['role'] == 'parameters'
        assert transfer['difference_mask_hex'] == '0000ffff'
        assert transfer['payload_bytes'] == 2
        assert transfer['data_hex'] == '01020999'
        assert plan['payload_bytes'] == 2

    @pytest.mark.parametrize('object_index', [1, 2, 3])
    def test_the_tables_of_the_group_objects_are_the_groups_role(self, object_index):
        image = difference_image(relative=[resource_segment(object_index, GROUPS)])
        changed = with_resource_bytes(image, 0, bytes.fromhex('0103'))

        plan = plan_for(changed, self.state(image), available_modes=('grp',))

        assert plan['transfers'][0]['role'] == 'groups'
        assert plan['mode'] == 'grp'

    @pytest.mark.parametrize('object_index', [0, 4, 5])
    def test_another_object_is_a_parameter(self, object_index):
        image = difference_image(relative=[resource_segment(object_index, GROUPS)])
        changed = with_resource_bytes(image, 0, bytes.fromhex('0103'))

        assert plan_for(changed, self.state(image))['transfers'][0]['role'] == 'parameters'

    def test_a_group_key_that_is_not_relative_is_a_parameter(self):
        image = difference_image(absolute=[absolute_transfer(1, b'\x01')])
        changed = copy.deepcopy(image)
        changed['bound_load_plan']['absolute_transfers'][0]['data_hex'] = '02'

        assert plan_for(changed, self.state(image))['transfers'][0]['role'] == 'parameters'

    def test_groups_and_parameters_together_make_both_modes(self):
        image = self.image()
        changed = with_resource_bytes(with_resource_bytes(image, 0, bytes.fromhex('01020305')), 1, b'\x01\x03')

        plan = plan_for(changed, self.state(image), available_modes=('par,grp', 'full'))

        assert plan['mode'] == 'par,grp'
        assert sorted(t['role'] for t in plan['transfers']) == ['groups', 'parameters']

    def test_two_changes_of_one_role_stay_that_role(self):
        image = self.image()
        changed = with_resource_bytes(image, 0, bytes.fromhex('01020305'))
        changed['properties'][0]['data_hex'] = 'bb'

        plan = plan_for(changed, self.state(image), available_modes=('par',))

        assert plan['mode'] == 'par'
        assert len(plan['transfers']) == 2

    def test_a_missing_preferred_mode_falls_back_to_the_full_download(self):
        image = self.image()
        changed = with_resource_bytes(image, 0, bytes.fromhex('01020305'))

        assert plan_for(changed, self.state(image))['mode'] == 'full'

    def test_the_default_mode_set_is_the_full_download_only(self):
        image = self.image()
        changed = with_resource_bytes(image, 1, b'\x01\x03')

        assert plan_for(changed, self.state(image), available_modes=('par', 'full'))['mode'] == 'full'

    def test_without_a_full_download_the_missing_mode_is_refused(self):
        image = self.image()
        changed = with_resource_bytes(image, 0, bytes.fromhex('01020305'))

        with pytest.raises(APDUError):
            plan_for(changed, self.state(image), available_modes=('grp',))

    def test_no_change_needs_no_mode_at_all(self):
        image = self.image()

        assert plan_for(image, self.state(image), available_modes=())['mode'] == 'none'

    def test_no_change_stays_none_even_if_the_mode_list_names_full(self):
        image = self.image()

        assert plan_for(image, self.state(image), available_modes=('full',))['mode'] == 'none'

    def test_the_bytes_that_the_mask_preserves_are_no_difference(self):
        image = difference_image(relative=[resource_segment(4, PARAMETERS, mask=bytes.fromhex('ff00ff00'))])
        changed = copy.deepcopy(image)
        changed['download_resources']['relative_segments'][0]['data_hex'] = '01ff03ff'

        plan = plan_for(changed, self.state(image))

        assert plan['transfers'] == [] and plan['mode'] == 'none'

    def test_a_changed_byte_counts_with_the_mask_value_and_a_preserved_one_with_zero(self):
        image = difference_image(relative=[resource_segment(4, PARAMETERS, mask=bytes.fromhex('0ff00000'))])
        changed = copy.deepcopy(image)
        changed['download_resources']['relative_segments'][0]['data_hex'] = '01f203ff'

        mask = plan_for(changed, self.state(image))['transfers'][0]['difference_mask_hex']

        assert mask == '00f00000'

    def test_only_bits_of_the_write_mask_are_compared(self):
        image = difference_image(relative=[resource_segment(4, b'\x00', mask=b'\x0f')])
        changed = copy.deepcopy(image)
        changed['download_resources']['relative_segments'][0]['data_hex'] = 'f0'

        assert plan_for(changed, self.state(image))['transfers'] == []

    def test_a_changed_bit_inside_the_mask_is_a_difference(self):
        image = difference_image(relative=[resource_segment(4, b'\x00', mask=b'\x0f')])
        changed = copy.deepcopy(image)
        changed['download_resources']['relative_segments'][0]['data_hex'] = '01'

        assert plan_for(changed, self.state(image))['transfers'][0]['difference_mask_hex'] == '0f'

    def test_a_longer_resource_transfers_the_new_bytes_in_full(self):
        image = self.image()
        changed = with_resource_bytes(image, 0, PARAMETERS + b'\x09')

        [transfer] = plan_for(changed, self.state(image), available_modes=('par',))['transfers']

        assert transfer['difference_mask_hex'] == '00000000ff'
        assert transfer['payload_bytes'] == 1

    def test_a_shorter_resource_is_a_transfer_even_without_changed_bytes(self):
        image = self.image()
        changed = with_resource_bytes(image, 0, PARAMETERS[:2])

        [transfer] = plan_for(changed, self.state(image), available_modes=('par',))['transfers']

        assert transfer['payload_bytes'] == 0
        assert transfer['role'] == 'parameters'

    def test_the_payload_is_the_sum_over_all_transfers(self):
        image = self.image()
        changed = with_resource_bytes(with_resource_bytes(image, 0, bytes.fromhex('ff020399')), 1, b'\x01\x03')

        plan = plan_for(changed, self.state(image), available_modes=('par,grp',))

        assert plan['payload_bytes'] == 3

    def test_a_transfer_keeps_the_fields_of_its_resource(self):
        image = self.image()
        changed = with_resource_bytes(image, 0, bytes.fromhex('01020305'))

        [transfer] = plan_for(changed, self.state(image), available_modes=('par',))['transfers']

        assert set(transfer) == {'key', 'data_hex', 'write_mask_hex', 'difference_mask_hex', 'payload_bytes', 'role'}

    def test_another_product_is_refused(self):
        image = self.image()
        state = self.state(image)
        changed = copy.deepcopy(image) | {'product_sha256': 'ef' * 32}

        with pytest.raises(APDUError):
            plan_for(changed, state)

    def test_another_application_is_refused(self):
        image = self.image()
        state = self.state(image)
        changed = copy.deepcopy(image) | {'application': 'other'}

        with pytest.raises(APDUError):
            plan_for(changed, state)

    def test_another_capture_is_refused(self):
        image = self.image()
        state = self.state(image)
        changed = copy.deepcopy(image)
        changed['source_snapshot']['finished'] = 'later'

        with pytest.raises(APDUError):
            plan_for(changed, state)

    def test_an_image_without_capture_is_refused(self):
        image = self.image()
        state = self.state(image)
        changed = copy.deepcopy(image)
        del changed['source_snapshot']

        with pytest.raises(APDUError):
            plan_for(changed, state)

    def test_a_new_resource_without_baseline_is_refused(self):
        image = self.image()
        state = self.state(image)
        changed = copy.deepcopy(image)
        changed['download_resources']['relative_segments'].append(resource_segment(9, b'\x01'))

        with pytest.raises(APDUError):
            plan_for(changed, state)

    def test_a_removed_resource_is_refused(self):
        image = self.image()
        state = self.state(image)
        changed = copy.deepcopy(image)
        changed['download_resources']['relative_segments'].pop()

        with pytest.raises(APDUError):
            plan_for(changed, state)

    def test_a_resource_with_another_key_is_both_new_and_removed(self):
        image = self.image()
        state = self.state(image)
        changed = copy.deepcopy(image)
        changed['download_resources']['relative_segments'][0]['offset'] = 8

        with pytest.raises(APDUError):
            plan_for(changed, state)

    def test_an_invalid_baseline_is_refused_first(self):
        image = self.image()
        state = self.state(image) | {'application': 'tampered'}

        with pytest.raises(APDUError):
            plan_for(image, state)

    def test_a_baseline_of_another_session_is_refused(self):
        image = self.image()

        with pytest.raises(APDUError):
            difference_plan(image, self.state(image), device_id=DEVICE_ID, session=session(connection_epoch='x'))

    def test_the_baseline_is_not_changed_by_the_plan(self):
        image = self.image()
        state = self.state(image)
        before = copy.deepcopy(state)

        plan_for(with_resource_bytes(image, 0, bytes.fromhex('01020305')), state, available_modes=('par',))

        assert state == before
