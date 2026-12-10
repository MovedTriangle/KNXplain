"""Real job scope with table changes: only bytes reproducible from the reading and the table configuration."""
from fixture_data import current_archive
import copy

import pytest

import knxplain.programming.scope as scope
from knxplain.configuration.image import build_image
from knxplain.programming.scope import validate_job_scope
from knxplain.simulation.system7 import System7Execution
from knxplain.simulation.system_b import SystemBExecution

SERIAL = '00837b821459'


def table_image(name, execution, configuration):
    app, old = execution(current_archive(name)).source()
    snapshot = old['source_snapshot']
    image = build_image(app, snapshot, {}, address=old['address'], product_sha256=old['product_sha256'],
                        load_context=old.get('load_context'), table_configuration=configuration(snapshot))
    return app, image


def flag_configuration(number, flags):
    def configuration(snapshot):
        return {'links': copy.deepcopy(snapshot['tables']['links']),
                'flags': {str(number): {**flags, 'transmit': not flags['transmit']}}}
    return configuration


def mdt_flag_image():
    """MDT 1.1.1 (0705): object 7 is linked to 3/5/0; its captured flags come from the reading."""
    from configuration.test_communication_table_image import captured_flags, source
    _, _, snapshot = source('1.1.1')
    return table_image('1.1.1', System7Execution, flag_configuration(7, captured_flags(snapshot, 7)))


def gira_link_image():
    """Gira 1.1.4 (0705) keeps address and association table in captured table segments."""
    def configuration(snapshot):
        links = snapshot['tables']['links']
        return {'links': copy.deepcopy(links) + [[links[0][0], '7/7/7']], 'flags': {}}
    return table_image('1.1.4', System7Execution, configuration)


def gira_image(configuration):
    return table_image('1.1.4', System7Execution, configuration)


def unchanged_links(snapshot):
    return {'links': copy.deepcopy(snapshot['tables']['links']), 'flags': {}}


def test_the_gira_policy_rebuild_matches_the_reading_since_image_format_11_0705():
    """Gira 1.1.4: up to format 10 active hidden parameters got the background and 35 read bytes changed. ETS6 keeps
    the value of an active parameter whatever its Access (DeviceActivityCalculator.IsAccessibleInParameterDialog)."""
    _, image = gira_image(unchanged_links)
    assert not [c for c in image['changes'] if c.get('kind') == 'ets_parameter_policy']
    assert not any(b['code'] == 'parameter_policy_rewrites_unrequested_bytes' for b in image['blockers'])


def test_an_image_without_policy_rewrite_has_no_such_blocker_0705():
    _, image = mdt_flag_image()
    assert not any(b['code'] == 'parameter_policy_rewrites_unrequested_bytes' for b in image['blockers'])


# C9: the ETS download marker AS-4BAD is admitted (downloads.markers), also in the unchanged rebuild. Apart from the
# marker, the resolved object activation of 1.1.4 reproduces the reading byte for byte.
GIRA_MARKER = 'M-0008_A-20CD-11-777D-O000A_AS-4BAD'


def changed_gira_bytes(image):
    """(segment, offset, read, written) of every byte the image writes differently from the reading."""
    read = {s['id']: bytes.fromhex(s['data_hex']) for s in image['source_snapshot']['segments']}
    return [(s['id'], i, read[s['id']][i], b) for s in image['segments'] if s['id'] in read
            for i, b in enumerate(bytes.fromhex(s['data_hex'])) if read[s['id']][i] != b]


def test_real_scope_admits_the_unchanged_gira_table_job_0705():
    app, image = gira_image(unchanged_links)
    validate_job_scope(app, image, {}, SERIAL)
    assert changed_gira_bytes(image) == []
    assert {s['id'] for s in image['segments']} - {s['id'] for s in image['source_snapshot']['segments']} == {
        GIRA_MARKER}


