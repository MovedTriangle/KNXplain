"""The logic simulation on a hand-built project model (only the attributes that the module reads)."""
from dataclasses import dataclass, field

import pytest

from configuration.conftest import refused, translated
from downloads.ids import safe_id
from knxplain.i18n import using_language
from knxplain.simulation import logic
from knxplain.simulation.logic import case_labels, run_test_case, senders, simulate


@pytest.fixture(autouse=True)
def fresh_caches():
    logic._FEEDBACK.clear()
    yield
    logic._FEEDBACK.clear()


@dataclass
class Obj:
    id: str
    device: str = ''
    device_name: str = ''
    text: str = ''
    sends: bool = False
    receives: bool = False
    group_addresses: tuple = ()
    location: tuple = ()


@dataclass
class Participant:
    object_id: str
    device: str
    device_name: str
    object_text: str
    sends: bool
    receives: bool


@dataclass
class Group:
    participants: tuple


@dataclass(eq=False)
class Model:
    objects: dict
    group_addresses: dict
    raw: dict = field(default_factory=dict)
    reads: int = 0

    def project_data(self):
        self.reads += 1
        return self.raw


def obj(oid, *addresses, device=None, name=None, text=None, sends=False, receives=False, location=()):
    device = device or f'dev-{oid}'
    return Obj(oid, device, name if name is not None else f'Device {oid}', text if text is not None else f'Text {oid}',
               sends, receives, addresses, location)


def project(*objects, **raw):
    addresses = {}
    for o in objects:
        for address in o.group_addresses:
            addresses.setdefault(address, []).append(
                Participant(o.id, o.device, o.device_name, o.text, o.sends, o.receives))
    groups = {a: Group(tuple(reversed(p))) for a, p in addresses.items()}
    return Model({o.id: o for o in objects}, groups, raw)


def unit(uid, template='switch', **roles):
    return {'id': uid, 'template_id': template, 'roles': {role: {'address': a} for role, a in roles.items()}}


def stimulus(sender='s', value='1'):
    return {'sender_object_id': sender, 'value': value}


def texts(result):
    return [(row['t'], row['text'], row['ga']) for row in result['steps']]


def switching(**units):
    """A push button `s` on 1/0/1, actuator objects `a` (switch) and `f` (status, device of `a`), a display `d`
    on the status address."""
    return project(
        obj('s', '1/0/1', sends=True), obj('a', '1/0/1', device='actor', receives=True),
        obj('f', '1/0/2', device='actor', sends=True), obj('d', '1/0/2', receives=True),
        function_units=units or {'u1': unit('u1', switch='1/0/1', switch_status='1/0/2')})


class TestSimulate:
    def test_sending_reacting_and_reporting_back(self):
        result = simulate(switching(), stimulus())

        assert texts(result) == [
            (0, 'Device s, Text s sends "1" on 1/0/1', '1/0/1'),
            (1, 'Device a, Text a receives "1"', '1/0/1'),
            (2, 'Device f, Text f reports "1" back on 1/0/2', '1/0/2'),
            (3, 'Device d, Text d receives "1"', '1/0/2')]
        assert result['reactions'] == [
            {'object_id': 'a', 'value': '1', 'label': 'Device a, Text a', 'ga': '1/0/1', 'function_id': 'u1'},
            {'object_id': 'd', 'value': '1', 'label': 'Device d, Text d', 'ga': '1/0/2', 'function_id': 'u1'}]

    def test_an_object_without_write_flag_is_named_and_does_not_react(self):
        model = project(obj('s', '1', sends=True), obj('x', '1'))

        result = simulate(model, stimulus())

        assert result['reactions'] == []
        assert [(t, ga) for t, _, ga in texts(result)] == [(0, '1'), (1, '1'), (1, '1')]
        assert 'Text x ignores' in result['steps'][1]['text']
        assert translated_step(model, stimulus(), 1)
        assert translated_step(model, stimulus(), 2)

    def test_objects_react_in_the_order_of_their_ids(self):
        model = project(obj('s', '1', sends=True), obj('b', '1', receives=True), obj('a', '1', receives=True))

        assert [r['object_id'] for r in simulate(model, stimulus())['reactions']] == ['a', 'b']

    def test_the_sender_does_not_receive_its_own_value(self):
        model = project(obj('s', '1', sends=True, receives=True), obj('z', '1', receives=True))

        assert [r['object_id'] for r in simulate(model, stimulus())['reactions']] == ['z']

    def test_the_value_is_sent_on_the_first_address_only(self):
        model = project(obj('s', '1', '2', sends=True), obj('a', '1', receives=True), obj('b', '2', receives=True))

        assert [r['object_id'] for r in simulate(model, stimulus())['reactions']] == ['a']

    def test_an_address_without_group_entry_reaches_nobody(self):
        model = project(obj('s', '1', sends=True))
        model.group_addresses = {}

        result = simulate(model, stimulus())

        assert result['reactions'] == [] and len(result['steps']) == 2
        assert result['steps'][1]['t'] == 1 and result['steps'][1]['ga'] == '1'

    def test_blanks_in_the_value_are_collapsed(self):
        model = project(obj('s', '1', sends=True), obj('a', '1', receives=True))

        assert simulate(model, stimulus(value='  an \n\t aus  '))['reactions'][0]['value'] == 'an aus'

    def test_a_reaction_without_function_has_no_id(self):
        model = project(obj('s', '1', sends=True), obj('a', '1', receives=True))

        assert simulate(model, stimulus())['reactions'][0]['function_id'] is None


