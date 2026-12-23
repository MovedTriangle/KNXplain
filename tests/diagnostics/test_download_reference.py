"""Offline provenance and competing CRC evidence of a reference archive (`archive_input` is the boundary)."""
import binascii
import copy
import struct

import pytest

from diagnostics import diagnostics_data as data
from downloads.ids import safe_id
from knxplain.diagnostics import download_reference as reference
from knxplain.diagnostics.download_reference import (analyze_reference_archive, crc_observations, digest,
                                                     recipe_source, require, sdk_evidence)

IMAGE = data.image()


def refused(match):
    return pytest.raises(ValueError, match=f'^{match}$')


class TestBasics:
    def test_require_passes_or_raises(self):
        require(True, 'x')
        with refused('message'):
            require(False, 'message')

    def test_digest_is_sha256(self):
        assert digest(b'abc') == data.sha(b'abc')


def source(members, image=IMAGE, label='label'):
    raw = data.zipped(members)
    return raw, recipe_source(raw, image, label)


def flagged(raw):
    """Set the encryption bit of the first central directory entry."""
    changed = bytearray(raw)
    offset = struct.unpack('<I', changed[changed.rindex(b'PK\x05\x06') + 16:][:4])[0]
    changed[offset + 8] |= 1
    return bytes(changed)


def big_member(size):
    head, tail = b'<KNX>', b'</KNX>'
    return head + b' ' * (size - len(head) - len(tail)) + tail


class TestRecipeSource:
    def test_the_application_with_its_pid27_controls(self):
        body = data.write_prop(1, 1) + data.write_prop(1, 2, prop='13') + '<LdCtrlLoad PropId="27"/>'
        xml = data.product_xml(data.program(body))

        raw, result = source([(data.MEMBER, xml)])

        assert result == {
            'label': 'label', 'archive_sha256': data.sha(raw), 'status': 'found', 'applications': [{
                'member': data.MEMBER, 'member_sha256': data.sha(xml),
                'application': {'Id': data.APP, 'Name': 'p'},
                'pid27_recipe': [{'ObjIdx': '1', 'PropId': '27', 'StartElement': '1',
                                  'InlineData': data.recipe_data(1, 1).hex()}]}]}

    def test_only_members_and_programs_of_the_family_count(self):
        other = data.product_xml(data.program(application='M-0083_A-00B0-33-0000'))
        both = data.product_xml(data.program(application='M-0001_A-1'), '<ApplicationProgram/>',
                                data.program(application=data.FAMILY + 'FFFF'))

        _, result = source([(data.MEMBER, both), (f'x/{data.APP}.txt', b'no xml'), ('x/M-0001_A-1.xml', b'junk'),
                            (f'{data.APP}.xml/other.xml', b'junk'), (f'deep/er/{data.FAMILY}1.xml', other)])

        assert [a['application']['Id'] for a in result['applications']] == [data.FAMILY + 'FFFF']
        assert result['status'] == 'found'

    def test_only_the_file_name_of_a_deep_member_names_the_family(self):
        _, result = source([(f'deep/er/{data.APP}.xml', data.product_xml())])

        assert result['status'] == 'found'

    def test_an_application_after_an_encrypted_member_is_found(self):
        raw = flagged(data.zipped([(data.MEMBER, b'junk'), (f'{data.FAMILY}2.xml', data.product_xml())]))

        result = recipe_source(raw, IMAGE, 'x')

        assert result['status'] == 'found'
        assert [a['member'] for a in result['applications']] == [f'{data.FAMILY}2.xml']

    def test_a_member_without_folder(self):
        _, result = source([(f'{data.APP}.xml', data.product_xml())])

        assert result['status'] == 'found'

    def test_skipped_members_do_not_end_the_search(self):
        _, result = source([('readme.txt', b'x'), (data.MEMBER, data.product_xml())])

        assert result['status'] == 'found'

    def test_two_applications_are_ambiguous(self):
        _, result = source([(data.MEMBER, data.product_xml(data.program(), data.program()))])

        assert result['status'] == 'ambiguous' and len(result['applications']) == 2

    def test_no_application(self):
        _, result = source([('a.xml', b'<KNX/>')])

        assert result['status'] == 'not_found' and result['applications'] == []

    def test_an_encrypted_member_stays_unread_and_the_rest_is_read(self):
        raw = flagged(data.zipped([(data.MEMBER, b'junk'), (f'{data.FAMILY}2.xml', b'<KNX/>')]))

        result = recipe_source(raw, IMAGE, 'x')

        assert result['status'] == 'encrypted_member_unread' and result['applications'] == []

    def test_a_member_of_the_largest_size_is_read(self):
        _, result = source([(data.MEMBER, big_member(32 * 1024 * 1024))])

        assert result['status'] == 'not_found'

    def test_a_larger_member_is_refused(self):
        with refused('Reference XML too large'):
            source([(data.MEMBER, big_member(32 * 1024 * 1024 + 1))])