def test_the_real_preview_context_of_gira_admits_the_download_marker_0705():
    """C9: without table configuration the real review of 1.1.4 passes the scope; it writes AS-4BAD as ETS does."""
    from knxplain.programming.job import context_for
    context = context_for(current_archive('1.1.4'), {}, SERIAL)
    marker = next(s for s in context.candidate()['segments'] if s['id'].endswith('_AS-4BAD'))
    assert marker['data_hex'] == '0101'


def test_an_unexpected_change_kind_gets_a_generic_german_refusal():
    app, image = mdt_flag_image()
    tampered = copy.deepcopy(image)
    tampered['changes'].append({'kind': 'filter_table_rebuild', 'target': ['filter_table']})
    with pytest.raises(ValueError, match='Unerwartete Änderung der Art filter_table_rebuild') as refused:
        scope.validate_parameter_scope(tampered, {}, SERIAL, scope.table_area(app, tampered))
    assert 'Parameterrichtlinie' not in str(refused.value)


def test_real_scope_admits_a_gira_flag_change_that_writes_only_its_flag_bit_0705():
    def configuration(snapshot):
        from knxplain.configuration.tables import captured_object_flags
        from knxplain.simulation.system7 import System7Execution as Execution
        app = Execution(current_archive('1.1.4')).source()[0]
        number = snapshot['tables']['links'][0][0]
        flags = captured_object_flags(app, snapshot)[number]
        return {'links': copy.deepcopy(snapshot['tables']['links']),
                'flags': {str(number): {**flags, 'transmit': not flags['transmit']}}}
    app, image = gira_image(configuration)
    validate_job_scope(app, image, {}, SERIAL)
    assert changed_gira_bytes(image) == [('M-0008_A-20CD-11-777D-O000A_AS-43FF', 45, 0x17, 0x57)]  # transmit, 0x40


def test_real_scope_refuses_a_policy_change_even_with_a_byte_offset():
    """Only requested parameters (changes without kind) may widen the scope; a policy rewrite never does."""
    app, image = mdt_flag_image()
    tampered = outside_tables(image)
    segment = next(s for s in tampered['segments'] if s['id'].endswith('_AS-45AC'))
    tampered['changes'].append({'kind': 'project_download_policy', 'id': segment['id'],
                                'target': ['segment', segment['id']], 'offset': 0, 'mask_hex': '01'})
    with pytest.raises(ValueError, match='nachgebildete Projekt-Parameterrichtlinie'):
        scope.validate_parameter_scope(tampered, {}, SERIAL, scope.table_area(app, tampered))


def test_a_link_addition_follows_the_device_first_activation_07b0(monkeypatch):
    """Synthetic: the device-first resolution disables the unlinked object 15 of 1.1.7, the product visibility
    alone would still offer it. A link addition to it is refused."""
    from knxplain.configuration.tables import apply_link_additions
    app, old = SystemBExecution(current_archive('1.1.7')).source()
    snapshot = old['source_snapshot']
    assert 15 in {app.object_ref(ref).number for ref in app.visible_object_refs({})}
    assert 15 not in {n for n, _ in snapshot['tables']['links']}
    disable(monkeypatch, {15})
    with pytest.raises(ValueError, match='bekanntes aktives Objekt'):
        apply_link_additions(app, snapshot, snapshot['segments'], [[15, '3/7/200']], {})


def test_real_scope_accepts_reproducible_flag_change_0705():
    app, image = mdt_flag_image()
    assert image['segments'] != image['source_snapshot']['segments']
    validate_job_scope(app, image, {}, SERIAL)


def mdt_object_flags(app, snapshot, number):
    """Absolute address of the configuration byte of `number` in the MDT 0705 object table and its flags."""
    from configuration.test_communication_table_image import _CONFIG, _ENTRY, _HEADER
    from knxplain.configuration.table_formats.base import parse_object, table_address
    location = table_address(app, 'ComObjectTable') + _HEADER + _ENTRY * number + _CONFIG
    segment = next(s for s in snapshot['segments'] if s['address'] <= location < s['address'] + s['size'])
    raw = bytes.fromhex(segment['data_hex'])[location - segment['address']]
    return location, parse_object(number, raw, 0, False).flags


