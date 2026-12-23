import pytest

from knxplain import i18n
from knxplain.projects.model import GroupAddress, Participant
from knxplain.transport.plain_text import describe_telegram


@pytest.fixture(autouse=True)
def english(monkeypatch):
    monkeypatch.setitem(i18n._state, 'language', 'en')


def participant(device, number, text, sends):
    return Participant(f'{device}/{number}', device, '', number, text, '', sends, not sends)


class FakeModel:
    """The parts of ProjectModel that the monitor text reads."""

    def __init__(self):
        self.reads = 0
        self.raw = {
            'locations': {'Haus': {'identifier': 'b1', 'type': 'Building', 'spaces': {
                'EG': {'identifier': 'f1', 'type': 'Floor', 'spaces': {
                    'Küche': {'identifier': 'r1', 'type': 'Room', 'spaces': {}}}}}}},
            'function_units': {'u1': {'id': 'u1', 'name': 'Deckenlicht', 'room_id': 'r1',
                                      'roles': {'switch': {'address': '1/1/1'}, 'status': {'address': '1/1/2'}}},
                               'u2': {'id': 'u2', 'name': 'Heizung', 'room_id': None,
                                      'roles': {'set': {'address': '3/0/1'}}}},
            'devices': {'d1': {'individual_address': '1.1.4', 'name': 'Taster Küche'},
                        'd2': {'individual_address': '1.1.7', 'name': 'Schaltaktor'}},
        }
        self.names = {'d1': 'Taster Küche', 'd2': 'Schaltaktor'}
        self.group_addresses = {
            '1/1/1': GroupAddress('1/1/1', 'Licht schalten', '1.001', '1', '1/1', (
                participant('d1', 5, 'Taste oben: {{ChNo}}', True), participant('d1', 2, 'Taste links', True),
                participant('d2', 0, 'Kanal A', False))),
            '5/0/0': GroupAddress('5/0/0', 'Zentral Aus', '1.001', '5', '5/0', ()),
        }

    def project_data(self):
        self.reads += 1
        return self.raw

    def device_name(self, device_id):
        return self.names.get(device_id, '')


@pytest.fixture
def model():
    return FakeModel()


class TestDescribeTelegram:
    def test_switch_telegram_names_device_object_function_and_room(self, model):
        event = {'source': '1.1.4', 'destination': '1/1/1', 'service': 'GroupValueWrite', 'value': 'True',
                 'unit': None, 'raw': '0x01'}
        assert describe_telegram(model, event) == {
            'function': 'Deckenlicht', 'function_id': 'u1', 'room': 'Haus › EG › Küche',
            'sender_name': 'Taster Küche', 'plain': 'Taster Küche, Taste links switches Deckenlicht: Ein'}

    @pytest.mark.parametrize('value, shown', [('Switch.OFF', 'Aus'), ('off', 'Aus'), ('ON', 'Ein'),
                                              ('Switch.on', 'Ein')])
    def test_switch_values_become_the_canonical_words(self, model, value, shown):
        event = {'source': '1.1.7', 'destination': '1/1/2', 'service': 'GroupValueResponse', 'value': value}
        assert describe_telegram(model, event)['plain'] == f'Schaltaktor reports Deckenlicht: {shown}'

    def test_other_values_keep_their_unit_and_function_without_room(self, model):
        event = {'source': '1.1.7', 'destination': '3/0/1', 'service': 'GroupValueWrite', 'value': '21.5',
                 'unit': '°C'}
        result = describe_telegram(model, event)
        assert result['plain'] == 'Schaltaktor sets Heizung: 21.5 °C'
        assert (result['function'], result['room']) == ('Heizung', None)

    def test_read_request_has_no_value(self, model):
        event = {'source': '1.1.7', 'destination': '1/1/1', 'service': 'GroupValueRead', 'value': 'True'}
        assert describe_telegram(model, event)['plain'] == 'Schaltaktor reads Deckenlicht'

    def test_without_value_the_raw_bytes_are_shown(self, model):
        event = {'source': '1.1.7', 'destination': '1/1/1', 'service': 'GroupValueWrite', 'value': '  ',
                 'unit': 'ignored', 'raw': '0a0b'}
        assert describe_telegram(model, event)['plain'] == 'Schaltaktor sets Deckenlicht: 0a0b'

    def test_address_without_function_uses_the_group_name(self, model):
        event = {'source': '1.1.4', 'destination': '5/0/0', 'service': 'GroupValueWrite', 'value': 'False'}
        result = describe_telegram(model, event)
        assert result['plain'] == 'Taster Küche switches Zentral Aus: Aus'
        assert (result['function'], result['function_id'], result['room']) == (None, None, None)

    def test_unknown_sender_and_address_are_named_as_they_are(self, model):
        event = {'source': ' 1.1.99 ', 'destination': '9/9/9', 'service': 'GroupValueWrite', 'value': '7'}
        result = describe_telegram(model, event)
        assert result['plain'] == '1.1.99 sets 9/9/9 (unknown group address): 7'
        assert result['sender_name'] is None

    def test_an_empty_event_still_gives_a_sentence(self, model):
        result = describe_telegram(model, {'source': None, 'value': 3})
        assert result['plain'] == 'Unknown sender sets no target (unknown group address)'

    def test_project_without_functions_or_roles_still_describes(self, model):
        del model.raw['function_units']['u1']['roles']
        model.raw['function_units']['u2']['roles'] = {}
        result = describe_telegram(model, {'source': '1.1.4', 'destination': '1/1/1', 'value': 'True'})
        assert result['function'] is None
        bare = FakeModel()
        del bare.raw['function_units']
        assert describe_telegram(bare, {'source': '1.1.4', 'destination': '5/0/0'})['function'] is None

    def test_the_lookup_is_built_once_per_model(self, model):
        event = {'source': '1.1.4', 'destination': '1/1/1', 'service': 'GroupValueWrite', 'value': 'True'}
        describe_telegram(model, event)
        describe_telegram(model, event)
        assert model.reads == 1
        assert FakeModel().reads == 0