def observe(change=None, objects=data.OBJECTS):
    image = data.image(objects)
    if change:
        change(image)
    return crc_observations(image)


def snapshot(image):
    return image['source_snapshot']


def records(image, index=0):
    """The before record of one capture, with the after record kept equal."""
    captured = snapshot(image)['load_properties'][index]
    captured['after'] = captured['before']
    return captured['before']


def resource(image, index=0):
    return image['download_resources']['relative_segments'][index]


def set_mcb(image, raw, count=2):
    records(image).update(data_hex=raw.hex(), sha256=data.sha(raw), count=count)


class TestCrcObservations:
    def test_one_observation_per_range(self):
        result = observe()

        assert [(r['object_index'], r['element'], r['offset'], r['size']) for r in result] == [
            (o, e, offset, size) for o in data.OBJECTS for e, offset, size in ((1, 0, 4), (2, 4, 6))]
        part = data.resource_data(1)[4:]
        mcb = data.mcb_of(1)[8:]
        crc = f'{binascii.crc_hqx(part, 0x1D0F):04x}'
        assert result[1] == {
            'object_index': 1, 'element': 2, 'offset': 4, 'size': 6, 'layout_hypothesis': 'MCB_CONTIGUOUS_LAYOUT',
            'offset_basis': 'sum_of_preceding_mcb_sizes', 'segment_address_binding_proven': False,
            'normative_layout_rule_proven': False, 'capture_hex': mcb.hex(), 'crc_control': 1, 'read_level': 3,
            'write_level': 2, 'captured_crc': crc, 'data_sha256': data.sha(part),
            'data_source': 'serialized_captured_table_property',
            'crc_hypotheses': {'init_ffff': f'{binascii.crc_hqx(part, 0xFFFF):04x}', 'init_1d0f': crc},
            'matching_hypotheses': ['init_1d0f'], 'mutable_after_load': True}
        assert result[0]['matching_hypotheses'] == ['init_ffff'] and result[0]['mutable_after_load'] is False

    def test_only_object_four_is_captured_memory(self):
        sources = {r['object_index']: r['data_source'] for r in observe()}

        assert sources == {1: 'serialized_captured_table_property', 2: 'serialized_captured_table_property',
                           3: 'serialized_captured_table_property', 4: 'captured_relative_memory'}

    def test_the_audit_is_read_at_the_runtime_index(self):
        def change(image):
            records(image)['object_index'] = 9
            for row in snapshot(image)['audit']:
                if row.get('object_index') == 1:
                    row['object_index'] = 9

        assert observe(change)[0]['object_index'] == 1

    def test_other_audit_rows_and_the_count_read_are_ignored(self):
        def change(image):
            rows = snapshot(image)['audit']
            for noise in ({'type': 'PropertyValueRead', 'object_index': 1, 'property_id': 27,
                           'start_index': 0, 'count': 1},
                          {'type': 'PropertyValueRead', 'object_index': 1, 'property_id': 5},
                          {'type': 'Other', 'object_index': 1, 'property_id': 27}):
                rows.insert(1, noise)

        assert len(observe(change)) == 8

    def test_ranges_may_be_read_in_parts(self):
        def change(image):
            rows = snapshot(image)['audit']
            at = rows.index(data.values(1))
            rows[at:at + 1] = [data.values(1, 1, 1), data.values(1, 2, 1)]

        assert len(observe(change)) == 8

    def test_a_reading_without_mcb_captures_and_resources(self):
        def change(image):
            del snapshot(image)['load_properties']
            image['download_resources']['relative_segments'] = []

        assert observe(change) == []