def translated_step(model, case, index):
    with using_language('de'):
        return translated(simulate(model, case)['steps'][index]['text'])


class TestFeedback:
    def test_only_sending_objects_of_the_reacting_devices_report(self):
        model = project(
            obj('s', '1', sends=True), obj('a', '1', device='actor', receives=True),
            obj('silent', '2', device='actor'), obj('other', '2', device='elsewhere', sends=True),
            obj('g', '2', device='actor', sends=True), obj('f', '2', device='actor', sends=True),
            function_units={'u1': unit('u1', switch='1', switch_status='2')})

        result = simulate(model, stimulus())

        assert [text.split(',')[0] for _, text, _ in texts(result) if ' reports ' in text] == [
            'Device f', 'Device g']

    def test_a_reporter_does_not_receive_its_own_report(self):
        model = project(
            obj('s', '1', sends=True), obj('a', '1', device='actor', receives=True),
            obj('f', '2', device='actor', sends=True, receives=True),
            function_units={'u1': unit('u1', switch='1', switch_status='2')})

        assert [r['object_id'] for r in simulate(model, stimulus())['reactions']] == ['a']

    def test_a_status_address_without_group_entry_is_silent(self):
        model = switching(u1=unit('u1', switch='1/0/1', switch_status='9/9/9'))

        assert len(simulate(model, stimulus())['steps']) == 2

    def test_the_device_of_an_ignoring_object_does_not_report(self):
        model = project(
            obj('s', '1', sends=True), obj('a', '1', device='actor'), obj('f', '2', device='actor', sends=True),
            function_units={'u1': unit('u1', switch='1', switch_status='2')})

        assert not any(' reports ' in text for _, text, _ in texts(simulate(model, stimulus())))

    def test_several_units_on_one_command_report_each_status(self):
        model = project(
            obj('s', '1', sends=True), obj('a', '1', device='actor', receives=True),
            obj('f', '2', device='actor', sends=True), obj('g', '3', device='actor', sends=True),
            function_units={'u1': unit('u1', switch='1', switch_status='2'),
                            'u2': unit('u2', switch='1', switch_status='3')})

        assert [ga for _, text, ga in texts(simulate(model, stimulus())) if ' reports ' in text] == ['2', '3']

    @pytest.mark.parametrize('units', [
        {'u1': unit('u1', switch='1')},
        {'u1': unit('u1', switch_status='2')},
        {'u1': unit('u1', 'gone', switch='1', switch_status='2')},
        {'u1': unit('u1', switch='9', switch_status='2')},
        {'u1': {'id': 'u1', 'template_id': 'switch'}}], ids=safe_id)
    def test_incomplete_units_report_nothing(self, units):
        model = project(obj('s', '1', sends=True), obj('a', '1', device='actor', receives=True),
                        obj('f', '2', device='actor', sends=True), function_units=units)

        assert not any(' reports ' in text for _, text, _ in texts(simulate(model, stimulus())))

    def test_a_status_role_is_no_command(self):
        """Sending on the status address itself must not be paired."""
        model = project(obj('s', '2', sends=True), obj('a', '2', device='actor', receives=True),
                        obj('f', '3', device='actor', sends=True),
                        function_units={'u1': unit('u1', 'dimming', switch_status='2',
                                                   switch_status_status='3')})

        assert not any(' reports ' in text for _, text, _ in texts(simulate(model, stimulus())))

    def test_a_project_without_units(self):
        model = project(obj('s', '1', sends=True))

        assert len(simulate(model, stimulus())['steps']) == 2

    def test_the_pairs_are_built_once_per_model(self):
        model = switching()

        first = logic._feedback_index(model)
        reads = model.reads

        assert logic._feedback_index(model) is first and model.reads == reads
        assert first == {'1/0/1': ['1/0/2']}