def changed_addresses(snapshot, image):
    blocks = lambda source: {(s['address'], s['size']): bytes.fromhex(s['data_hex'])
                             for s in source['segments'] + source.get('table_segments', [])}
    before, after = blocks(snapshot), blocks(image)
    assert before.keys() == after.keys()
    return {key[0] + i for key in before for i, (a, b) in enumerate(zip(before[key], after[key])) if a != b}


def undecide(monkeypatch, numbers):
    """Synthetic: the project values no longer decide the activation of `numbers`, as on devices whose
    activation depends on ETS-only parameters without memory location."""
    import knxplain.configuration.object_activation as activation
    original = activation.object_activation
    def states(app, known):
        return {ref: None if app.object_ref(ref).number in numbers else state
                for ref, state in original(app, known).items()}
    monkeypatch.setattr(activation, 'object_activation', states)


def no_defaults(monkeypatch):
    monkeypatch.setattr('knxplain.configuration.activation_resolution._default_candidates', lambda *args: {})


def undecided_numbers(app, old):
    from knxplain.configuration.decoding import decode_snapshot
    from knxplain.configuration.object_activation import object_number_states
    values = decode_snapshot(app, old['source_snapshot'], address=old['address'],
                             product_sha256=old['product_sha256'])['values']
    return {n for n, state in object_number_states(app, values).items() if state is None}


def mdt_source():
    return System7Execution(current_archive('1.1.1')).source()


def test_real_scope_accepts_flag_change_on_an_undecided_object_the_device_links_0705(monkeypatch):
    """MDT 1.1.1 (0705): object 7, linked to 3/5/0 on the device, is made undecided."""
    app, old = mdt_source()
    snapshot = old['source_snapshot']
    assert 7 not in undecided_numbers(app, old)
    undecide(monkeypatch, {7})
    assert 7 in undecided_numbers(app, old) and [7, '3/5/0'] in snapshot['tables']['links']
    location, flags = mdt_object_flags(app, snapshot, 7)
    _, image = table_image('1.1.1', System7Execution, flag_configuration(7, flags))
    validate_job_scope(app, image, {}, SERIAL)
    assert changed_addresses(snapshot, image) == {location}
    assert mdt_object_flags(app, image, 7)[1] == {**flags, 'transmit': not flags['transmit']}
    assert image['tables'] == snapshot['tables']


def test_a_captured_link_of_another_object_does_not_unlock_flags_0705(monkeypatch):
    """MDT 1.1.1 without manufacturer defaults: object 8 is undecided and unlinked; the link of its undecided
    neighbour 7 proves nothing for it."""
    app, old = mdt_source()
    no_defaults(monkeypatch)
    undecide(monkeypatch, {7})
    assert {7, 8} <= undecided_numbers(app, old) and 8 not in {n for n, _ in old['source_snapshot']['tables']['links']}
    _, flags = mdt_object_flags(app, old['source_snapshot'], 8)
    with pytest.raises(ValueError, match='Aktivierungskontext'):
        table_image('1.1.1', System7Execution, flag_configuration(8, flags))


def disable(monkeypatch, numbers):
    """Synthetic: the decoded values disable `numbers`, although the device links them (1.1.20 object 5 style)."""
    import knxplain.configuration.object_activation as activation
    original = activation.object_activation
    def states(app, known):
        return {ref: False if app.object_ref(ref).number in numbers else state
                for ref, state in original(app, known).items()}
    monkeypatch.setattr(activation, 'object_activation', states)


def test_a_decoded_value_that_disables_a_linked_object_refuses_its_flags_0705(monkeypatch):
    app, old = mdt_source()
    disable(monkeypatch, {7})
    _, flags = mdt_object_flags(app, old['source_snapshot'], 7)
    with pytest.raises(ValueError, match='Aktivierungskontext'):
        table_image('1.1.1', System7Execution, flag_configuration(7, flags))