def state(**changes):
    return lambda image: snapshot(image).update(changes)


def audit_change(edit):
    return lambda image: edit(snapshot(image)['audit'])


def remove_half(second, predicate):
    """Drop the rows that match `predicate` in one half of the audit."""
    def edit(rows):
        split = next(i for i, r in enumerate(rows) if r['type'] == 'MemoryRead')
        keep = [r for i, r in enumerate(rows) if not (predicate(r) and (i > split) == second)]
        rows[:] = keep
    return audit_change(edit)


def is_values(row):
    return row == data.values(1)


def unstable(image):
    snapshot(image)['load_properties'][0]['after'] = snapshot(image)['load_properties'][0]['before'] | {'count': 1}


class TestCrcRefusals:
    @pytest.mark.parametrize('change', [
        state(complete=False), state(complete=1), state(application_load_state_before='00'),
        state(application_load_state_after='00')], ids=['incomplete', 'truthy', 'before', 'after'])
    def test_only_a_stable_loaded_capture(self, change):
        with refused('Stable Loaded capture required'):
            observe(change)

    @pytest.mark.parametrize('change', [
        audit_change(lambda rows: rows.__setitem__(slice(None), [r for r in rows if 'Memory' not in r['type']])),
        lambda image: snapshot(image).pop('audit')], ids=['no_memory', 'no_audit'])
    def test_the_memory_audit_is_needed(self, change):
        with refused('Missing memory acquisition audit'):
            observe(change)

    def test_extended_memory_reads_count(self):
        def edit(rows):
            rows[:] = [r for r in rows if r['type'] != 'MemoryRead']

        assert len(observe(audit_change(edit))) == 8

    def test_before_and_after_must_agree(self):
        with refused('Unstable before/after MCB capture'):
            observe(unstable)

    @pytest.mark.parametrize('change', [
        lambda image: records(image).update(property_id=26), lambda image: records(image).update(data_type=23),
        lambda image: records(image, 1).update(object_reference=1)], ids=['property', 'type', 'duplicate'])
    def test_only_single_mcb_captures(self, change):
        with refused('Duplicate or unsupported MCB capture'):
            observe(change)

    @pytest.mark.parametrize('change', [
        lambda image: records(image).update(count=0, data_hex='', sha256=data.sha(b'')),
        lambda image: records(image).update(count=1), lambda image: records(image).update(sha256='0'),
        lambda image: records(image).update(count='2'), lambda image: records(image).update(count=2.0)],
        ids=['zero', 'length', 'hash', 'text', 'float'])
    def test_size_and_hash_of_the_mcb(self, change):
        with refused('Invalid MCB size/hash'):
            observe(change)

    @pytest.mark.parametrize('change', [
        remove_half(False, lambda r: r == data.description(1)), remove_half(True, lambda r: r == data.description(1)),
        audit_change(lambda rows: rows.append(data.description(1))),
        audit_change(lambda rows: rows.insert(0, rows.pop(next(
            i for i, r in enumerate(rows) if r['type'] == 'MemoryRead')))),
        audit_change(lambda rows: rows.append({'type': 'MemoryRead'}))],
        ids=['no_first', 'no_second', 'third', 'memory_before', 'memory_after'])
    def test_descriptions_bracket_the_memory_reads(self, change):
        with refused('Missing bracketing MCB descriptions'):
            observe(change)

    @pytest.mark.parametrize('second', [False, True], ids=['before', 'after'])
    def test_each_side_reads_every_element(self, second):
        with refused('Incomplete MCB read audit'):
            observe(remove_half(second, is_values))

    def test_more_elements_than_the_count_are_refused(self):
        def edit(rows):
            rows[rows.index(data.values(1))] = data.values(1, 1, 3)

        with refused('Incomplete MCB read audit'):
            observe(audit_change(edit))

    @pytest.mark.parametrize('changes', [
        {'start_index': None}, {'count': None}, {'count': 0}, {'start_index': '1'}, {'count': 2.0}],
        ids=safe_id)
    def test_a_read_needs_a_valid_range(self, changes):
        def edit(rows):
            rows[rows.index(data.values(1))].update(changes)

        with refused('Invalid MCB audit range'):
            observe(audit_change(edit))

    @pytest.mark.parametrize('change', [
        lambda image: resource(image).update(object_index=7), lambda image: resource(image).update(offset=1),
        lambda image: image['download_resources']['relative_segments'].append(data.segment(1))],
        ids=['none', 'offset', 'two'])
    def test_one_resource_per_capture(self, change):
        with refused('Ambiguous MCB resource binding'):
            observe(change)

    @pytest.mark.parametrize('changes', [{'size': 9}, {'sha256': '0'}], ids=safe_id)
    def test_size_and_hash_of_the_resource(self, changes):
        with refused('Invalid resource size/hash'):
            observe(lambda image: resource(image).update(changes))

    @pytest.mark.parametrize('raw', [
        data.mcb_record(0, 0) + data.mcb_record(10, 0), data.mcb_record(11, 0) + data.mcb_record(1, 0),
        data.mcb_record(4, 0) + data.mcb_record(7, 0), data.mcb_record(4, 0, control=2) + data.mcb_record(6, 0)],
        ids=['empty_range', 'too_long', 'sum_too_long', 'reserved_bit'])
    def test_ranges_and_control_bits(self, raw):
        with refused('Invalid MCB range/control'):
            observe(lambda image: set_mcb(image, raw))

    def test_one_range_may_cover_the_whole_resource(self):
        def change(image):
            set_mcb(image, data.mcb_record(10, 0), count=1)
            snapshot(image)['audit'] = [dict(r, count=1) if r == data.values(1) else r
                                        for r in snapshot(image)['audit']]

        assert observe(change)[0]['size'] == 10

    def test_a_range_of_one_byte_is_valid(self):
        result = observe(lambda image: set_mcb(image, data.mcb_record(1, 0) + data.mcb_record(9, 0)))

        assert [r['size'] for r in result[:2]] == [1, 9]

    def test_the_ranges_cover_the_resource_exactly(self):
        with refused('MCB sizes do not cover resource exactly'):
            observe(lambda image: set_mcb(image, data.mcb_record(4, 0) + data.mcb_record(5, 0)))

    def test_every_resource_needs_a_capture(self):
        with refused('Incomplete bounded reference resource set'):
            observe(lambda image: snapshot(image)['load_properties'].pop())