class TestRefusedStimulus:
    MODEL = (obj('s', '1', sends=True), obj('mute', '1'), obj('free', sends=True))

    @pytest.mark.parametrize('case, source', [
        (None, 'Please choose an object that sends.'), ('s', 'Please choose an object that sends.'),
        ({}, 'Please choose an object that sends.'), ({'sender_object_id': 5}, 'Please choose an object that sends.'),
        ({'sender_object_id': 'gone'}, 'Object not found.'),
        ({'sender_object_id': 'mute'}, '{label} cannot send (flag Transmit is missing).'),
        ({'sender_object_id': 'free'}, '{label} is linked to no group address.'),
        ({'sender_object_id': 's'}, 'Please enter a value.'),
        ({'sender_object_id': 's', 'value': '  \t'}, 'Please enter a value.'),
        ({'sender_object_id': 's', 'value': 1}, 'Please enter a value.')], ids=safe_id)
    def test_the_reason_is_named(self, case, source):
        with refused() as caught:
            simulate(project(*self.MODEL), case)

        assert caught.value.args[0].source == source

    def test_the_label_names_the_object(self):
        with refused() as caught:
            simulate(project(*self.MODEL), {'sender_object_id': 'mute'})

        assert 'Device mute, Text mute' in str(caught.value)

    def test_the_label_of_an_unlinked_sender_is_named(self):
        with refused() as caught:
            simulate(project(*self.MODEL), {'sender_object_id': 'free'})

        assert 'Device free, Text free' in str(caught.value)


class TestLabels:
    @pytest.mark.parametrize('name, text, label', [
        ('Actor', 'Channel A', 'Actor, Channel A'), ('Actor', '', 'Actor'), ('', 'Channel A', 'Channel A'),
        ('Actor {{0:x}}:', 'Out {{0}} - {{1:b}} : ', 'Actor, Out  -'), (None, 'x', 'x'), ('x', 7, 'x')], ids=safe_id)
    def test_placeholders_and_trailing_colons_are_removed(self, name, text, label):
        assert logic._label(name, text) == label

    def test_placeholders_are_removed_one_by_one(self):
        assert logic._label('', 'a {{1}} b {{2}} c') == 'a  b  c'

    def test_a_nameless_object(self):
        with using_language('de'):
            assert translated(logic._label('', ': '))

    def test_an_unknown_object(self):
        with using_language('de'):
            assert translated(logic._object_label(project(), 'gone'))

    def test_the_missing_assignment_is_translated(self):
        with using_language('de'):
            assert translated(logic.not_assigned())

    @pytest.mark.parametrize('text, folded', [
        ('Büro', 'buro'), ('Straße', 'strasse'), ('CAFÉ', 'cafe'), ('plain', 'plain')], ids=safe_id)
    def test_the_search_folds_accents_and_case(self, text, folded):
        assert logic._fold(text) == folded


def case_of(*expect, **changes):
    return {'stimulus': stimulus(), 'expect': [{'object_id': o, 'value': v} for o, v in expect]} | changes