def test_an_activation_conflict_is_a_german_image_warning_and_keeps_the_device_bytes_0705(monkeypatch):
    app, old = mdt_source()
    snapshot = old['source_snapshot']
    disable(monkeypatch, {7})
    location, flags = mdt_object_flags(app, snapshot, 12)
    _, image = table_image('1.1.1', System7Execution, flag_configuration(12, flags))
    assert any('Objekt 7 ist im Gerät verknüpft' in warning for warning in image['warnings'])
    assert changed_addresses(snapshot, image) == {location}
    validate_job_scope(app, image, {}, SERIAL)


def test_real_scope_accepts_a_flag_change_with_default_filled_activation_0705():
    """MDT 1.1.1: manufacturer defaults decide the undecided objects; object 7 is decided by the device."""
    from knxplain.configuration.activation_resolution import DEFAULT, resolve_activation
    from knxplain.configuration.decoding import decode_snapshot
    app, old = mdt_source()
    snapshot = old['source_snapshot']
    values = decode_snapshot(app, snapshot, address=old['address'], product_sha256=old['product_sha256'])['values']
    resolved = resolve_activation(app, values, {n for n, _ in snapshot['tables']['links']})
    assert sum(source == DEFAULT for source in resolved.sources.values()) > 50
    location, flags = mdt_object_flags(app, snapshot, 7)
    _, image = table_image('1.1.1', System7Execution, flag_configuration(7, flags))
    validate_job_scope(app, image, {}, SERIAL)
    assert changed_addresses(snapshot, image) == {location}


def test_a_wrong_resolution_that_rewrites_an_untouched_object_is_refused_for_real_jobs(monkeypatch):
    """Synthetic: a default (unchecked against the object table) disables the linked, untouched object 12. The
    image rebuild reproduces itself, but the rebuild without changes no longer equals the reading."""
    import knxplain.configuration.tables as tables
    from dataclasses import replace
    from knxplain.configuration.activation_resolution import DEFAULT
    original = tables._activation
    def wrong(app, snapshot, values):
        resolved, before = original(app, snapshot, values)
        refs = {ref: False if app.object_ref(ref).number == 12 else s for ref, s in resolved.refs.items()}
        return replace(resolved, refs=refs, numbers={**resolved.numbers, 12: False},
                       sources={**resolved.sources, 12: DEFAULT}), before
    monkeypatch.setattr(tables, '_activation', wrong)
    monkeypatch.setattr(tables, '_contradicted_inferences', lambda *args: set())
    app, old = mdt_source()
    _, flags = mdt_object_flags(app, old['source_snapshot'], 7)
    _, image = table_image('1.1.1', System7Execution,
                           lambda snapshot: {'links': [row for row in snapshot['tables']['links'] if row[0] != 12],
                                             'flags': {'7': {**flags, 'transmit': not flags['transmit']}}})
    with pytest.raises(ValueError, match='Objektaktivierung'):
        validate_job_scope(app, image, {}, SERIAL)


def test_a_link_to_an_object_the_captured_table_shows_inactive_unlocks_no_flags():
    # Kept on the private helper: the formatters parse every linked object as active, so only a hand-built capture
    # holds a link to an inactive object.
    from types import SimpleNamespace
    from knxplain.configuration.tables import _linked_active
    captured = SimpleNamespace(objects=[SimpleNamespace(active=True), SimpleNamespace(active=False)])
    snapshot = {'tables': {'links': [[0, '1/0/0'], [1, '1/0/1'], [5, '1/0/2']]}}
    assert _linked_active(snapshot, captured, {0, 1, 2, 5}) == {0}


def test_real_scope_accepts_link_addition_07b0():
    app, image = table_image('1.1.7', SystemBExecution,
                             lambda snapshot: {'links': copy.deepcopy(snapshot['tables']['links']) + [[15, '3/7/200']],
                                               'flags': {}})
    assert [15, '3/7/200'] in image['tables']['links']
    validate_job_scope(app, image, {}, SERIAL)