def members(extra=''):
    rows = ''.join(f'<member name="{name}">  <summary>\n  {key}   text </summary>\n <p>more</p></member>'
                   for key, name in reference.SDK_MEMBERS.items())
    return f'<doc><members>{rows}{extra}<member name="other"/></members></doc>'.encode()


class TestSdkEvidence:
    def test_the_documentation_of_the_three_members(self):
        raw = members()

        result = sdk_evidence(raw)

        assert result == {'sha256': data.sha(raw), 'execution_performed': False, 'members': {
            key: {'name': name, 'documentation': f'{key} text more'}
            for key, name in reference.SDK_MEMBERS.items()}}

    def test_only_member_elements_count(self):
        name = reference.SDK_MEMBERS['write_count']

        assert sdk_evidence(members(f'<see name="{name}"/>'))['members']['write_count']['name'] == name

    def test_a_missing_member(self):
        with refused('Missing/ambiguous SDK documentation member: write_count'):
            sdk_evidence(b'<doc/>')

    def test_a_duplicate_member(self):
        name = reference.SDK_MEMBERS['write_defaults']

        with refused('Missing/ambiguous SDK documentation member: write_defaults'):
            sdk_evidence(members(f'<member name="{name}"/>'))


def raw_archive(product=None):
    return data.zipped([('product.knxprod', product if product is not None else data.product())])