def detail_source(model, case):
    with using_language('de'):
        result = run_test_case(model, case)
    return result['status'], result['detail']


class TestRunTestCase:
    def test_all_expectations_met_ignoring_case_and_blanks(self):
        model = project(obj('s', '1', sends=True), obj('a', '1', receives=True), obj('b', '1', receives=True))
        case = case_of(('a', ' AN '), ('b', 'an'), stimulus=stimulus(value='An'))

        assert run_test_case(model, case) == {'status': 'passed', 'detail': '2 of 2 expectations met'}

    @pytest.mark.parametrize('case', [{'stimulus': stimulus()}, {'stimulus': stimulus(), 'expect': []}], ids=safe_id)
    def test_without_expectation(self, case):
        model = project(obj('s', '1', sends=True))

        status, detail = detail_source(model, case)

        assert status == 'passed' and translated(detail)
        assert detail.source == 'No expectation given'

    @pytest.mark.parametrize('case', [{}, {'expect': []}], ids=safe_id)
    def test_an_impossible_stimulus_is_a_deviation_with_its_reason(self, case):
        status, detail = detail_source(project(), case)

        assert status == 'deviation'
        with using_language('de'), pytest.raises(ValueError) as caught:
            simulate(project(), {})
        assert detail == str(caught.value)

    def test_every_deviation_is_listed(self):
        model = project(obj('s', '1', sends=True), obj('a', '1', receives=True), obj('free'),
                        obj('other', '2', receives=True))
        case = case_of(('a', '0'), ('gone', '1'), ('free', '1'), ('other', ' x '))

        result = run_test_case(model, case)

        assert result['status'] == 'deviation'
        parts = result['detail'].split('; ')
        assert parts[0] == 'Device a, Text a: expected "0", actual "1"'
        assert parts[1] == f'{logic._object_label(model, "gone")}: object not found'
        assert parts[2] == f'Device free, Text free: {logic.not_assigned()}'
        assert parts[3] == 'Device other, Text other: does not react, expected "x"'

    def test_an_expectation_without_value_expects_the_empty_text(self):
        model = project(obj('s', '1', sends=True), obj('a', '1', receives=True))

        result = run_test_case(model, {'stimulus': stimulus(), 'expect': [{'object_id': 'a'}]})

        assert result['detail'] == 'Device a, Text a: expected "", actual "1"'

    def test_a_missing_reaction_without_value(self):
        model = project(obj('s', '1', sends=True), obj('a', '2'))

        result = run_test_case(model, {'stimulus': stimulus(), 'expect': [{'object_id': 'a'}]})

        assert result['detail'].endswith('expected ""')


class TestCaseLabels:
    MODEL = (obj('s', '1', sends=True), obj('a', '1'))

    def test_names_are_added_and_the_rest_stays(self):
        case = {'id': 7, 'stimulus': stimulus(), 'expect': [{'object_id': 'a', 'value': '1'}, 'noise', None]}

        result = case_labels(project(*self.MODEL), case)

        assert result == {'id': 7, 'stimulus': stimulus(), 'stimulus_label': 'Device s, Text s',
                          'expect': [{'object_id': 'a', 'value': '1', 'label': 'Device a, Text a'}]}
        assert 'label' not in case['expect'][0]

    def test_an_expectation_without_object(self):
        model = project(*self.MODEL)
        model.objects[''] = obj('', name='Empty', text='id')

        assert case_labels(model, {'expect': [{}]})['expect'] == [{'label': 'Empty, id'}]
        assert case_labels(model, {})['stimulus_label'] == 'Empty, id'

    @pytest.mark.parametrize('case', [
        None, 'text', {}, {'stimulus': 'x', 'expect': 'y'}, {'stimulus': {'sender_object_id': 3}},
        {'expect': {'object_id': 'a'}}], ids=safe_id)
    def test_an_odd_case_gives_unknown_labels(self, case):
        result = case_labels(project(*self.MODEL), case)

        assert result['expect'] == [] and result['stimulus_label']
        assert set(result) == set(case if isinstance(case, dict) else {}) | {'stimulus_label', 'expect'}