def test_real_scope_rejects_tampered_table_byte():
    app, image = gira_link_image()
    assert image['table_segments'] != image['source_snapshot']['table_segments']
    tampered = copy.deepcopy(image)
    segment = tampered['table_segments'][0]
    data = bytearray.fromhex(segment['data_hex'])
    data[-1] ^= 0x01
    segment['data_hex'] = data.hex()
    with pytest.raises(ValueError, match='Tabellenbytes'):
        validate_job_scope(app, tampered, {}, SERIAL)


def test_real_scope_rejects_tampered_tables_record():
    app, image = mdt_flag_image()
    tampered = copy.deepcopy(image)
    tampered['tables']['links'].append([7, '7/7/7'])
    with pytest.raises(ValueError, match='Tabellenbytes'):
        validate_job_scope(app, tampered, {}, SERIAL)


def outside_tables(image):
    """A changed byte of the MDT parameter segment 0x45AC, outside every communication table."""
    tampered = copy.deepcopy(image)
    segment = next(s for s in tampered['segments'] if s['id'].endswith('_AS-45AC'))
    data = bytearray.fromhex(segment['data_hex'])
    data[0] ^= 0x01
    segment['data_hex'] = data.hex()
    return tampered


def test_real_scope_rejects_segment_change_outside_table_and_parameters():
    app, image = mdt_flag_image()
    with pytest.raises(ValueError, match='Segmentbytes'):
        validate_job_scope(app, outside_tables(image), {}, SERIAL)


def test_a_reproducible_table_rebuild_that_moves_bytes_outside_the_tables_is_refused(monkeypatch):
    """Even when the rebuild itself produced it (e.g. a pointer in the parameter segment), a byte outside the
    tables and the requested parameters is refused."""
    app, image = mdt_flag_image()
    tampered = outside_tables(image)
    monkeypatch.setattr(scope, 'build_image', lambda *args, **kwargs: copy.deepcopy(tampered))
    with pytest.raises(ValueError, match='ändert Bits außerhalb der angeforderten Parameter'):
        validate_job_scope(app, tampered, {}, SERIAL)


def test_without_table_configuration_the_tables_must_equal_the_reading():
    app, image = mdt_flag_image()
    tampered = copy.deepcopy(image)
    del tampered['table_configuration']
    with pytest.raises(ValueError, match='eigene Adresse'):
        validate_job_scope(app, tampered, {}, SERIAL)


def test_without_table_configuration_no_table_resource_segments_are_written():
    app, image = table_image('1.1.7', SystemBExecution, lambda snapshot: None)
    validate_job_scope(app, image, {}, SERIAL)
    tampered = copy.deepcopy(image)
    tampered['table_resource_segments'] = [{'object_index': 1, 'data_hex': '00'}]
    with pytest.raises(ValueError, match='eigene Adresse'):
        validate_job_scope(app, tampered, {}, SERIAL)


def test_a_widened_table_rebuild_target_is_refused():
    app, image = mdt_flag_image()
    tampered = copy.deepcopy(image)
    rebuild = next(c for c in tampered['changes'] if c.get('kind') == 'communication_table_rebuild')
    rebuild['target'] = ['tables', 1, 2, 3, 4]
    with pytest.raises(ValueError, match='Tabellenziel'):
        scope.table_area(app, tampered)


def test_a_widened_change_list_is_refused():
    app, image = mdt_flag_image()
    tampered = copy.deepcopy(image)
    tampered['changes'].append({'kind': 'communication_table_rebuild', 'target': ['tables', 1, 2, 3],
                                'links': [], 'flags': {}, 'active_objects': []})
    with pytest.raises(ValueError, match='Änderungsliste'):
        validate_job_scope(app, tampered, {}, SERIAL)