@pytest.fixture
def archive(monkeypatch):
    """`archive_input` is the verified boundary: a test edits the image or the contract it returns."""
    state = {'image': data.image(), 'contract': {}, 'seen': []}

    def fake(raw):
        state['seen'].append(raw)
        return state['image'], state['contract']

    monkeypatch.setattr(reference, 'archive_input', fake)
    return state


class TestAnalyze:
    def test_the_report_keeps_every_claim_open(self, archive):
        raw = raw_archive()

        result = analyze_reference_archive(raw)

        assert archive['seen'] == [raw]
        image = archive['image']
        assert {k: result[k] for k in ('format', 'version', 'address', 'archive_sha256', 'image_sha256',
                                       'snapshot_sha256', 'status')} == {
            'format': 'knxplain-reference-evidence', 'version': 1, 'address': '1.1.5',
            'archive_sha256': data.sha(raw), 'image_sha256': 'image-hash', 'snapshot_sha256': 'snapshot-hash',
            'status': 'reference_incomplete'}
        for key in ('crc_source_conflict_resolved', 'download_ready', 'restore_ready', 'written', 'spec_conformant'):
            assert result[key] is False, key
        assert result['selected_execution_crc'] is None and result['prepared_pid27_write_bytes'] is None
        assert result['mcb_crc_observations'] == crc_observations(image)
        assert result['crc_match_counts'] == {'init_ffff': 4, 'init_1d0f': 4}
        assert result['crc_test_input'] == {'ascii': '123456789', 'init_ffff': '29b1', 'init_1d0f': 'e5cc'}
        assert result['sdk'] == {'status': 'not_supplied', 'execution_performed': False}
        assert len(result['limitations']) == 5

    def test_the_matches_of_each_hypothesis_are_counted(self, archive):
        for captured in archive['image']['source_snapshot']['load_properties']:
            obj = captured['before']['object_reference']
            mcb = data.mcb_of(obj, initial=(0xFFFF, 0xFFFF))
            for side in ('before', 'after'):
                captured[side].update(data_hex=mcb.hex(), sha256=data.sha(mcb))

        assert analyze_reference_archive(raw_archive())['crc_match_counts'] == {'init_ffff': 8, 'init_1d0f': 0}

    def test_each_write_is_compared_with_the_captured_element(self, archive):
        writes = analyze_reference_archive(raw_archive())['pid27_recipe_comparison']

        assert len(writes) == 8
        inline = data.recipe_data(1, 2)
        assert writes[1] == {
            'operation_index': 1,
            'source_attributes': {'ObjIdx': '1', 'PropId': '27', 'StartElement': '2', 'InlineData': inline.hex()},
            'compiled_request': {'object_index': 1, 'property_id': 27, 'start_index': 2, 'count': 1},
            'inline_data_hex': inline.hex(), 'inline_bytes': 10, 'captured_element_bytes': 8,
            'matching_initial_bytes': 6, 'length_and_access_prefix_matches': True,
            'unexplained_recipe_bytes_after_prefix': inline[6:].hex(), 'byte_conversion_proven': False}

    @pytest.mark.parametrize('position, matching, prefix', [(0, 0, False), (5, 5, False), (6, 6, True)])
    def test_the_prefix_ends_at_the_first_difference(self, archive, position, matching, prefix):
        changed = bytearray(data.recipe_data(1, 1))
        changed[position] ^= 0x40
        if position == 6:
            changed[7] = data.mcb_of(1)[7]
        operation = archive['image']['bound_load_plan']['operations'][1]
        operation['inline_data_hex'] = changed.hex()
        body = data.recipe().replace(data.recipe_data(1, 1).hex(), changed.hex())

        write = analyze_reference_archive(raw_archive(data.product(data.program(body))))[
            'pid27_recipe_comparison'][0]

        assert (write['matching_initial_bytes'], write['length_and_access_prefix_matches']) == (matching, prefix)

    def test_the_embedded_product_and_further_sources(self, archive, tmp_path):
        same, other, none = tmp_path / 'same.knxprod', tmp_path / 'other.knxprod', tmp_path / 'none.knxprod'
        same.write_bytes(data.product())
        other.write_bytes(data.product(data.program(data.write_prop(1, 1))))
        none.write_bytes(data.zipped([('a.xml', b'<KNX/>')]))

        sources = analyze_reference_archive(raw_archive(), source_archives=[same, str(other), none])['sources']

        assert [s['label'] for s in sources] == ['embedded_product', str(same), str(other), str(none)]
        assert [s.get('same_pid27_recipe_attributes') for s in sources] == [None, True, False, False]
        assert [s.get('whole_application_equivalence_proven') for s in sources] == [None, False, False, False]

    def test_an_ambiguous_source_is_not_the_same(self, archive, tmp_path):
        path = tmp_path / 'two.knxprod'
        path.write_bytes(data.product(data.program(), data.program()))

        sources = analyze_reference_archive(raw_archive(), source_archives=(path,))['sources']

        assert sources[1]['same_pid27_recipe_attributes'] is False

    def test_sdk_documentation_is_attached(self, archive):
        result = analyze_reference_archive(raw_archive(), sdk_xml=members())

        assert result['sdk'] == sdk_evidence(members())

    def test_the_requirements_name_the_scope(self, archive):
        result = analyze_reference_archive(raw_archive())['reference_requirements']

        assert result['scope'] == {'address': '1.1.5', 'mask': '0x07B0', 'program': {'number': 1},
                                   'application': data.APP}
        assert [a['id'] for a in result['required_artifacts']] == [
            'ets_imported_controls', 'same_input_standard_image', 'existing_pid27_trace', 'crc_authority']
        assert all(set(a) == {'id', 'required_fields', 'reason'} for a in result['required_artifacts'])
        assert result['new_device_download_authorized'] is False
        assert result['manufacturer_or_sdk_execution_authorized'] is False
        assert result['existing_capture_requested_only'] is True

    @pytest.mark.parametrize('change', [
        lambda s: s.update(contract=None), lambda s: s['image'].update(parameters={'a': 1}),
        lambda s: s['image'].update(changes=[{}])], ids=['no_contract', 'parameters', 'changes'])
    def test_only_an_unchanged_system_b_reference(self, archive, change):
        change(archive)

        with refused('Only an unchanged System B reference archive is supported'):
            analyze_reference_archive(raw_archive())

    def test_the_embedded_product_must_name_one_application(self, archive):
        with refused('Ambiguous embedded reference application'):
            analyze_reference_archive(raw_archive(data.product(data.program(), data.program())))

    def test_the_recipe_has_eight_writes(self, archive):
        seven = data.program(''.join(data.write_prop(o, e) for o in data.OBJECTS for e in (1, 2) if (o, e) != (4, 2)))
        archive['image']['bound_load_plan']['operations'].pop(8)

        with refused('Unexpected bounded PID27 recipe shape'):
            analyze_reference_archive(raw_archive(data.product(seven)))

    def test_recipe_and_plan_have_the_same_length(self, archive):
        archive['image']['bound_load_plan']['operations'].pop(8)

        with refused('Unexpected bounded PID27 recipe shape'):
            analyze_reference_archive(raw_archive())

    def test_the_compiled_bytes_are_the_source_bytes(self, archive):
        archive['image']['bound_load_plan']['operations'][1]['inline_data_hex'] = '00'

        with refused('Compiler changed source recipe bytes'):
            analyze_reference_archive(raw_archive())

    @pytest.mark.parametrize('element', [3, 0])
    def test_every_write_has_its_element(self, archive, element):
        operations = archive['image']['bound_load_plan']['operations']
        operations[1] = copy.deepcopy(operations[1])
        operations[1]['property_request']['start_index'] = element

        with refused('Recipe/MCB element mapping unresolved'):
            analyze_reference_archive(raw_archive())