def house():
    """Spaces: floor F holds the rooms R1 and R2; the shed S is apart. Devices are listed in the location tree."""
    def room(sid, *devices, **spaces):
        return {'identifier': sid, 'type': 'Room', 'devices': list(devices), 'spaces': spaces}

    locations = {
        'House': {'type': 'Building', 'devices': ['loose'], 'spaces': {
            'Floor': {'identifier': 'F', 'type': 'Floor', 'devices': ['hall'],
                      'spaces': {'One': room('R1', 'd1'), 'Two': room('R2', 'd2')}}}},
        'Shed': room('S', 'd3')}
    return project(
        obj('o1', '1', device='d1', name='Beta', text='Wand', sends=True, location=('Floor', 'Büro')),
        obj('o2', '2', device='d2', name='alpha', text='Tür {{0:x}}:', sends=True, location=('Floor', 'Two')),
        obj('o3', '3', device='d3', name='Gamma', text='Shed', sends=True),
        obj('o4', '4', device='hall', name='alpha', text='Tür', sends=True),
        obj('mute', '5', device='d1'), obj('free', device='d1', sends=True),
        locations=locations)


def ids(result):
    return [item['id'] for item in result['items']]


class TestSenders:
    def test_objects_that_can_send_sorted_by_label_then_id(self):
        result = senders(house())

        assert ids(result) == ['o2', 'o4', 'o1', 'o3'] and result['total'] == 4
        assert result['items'][0] == {'id': 'o2', 'label': 'alpha, Tür', 'address': '2', 'room': 'Floor › Two'}
        assert result['items'][3]['room'] == ''

    @pytest.mark.parametrize('query, found', [
        ('TUR', ['o2', 'o4']), ('buro', ['o1']), ('beta wand', ['o1']), ('  alpha   two ', ['o2']),
        ('wand two', []), ('x', []), ('', ['o2', 'o4', 'o1', 'o3']), ('floor', ['o2', 'o1']), ('{{0', [])],
        ids=safe_id)
    def test_every_term_must_be_in_device_text_or_room(self, query, found):
        assert ids(senders(house(), query)) == found

    @pytest.mark.parametrize('query', [None, 5])
    def test_a_query_that_is_no_text_finds_all(self, query):
        assert senders(house(), query)['total'] == 4

    @pytest.mark.parametrize('limit, shown', [(2, 2), (0, 0), (-1, 0), (1, 1)])
    def test_the_limit_cuts_the_items_but_not_the_total(self, limit, shown):
        result = senders(house(), limit=limit)

        assert len(result['items']) == shown and result['total'] == 4

    def test_the_default_limit(self):
        model = project(*[obj(f'o{n:02}', '1', sends=True) for n in range(31)])

        assert len(senders(model)['items']) == 30

    def test_the_longest_query(self):
        assert senders(house(), 'a' * 80)['total'] == 0

    def test_blanks_do_not_count_for_the_length(self):
        assert senders(house(), ' ' * 100 + 'beta')['total'] == 1

    def test_a_too_long_query_is_refused(self):
        with refused() as caught:
            senders(house(), 'a' * 81)

        assert '80' in str(caught.value)

    @pytest.mark.parametrize('space, found', [
        ('F', ['o2', 'o4', 'o1']), ('R1', ['o1']), ('S', ['o3'])])
    def test_a_space_holds_the_devices_of_the_spaces_below_it(self, space, found):
        assert ids(senders(house(), space_id=space)) == found

    def test_an_unknown_space_is_refused(self):
        with refused():
            senders(house(), space_id='R9')

    def test_spaces_below_a_space_without_identifier_are_found(self):
        room = {'identifier': 'R', 'type': 'Room', 'devices': ['d'], 'spaces': {}}
        model = project(obj('o', '1', device='d', sends=True),
                        locations={'B': {'type': 'Building', 'devices': [], 'spaces': {'r': room}}})

        assert ids(senders(model, space_id='R')) == ['o']

    def test_a_space_without_device_list(self):
        model = project(obj('o', '1', device='d', sends=True),
                        locations={'r': {'identifier': 'R', 'type': 'Room'}})

        assert senders(model, space_id='R') == {'items': [], 'total': 0}