def test_preview_has_no_real_table_refusal(tmp_path, monkeypatch):
    from knxplain.programming import execution_policy
    from cross_cutting.test_object_flag_editing import flag_draft
    draft, device, _ = flag_draft(tmp_path)
    description = draft.describe(device)
    assert description['flag_changes']
    monkeypatch.setattr(execution_policy, 'HARDWARE_PROVEN_MASKS', frozenset({int(description['mask'], 16)}))
    assert draft.describe(device)['plan']['blockers'] == [
        'Diese Vorschau erteilt keine Ausführungsfreigabe. Geräteprofil, vollständiges Abbild und Ladeverfahren werden im '
        'Programmierauftrag geprüft.',
        'Der ausgelesene Stand muss vor einer Übertragung erneut mit dem Gerät abgeglichen werden.',
        'Verknüpfte Projektobjekte sind in der Vorschau nicht eindeutig aktiv. Verknüpfungen prüfen.']


@pytest.mark.parametrize('explicit', [True, False], ids=['project-flags', 'product-default'])
def test_real_scope_accepts_the_first_link_of_an_object_with_and_without_project_flags_0705(explicit):
    """The rebuild reproduces both: project flags in the table configuration, or the default for an unheld object."""
    from knxplain.configuration.tables import captured_object_flags
    from configuration.test_communication_table_image import source
    _, _, snapshot = source('1.1.1')
    app = source('1.1.1')[0]
    captured = captured_object_flags(app, snapshot)

    def configuration(snap):
        return {'links': copy.deepcopy(snap['tables']['links']) + [[4, '7/7/7']],
                'flags': {'4': {**captured[4], 'communication': False}} if explicit else {}}
    app, image = table_image('1.1.1', System7Execution, configuration)
    assert captured_object_flags(app, image)[4]['communication'] is not explicit
    validate_job_scope(app, image, {}, SERIAL)


def test_a_flag_change_while_the_object_loses_its_own_link_follows_the_reset_rule_0705():
    """Plan C4, MDT 1.1.1 object 7 (linked to 3/5/0): the request removes the link and flips transmit. The mask resets
    unlinked objects, so the rebuilt descriptor has the requested transmit and communication cleared."""
    from configuration.test_communication_table_image import captured_flags, source
    from knxplain.configuration.tables import captured_object_flags, reset_unlinked_communication
    _, _, snapshot = source('1.1.1')
    flags = captured_flags(snapshot, 7)
    assert flags['communication'] and [r for r in snapshot['tables']['links'] if r[0] == 7] == [[7, '3/5/0']]

    def configuration(snap):
        return {'links': [r for r in copy.deepcopy(snap['tables']['links']) if r[0] != 7],
                'flags': {'7': {**flags, 'transmit': not flags['transmit']}}}
    app, image = table_image('1.1.1', System7Execution, configuration)
    assert reset_unlinked_communication(app)
    rebuilt = copy.deepcopy(image['source_snapshot'])
    segments = {s['id']: s for s in image['segments']}
    for segment in rebuilt['segments']:
        segment['data_hex'] = segments.get(segment['id'], segment)['data_hex']
    rebuilt['tables']['links'] = [r for r in rebuilt['tables']['links'] if r[0] != 7]
    assert captured_object_flags(app, rebuilt)[7] == {**flags, 'transmit': not flags['transmit'], 'communication': False}
    validate_job_scope(app, image, {}, SERIAL)


def bit_image(after_hex):
    """One captured byte 00 at address 100; the request sets the 1-bit parameter P in bit 0 (mask 01)."""
    return {'parameters': {'P': '1'}, 'source_snapshot': {'segments': [{'id': 'S', 'address': 100, 'data_hex': '00'}]},
            'segments': [{'id': 'S', 'address': 100, 'data_hex': after_hex}],
            'changes': [{'id': 'P', 'target': ['segment', 'S'], 'offset': 0, 'mask_hex': '01'}]}


def test_the_parameter_scope_allows_only_the_bits_of_the_requested_parameter():
    """Plan C6: a byte holding a requested bit field may not change its other bits."""
    scope.validate_parameter_scope(bit_image('01'), {'P': '1'}, SERIAL)
    with pytest.raises(ValueError, match='Das Abbild ändert Bits außerhalb der angeforderten Parameter'):
        scope.validate_parameter_scope(bit_image('81'), {'P': '1'}, SERIAL)
