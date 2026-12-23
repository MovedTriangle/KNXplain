"""Switch controls from project data: which objects can be switched, their feedback, and the state per control."""
import asyncio
import copy
import dataclasses
from datetime import datetime, timedelta

import pytest

from configuration.conftest import refused, translated
from devices.profile_data import (EPOCH, STATUS_DPT, SWITCH_DPT, FakeBus, FixedClock, RawProject, bus_event,
                                  channel_project)
from downloads.ids import safe_id
from knxplain.devices import controls as controls_module
from knxplain.devices.controls import (FEEDBACK_TIMEOUT, STATE_MAX_AGE, ControlNotFound, ControlUnavailable,
                                       SwitchBinding, SwitchControls, SwitchState, bus_not_connected, control_id,
                                       discover_switches)
from knxplain.i18n import language, using_language

NO_ADDRESS = 'No group address is linked.'
SEVERAL_ADDRESSES = 'Several group addresses are linked; the target is not clear.'
WRONG_TYPE = 'The group address has no matching data type.'
DATA_SECURE = 'KNX Data Secure is not yet supported for control.'
CENTRAL = 'Central function: no clear feedback for all switched outputs.'
SEVERAL_SWITCHES = 'Several switch objects have the same channel name; the feedback is not clear.'
NO_CHANNEL = 'There is no clear channel assignment for a status feedback.'
NO_STATUS = 'There is no clear status feedback in the same channel.'
SAME_ADDRESS = 'Switch address and status address are the same; there is no independent feedback.'
SHARED_STATUS = 'Several channels of this device use the status address.'
SWITCH_FUNCTIONS = ('switch', 'switch on/off', 'switching', 'schalten', 'ein/aus', 'on/off')
STATUS_FUNCTIONS = ('state', 'status', 'switch status', 'schaltstatus', 'status on/off', 'status ein/aus')


def discover(project):
    return discover_switches(project.model())


def only(bindings):
    assert len(bindings) == 1
    return next(iter(bindings.values()))


def reason_source(text):
    assert translated(text)
    return text.source


class TestControlId:
    @pytest.mark.parametrize('object_id, expected', [
        ('abc', 'switch-YWJj'), ('ab', 'switch-YWI'), ('a', 'switch-YQ'), ('>>>', 'switch-Pj4-'),
        ('???', 'switch-Pz8_'), ('\u00fc', 'switch-w7w'), ('abW', 'switch-YWJX'), ('abWX', 'switch-YWJXWA'),
    ], ids=safe_id)
    def test_the_id_is_the_url_safe_base64_of_the_object_id_without_padding(self, object_id, expected):
        assert control_id(object_id) == expected

    def test_the_id_of_a_project_object_is_stable_and_free_of_slashes(self):
        identifier = control_id('d' * 32 + '/O-1_R-1')
        assert identifier == control_id('d' * 32 + '/O-1_R-1') and '/' not in identifier


class TestErrors:
    def test_a_missing_control_is_a_kind_of_unavailable_control_and_a_value_error(self):
        assert issubclass(ControlNotFound, ControlUnavailable) and issubclass(ControlUnavailable, ValueError)

    def test_the_text_of_a_missing_bus_is_translated(self):
        assert translated(bus_not_connected())


class TestValueObjects:
    def test_a_binding_without_central_and_shared_receivers_has_the_defaults(self):
        binding = SwitchBinding('id', 'object', 'device', 1, None, None, None, None, None)
        assert binding.central is False and binding.shared_receivers == ()

    def test_a_binding_cannot_be_changed(self):
        binding = SwitchBinding('id', 'object', 'device', 1, None, None, None, None, None)
        with pytest.raises(dataclasses.FrozenInstanceError):
            binding.central = True

    def test_a_new_state_knows_nothing(self):
        assert SwitchState() == SwitchState(None, None, 0.0, None, 0.0)


class TestWhichObjectsAreSwitches:
    @staticmethod
    def single(function='Switch', hardware='Switch Actuator', dpt=SWITCH_DPT, write=True, communication=True,
               text='Channel A'):
        project = RawProject()
        device = project.device(1, hardware=hardware)
        project.object(device, 'O-1', 1, text, function, dpt, write=write, communication=communication)
        return project

    def test_a_receiving_object_of_an_actuator_with_the_switch_type_and_function_is_a_switch(self):
        bindings = discover(self.single())
        binding = only(bindings)
        object_id = '0' * 31 + '1/O-1'
        assert (binding.id, binding.object_id, binding.number) == (control_id(object_id), object_id, 1)
        assert binding.device == '0' * 31 + '1'

    @pytest.mark.parametrize('function', SWITCH_FUNCTIONS)
    def test_each_known_switch_function_counts(self, function):
        assert len(discover(self.single(function=function))) == 1

    @pytest.mark.parametrize('function', ['SWITCH', 'Switch On/Off', 'Schalten', 'EIN/AUS', 'Switch:', 'Switch ',
                                          'Switch {{ChNo}}', '  switch  : '], ids=safe_id)
    def test_case_colons_blanks_and_placeholders_do_not_matter(self, function):
        assert len(discover(self.single(function=function))) == 1

    @pytest.mark.parametrize('function', ['', 'Dimming', 'Status', 'Switching status', 'Value', 'switch on',
                                          'XXswitch'], ids=safe_id)
    def test_another_function_is_no_switch(self, function):
        assert discover(self.single(function=function)) == {}

    @pytest.mark.parametrize('hardware', ['Switch Actuator', 'Schaltaktor', 'DIMM 4', 'Rollladen 8', 'SHUTTER 2',
                                          'Jalousie', 'Blind 4'])
    def test_an_actuator_is_recognized_by_the_name_of_its_hardware(self, hardware):
        assert len(discover(self.single(hardware=hardware))) == 1

    @pytest.mark.parametrize('hardware', ['Push button', '', 'Sensor 4'])
    def test_an_object_of_another_device_is_no_switch(self, hardware):
        assert discover(self.single(hardware=hardware)) == {}

    def test_an_object_that_does_not_receive_is_no_switch(self):
        assert discover(self.single(write=False)) == {}

    @pytest.mark.parametrize('dpt', [None, {'main': 1, 'sub': None}, {'main': 1, 'sub': 2}, {'main': 1, 'sub': 11},
                                     {'main': 5, 'sub': 1}], ids=safe_id)
    def test_an_object_without_the_switch_type_is_no_switch(self, dpt):
        assert discover(self.single(dpt=dpt)) == {}

    def test_an_object_with_the_communication_flag_off_is_no_switch(self):
        assert discover(self.single(communication=False)) == {}

    def test_a_missing_communication_flag_counts_as_on(self):
        project = self.single()
        raw = project.raw()
        del next(iter(raw['communication_objects'].values()))['flags']['communication']
        assert len(discover_switches(type(project.model())(raw))) == 1

    def test_the_type_may_be_one_of_several(self):
        project = RawProject()
        device = project.device(1)
        project.object(device, 'O-1', 1, 'Channel A', 'Switch', write=True)
        raw = project.raw()
        next(iter(raw['communication_objects'].values()))['dpts'] = [{'main': 5, 'sub': 1}, SWITCH_DPT]
        assert len(discover_switches(type(project.model())(raw))) == 1

    def test_a_project_without_switches_has_no_controls(self):
        assert discover(RawProject()) == {}


class TestCommandAddress:
    @staticmethod
    def command(links=('1/1/1',), group_dpt=SWITCH_DPT, secure=False):
        project = RawProject()
        device = project.device(1)
        project.switch(device, 'O-1', 1, links=links)
        for address in links:
            project.group(address, dpt=group_dpt, data_secure=secure)
        return only(discover(project))

    def test_a_single_linked_group_address_is_the_target(self):
        binding = self.command()
        assert (binding.command_address, binding.reason) == ('1/1/1', None)

    def test_an_object_without_a_link_has_no_target(self):
        binding = self.command(links=())
        assert binding.command_address is None and reason_source(binding.reason) == NO_ADDRESS

    def test_an_object_with_several_links_has_no_clear_target(self):
        binding = self.command(links=('1/1/1', '1/1/2'))
        assert binding.command_address is None and reason_source(binding.reason) == SEVERAL_ADDRESSES

    @pytest.mark.parametrize('dpt', [None, {'main': 1, 'sub': None}, SWITCH_DPT], ids=safe_id)
    def test_a_group_address_without_type_or_with_a_switch_type_fits(self, dpt):
        assert self.command(group_dpt=dpt).reason is None

    @pytest.mark.parametrize('dpt', [STATUS_DPT, {'main': 5, 'sub': 1}, {'main': 1, 'sub': 2}], ids=safe_id)
    def test_a_group_address_with_another_type_does_not_fit_a_command(self, dpt):
        binding = self.command(group_dpt=dpt)
        assert binding.command_address is None and reason_source(binding.reason) == WRONG_TYPE

    def test_a_group_address_that_the_project_does_not_list_does_not_fit(self):
        project = RawProject()
        device = project.device(1)
        project.switch(device, 'O-1', 1, links=('1/1/1',))
        raw = project.raw()
        del raw['group_addresses']['1/1/1']
        binding = only(discover_switches(type(project.model())(raw)))
        assert reason_source(binding.reason) == WRONG_TYPE

    def test_a_secured_group_address_is_refused(self):
        binding = self.command(secure=True)
        assert binding.command_address is None and reason_source(binding.reason) == DATA_SECURE

    def test_a_group_address_with_a_wrong_type_is_reported_before_security(self):
        assert reason_source(self.command(group_dpt={'main': 5, 'sub': 1}, secure=True).reason) == WRONG_TYPE


class TestFeedback:
    def test_the_status_object_of_the_same_channel_gives_the_feedback(self):
        project, device = channel_project()
        binding = only(project_switches(project))
        assert binding.feedback_object == f'{device}/O-2'
        assert (binding.feedback_address, binding.feedback_reason) == ('1/5/1', None)

    @pytest.mark.parametrize('function', STATUS_FUNCTIONS)
    def test_each_known_status_function_counts(self, function):
        project = RawProject()
        device = project.device(1)
        project.switch(device, 'O-1', 1, links=('1/1/1',))
        project.status(device, 'O-2', 2, function=function, links=('1/5/1',))
        assert only(project_switches(project)).feedback_address == '1/5/1'

    @pytest.mark.parametrize('function', ['STATUS', 'Switch Status', 'State:', 'Status {{ChNo}}'], ids=safe_id)
    def test_case_colons_and_placeholders_do_not_matter_for_the_status_function(self, function):
        project = RawProject()
        device = project.device(1)
        project.switch(device, 'O-1', 1, links=('1/1/1',))
        project.status(device, 'O-2', 2, function=function, links=('1/5/1',))
        assert only(project_switches(project)).feedback_address == '1/5/1'

    @pytest.mark.parametrize('text', ['Channel A', 'channel b', 'CHANNEL x', 'Kanal 1', 'kanal 12', 'Channel A:',
                                      ' Channel A ', 'Channel  A'], ids=safe_id)
    def test_a_channel_name_is_channel_or_kanal_and_a_word(self, text):
        project = RawProject()
        device = project.device(1)
        project.switch(device, 'O-1', 1, text=text, links=('1/1/1',))
        project.status(device, 'O-2', 2, text=text, links=('1/5/1',))
        assert only(project_switches(project)).feedback_reason is None

    @pytest.mark.parametrize('text', ['Channel', 'Channelx', 'Output A', 'Channel {{ChNo}}', 'Xchannel A', '',
                                      'A Channel B'], ids=safe_id)
    def test_a_name_without_a_channel_has_no_clear_assignment(self, text):
        project = RawProject()
        device = project.device(1)
        project.switch(device, 'O-1', 1, text=text, links=('1/1/1',))
        project.status(device, 'O-2', 2, text=text, links=('1/5/1',))
        binding = only(project_switches(project))
        assert binding.feedback_object is None and binding.feedback_address is None
        assert reason_source(binding.feedback_reason) == NO_CHANNEL

    @pytest.mark.parametrize('text', ['Central Channel A', 'Zentral Channel A', 'Channel A central',
                                      'Channel ZENTRAL'], ids=safe_id)
    def test_a_central_function_has_no_clear_feedback(self, text):
        project = RawProject()
        device = project.device(1)
        project.switch(device, 'O-1', 1, text=text, links=('1/1/1',))
        project.status(device, 'O-2', 2, text=text, links=('1/5/1',))
        binding = only(project_switches(project))
        assert binding.central is True and binding.feedback_object is None
        assert reason_source(binding.feedback_reason) == CENTRAL

    def test_a_normal_switch_is_not_central(self):
        project, _ = channel_project()
        assert only(project_switches(project)).central is False

    def test_two_switch_objects_with_the_same_channel_name_have_no_clear_feedback(self):
        project, device = channel_project()
        project.switch(device, 'O-3', 3, links=('1/1/2',))
        bindings = project_switches(project)
        assert len(bindings) == 2
        assert {reason_source(b.feedback_reason) for b in bindings.values()} == {SEVERAL_SWITCHES}
        assert all(b.feedback_address is None and b.feedback_object is None for b in bindings.values())

    def test_a_switch_of_another_channel_with_another_name_does_not_disturb(self):
        project, device = channel_project()
        project.switch(device, 'O-3', 3, text='Channel B', links=('1/1/2',))
        project.status(device, 'O-4', 4, text='Channel B', links=('1/5/2',))
        feedback = {b.number: b.feedback_address for b in project_switches(project).values()}
        assert feedback == {1: '1/5/1', 3: '1/5/2'}

    def test_a_switch_with_the_same_name_in_another_device_does_not_disturb(self):
        project, _ = channel_project()
        other = project.device(2)
        project.switch(other, 'O-1', 1, links=('1/1/2',))
        project.status(other, 'O-2', 2, links=('1/5/2',))
        feedback = {b.device: b.feedback_address for b in project_switches(project).values()}
        assert sorted(feedback.values()) == ['1/5/1', '1/5/2']

    @pytest.mark.parametrize('change', [
        dict(transmit=False), dict(dpt={'main': 5, 'sub': 1}), dict(function='Value'), dict(communication=False),
        dict(text='Channel B'),
    ], ids=['not_sending', 'other_type', 'other_function', 'communication_off', 'other_channel'])
    def test_an_object_that_is_no_status_of_the_channel_gives_no_feedback(self, change):
        project = RawProject()
        device = project.device(1)
        project.switch(device, 'O-1', 1, links=('1/1/1',))
        values = dict(text='Channel A', function='Status', dpt=STATUS_DPT, transmit=True, communication=True)
        values.update(change)
        project.object(device, 'O-2', 2, values['text'], values['function'], values['dpt'], transmit=values['transmit'],
                       links=('1/5/1',), communication=values['communication'])
        binding = only(project_switches(project))
        assert binding.feedback_object is None and reason_source(binding.feedback_reason) == NO_STATUS

    def test_a_status_object_without_a_communication_flag_counts_as_communicating(self):
        project, _ = channel_project()
        raw = project.raw()
        del raw['communication_objects'][f'{"0" * 31}1/O-2']['flags']['communication']
        assert only(discover_switches(type(project.model())(raw))).feedback_address == '1/5/1'

    def test_the_status_may_have_the_switch_type_too(self):
        project = RawProject()
        device = project.device(1)
        project.switch(device, 'O-1', 1, links=('1/1/1',))
        project.object(device, 'O-2', 2, 'Channel A', 'Status', SWITCH_DPT, transmit=True, links=('1/5/1',))
        assert only(project_switches(project)).feedback_address == '1/5/1'

    def test_the_status_may_also_receive(self):
        project = RawProject()
        device = project.device(1)
        project.switch(device, 'O-1', 1, links=('1/1/1',))
        project.object(device, 'O-2', 2, 'Channel A', 'Status', STATUS_DPT, write=True, transmit=True,
                       links=('1/5/1',))
        assert only(project_switches(project)).feedback_address == '1/5/1'

    def test_two_status_objects_in_one_channel_are_not_clear(self):
        project, device = channel_project()
        project.status(device, 'O-3', 3, links=('1/5/2',))
        binding = only(project_switches(project))
        assert binding.feedback_object is None and reason_source(binding.feedback_reason) == NO_STATUS

    def test_the_same_address_for_command_and_status_is_no_independent_feedback(self):
        project, device = channel_project(status_links=('1/1/1',))
        binding = only(project_switches(project))
        assert binding.feedback_object == f'{device}/O-2' and binding.feedback_address is None
        assert reason_source(binding.feedback_reason) == SAME_ADDRESS

    @pytest.mark.parametrize('links, source', [((), NO_ADDRESS), (('1/5/1', '1/5/2'), SEVERAL_ADDRESSES)],
                             ids=['no_link', 'two_links'])
    def test_a_status_object_without_a_clear_address_gives_its_own_reason(self, links, source):
        project, device = channel_project(status_links=links)
        binding = only(project_switches(project))
        assert binding.feedback_object == f'{device}/O-2' and binding.feedback_address is None
        assert reason_source(binding.feedback_reason) == source

    @pytest.mark.parametrize('dpt', [None, {'main': 1, 'sub': None}, SWITCH_DPT, STATUS_DPT], ids=safe_id)
    def test_a_status_address_may_carry_the_status_or_switch_type(self, dpt):
        project, _ = channel_project()
        project.group('1/5/1', dpt=dpt)
        assert only(project_switches(project)).feedback_address == '1/5/1'

    def test_a_status_address_with_another_type_is_refused(self):
        project, _ = channel_project()
        project.group('1/5/1', dpt={'main': 5, 'sub': 1})
        binding = only(project_switches(project))
        assert binding.feedback_address is None and reason_source(binding.feedback_reason) == WRONG_TYPE

    def test_a_secured_status_address_is_refused(self):
        project, _ = channel_project()
        project.group('1/5/1', data_secure=True)
        binding = only(project_switches(project))
        assert binding.feedback_address is None and reason_source(binding.feedback_reason) == DATA_SECURE

    def test_a_status_address_shared_by_two_channels_of_a_device_is_dropped_for_both(self):
        project, device = channel_project(status_links=('1/5/1',))
        project.switch(device, 'O-3', 3, text='Channel B', links=('1/1/2',))
        project.status(device, 'O-4', 4, text='Channel B', links=('1/5/1',))
        bindings = project_switches(project)
        assert len(bindings) == 2
        for binding in bindings.values():
            assert binding.feedback_address is None and reason_source(binding.feedback_reason) == SHARED_STATUS
            assert binding.feedback_object is not None

    def test_a_status_address_shared_by_two_devices_stays(self):
        project, _ = channel_project()
        other = project.device(2)
        project.switch(other, 'O-1', 1, links=('1/1/2',))
        project.status(other, 'O-2', 2, links=('1/5/1',))
        assert {b.feedback_address for b in project_switches(project).values()} == {'1/5/1'}

    def test_channels_without_feedback_are_not_counted_as_sharing(self):
        project = RawProject()
        device = project.device(1)
        project.switch(device, 'O-1', 1, text='Output A', links=('1/1/1',))
        project.switch(device, 'O-2', 2, text='Output B', links=('1/1/2',))
        reasons = {reason_source(b.feedback_reason) for b in project_switches(project).values()}
        assert reasons == {NO_CHANNEL}

    def test_a_channel_with_its_own_status_address_keeps_it_when_two_other_channels_share_one(self):
        project, device = channel_project(status_links=('1/5/9',))
        for number, ga in ((3, '1/1/2'), (5, '1/1/3')):
            project.switch(device, f'O-{number}', number, text=f'Channel {number}', links=(ga,))
            project.status(device, f'O-{number + 1}', number + 1, text=f'Channel {number}', links=('1/5/1',))
        feedback = {b.number: b.feedback_address for b in project_switches(project).values()}
        assert feedback == {1: '1/5/9', 3: None, 5: None}

    def test_the_reason_of_a_missing_status_address_is_not_hidden_by_a_missing_command_address(self):
        project, _ = channel_project(switch_links=(), status_links=())
        binding = only(project_switches(project))
        assert reason_source(binding.feedback_reason) != SAME_ADDRESS


def project_switches(project):
    return discover(project)


class TestSharedReceivers:
    def test_the_other_receivers_of_the_command_address_are_listed(self):
        project, device = channel_project()
        other = project.device(2, name='Second actor')
        project.switch(other, 'O-7', 7, text='Output {{ChNo}}:', function='Switch', links=('1/1/1',))
        binding = next(b for b in project_switches(project).values() if b.device == device)
        assert len(binding.shared_receivers) == 1
        text = binding.shared_receivers[0]
        assert translated(text)
        assert text.values == {'device': 'Second actor', 'object': 'Output', 'number': 7}

    def test_the_object_itself_is_not_listed(self):
        project, _ = channel_project()
        assert only(project_switches(project)).shared_receivers == ()

    def test_a_sender_on_the_address_is_not_a_receiver(self):
        project, _ = channel_project()
        sensor = project.device(2, name='Button', hardware='Push button')
        project.object(sensor, 'O-1', 1, 'Key', 'Switch', transmit=True, links=('1/1/1',))
        assert only(project_switches(project)).shared_receivers == ()

    def test_several_receivers_are_listed_in_the_order_of_device_name_and_object_number(self):
        project, device = channel_project()
        for number, name, local in ((3, 'Zeta', 'O-9'), (2, 'Alpha', 'O-5'), (1, 'Alpha', 'O-2')):
            other = project.device(number + 10, name=name)
            project.switch(other, local, int(local[2:]), links=('1/1/1',))
        binding = next(b for b in project_switches(project).values() if b.device == device)
        assert [(t.values['device'], t.values['number']) for t in binding.shared_receivers] == [
            ('Alpha', 2), ('Alpha', 5), ('Zeta', 9)]

    def test_an_object_without_a_target_has_no_other_receivers(self):
        project, _ = channel_project(switch_links=())
        assert only(project_switches(project)).shared_receivers == ()


def make_rig(monkeypatch, project=None, *, connected=True):
    project = project or channel_project()[0]
    return Rig(monkeypatch, project, connected)


class Rig:
    """A SwitchControls over a project and a fake bus, with the clock under control."""

    def __init__(self, monkeypatch, project, connected):
        self.project, self.bus, self.clock = project, FakeBus(connected=connected), FixedClock()
        self.model = project.model()
        self.bus_holder = [self.bus]
        self.controls = SwitchControls(lambda: self.model, lambda: self.bus_holder[0])
        monkeypatch.setattr(controls_module, 'time', self.clock)
        self.key = control_id(f'{"0" * 31}1/O-1')

    def run(self, coroutine):
        return asyncio.run(coroutine)

    def snapshot(self):
        return self.controls.snapshot(self.key)


@pytest.fixture
def rig(monkeypatch):
    return make_rig(monkeypatch)


@pytest.fixture
def fixed_now(monkeypatch):
    """`datetime.now()` of the controls: one moment that a test can set. It is the time of the default telegram."""
    class Fixed(datetime):
        moment = EPOCH + timedelta(seconds=10)

        @classmethod
        def now(cls, tz=None):
            return cls.moment if tz is None else cls.moment.astimezone(tz)

    monkeypatch.setattr(controls_module, 'datetime', Fixed)
    return Fixed


class TestRequireBinding:
    def test_a_known_control_gives_its_binding(self, rig):
        assert rig.controls.require_binding(rig.key).command_address == '1/1/1'

    def test_an_unknown_control_is_refused_with_a_translated_text(self, rig):
        with refused(ControlNotFound):
            rig.controls.require_binding('switch-nothing')

    def test_the_status_object_is_no_control(self, rig):
        with refused(ControlNotFound):
            rig.controls.require_binding(control_id('0' * 31 + '1/O-2'))


class TestSnapshotFields:
    def test_a_connected_control_with_feedback_is_enabled_for_switching_and_reading(self, rig):
        shot = rig.snapshot()
        assert shot['id'] == rig.key and shot['object_id'] == '0' * 31 + '1/O-1' and shot['object_number'] == 1
        assert shot['device'] == '0' * 31 + '1' and shot['device_name'] == 'Actor'
        assert shot['command_address'] == '1/1/1' and shot['feedback_address'] == '1/5/1'
        assert (shot['enabled'], shot['read_enabled'], shot['reason'], shot['feedback_reason']) == (
            True, True, None, None)
        assert shot['central'] is False and shot['shared_receivers'] == []
        assert (shot['value'], shot['updated_at'], shot['last_command']) == (None, None, None)

    def test_the_label_is_the_name_of_the_group_address(self, rig):
        rig.project.group('1/1/1', name='Dining light')
        rig.model = rig.project.model()
        assert rig.snapshot()['label'] == 'Dining light'

    def test_without_a_target_the_label_is_the_text_and_function_of_the_object(self, monkeypatch):
        project, _ = channel_project(switch_links=())
        rig = make_rig(monkeypatch, project)
        shot = rig.snapshot()
        assert shot['label'] == 'Channel A \u2013 Switch' and shot['command_address'] is None
        assert shot['enabled'] is False and translated(shot['reason'])

    def test_the_other_receivers_are_a_list_of_texts(self, monkeypatch):
        project, _ = channel_project()
        other = project.device(2, name='Second actor')
        project.switch(other, 'O-7', 7, links=('1/1/1',))
        shot = make_rig(monkeypatch, project).snapshot()
        assert isinstance(shot['shared_receivers'], list) and len(shot['shared_receivers']) == 1

    def test_without_a_connection_the_control_is_disabled_with_a_translated_reason(self, monkeypatch):
        shot = make_rig(monkeypatch, connected=False).snapshot()
        assert (shot['enabled'], shot['read_enabled']) == (False, False)
        assert translated(shot['reason'])

    def test_without_a_bus_monitor_the_control_is_disabled_too(self, rig):
        rig.bus_holder[0] = None
        assert (rig.snapshot()['enabled'], rig.snapshot()['read_enabled']) == (False, False)

    def test_the_reason_of_the_binding_comes_before_the_missing_connection(self, monkeypatch):
        project, _ = channel_project(switch_links=())
        shot = make_rig(monkeypatch, project, connected=False).snapshot()
        assert reason_source(shot['reason']) == NO_ADDRESS

    def test_a_control_without_feedback_cannot_be_read(self, monkeypatch):
        project, _ = channel_project(status_links=())
        shot = make_rig(monkeypatch, project).snapshot()
        assert shot['read_enabled'] is False and shot['enabled'] is True
        assert reason_source(shot['feedback_reason']) == NO_ADDRESS

    def test_an_unknown_control_has_no_snapshot(self, rig):
        with refused(ControlNotFound):
            rig.controls.snapshot('switch-nothing')

    def test_the_snapshots_list_every_control(self, monkeypatch):
        project, device = channel_project()
        project.switch(device, 'O-3', 3, text='Channel B', links=('1/1/2',))
        project.status(device, 'O-4', 4, text='Channel B', links=('1/5/2',))
        shots = make_rig(monkeypatch, project).controls.snapshots()
        assert [shot['object_number'] for shot in shots] == [1, 3]

    def test_a_project_without_controls_has_no_snapshots(self, monkeypatch):
        assert make_rig(monkeypatch, RawProject()).controls.snapshots() == []


class TestObserve:
    def test_a_status_telegram_of_the_device_sets_the_state(self, rig):
        rig.clock.now = 1000.0
        rig.controls.observe(bus_event(value=1))
        shot = rig.snapshot()
        assert shot['value'] is True and shot['updated_at'] == bus_event().timestamp.isoformat()
        rig.controls.observe(bus_event(value=0))
        assert rig.snapshot()['value'] is False

    @pytest.mark.parametrize('service', ['GroupValueWrite', 'GroupValueResponse'])
    def test_a_write_and_a_response_count(self, rig, service):
        rig.controls.observe(bus_event(service=service))
        assert rig.snapshot()['value'] is True

    @pytest.mark.parametrize('overrides', [
        dict(source='1.1.6'), dict(source='9.9.9'), dict(destination='1/1/1'), dict(destination='7/7/7'),
        dict(service='GroupValueRead'), dict(raw='0x02'), dict(raw=''), dict(raw='0x1'), dict(raw='1'),
        dict(timestamp=EPOCH - timedelta(microseconds=1)),
    ], ids=safe_id)
    def test_a_telegram_that_is_no_feedback_of_the_device_changes_nothing(self, rig, overrides):
        rig.controls.observe(bus_event(**overrides))
        assert rig.snapshot()['value'] is None

    def test_a_telegram_from_the_time_of_the_connection_counts(self, rig):
        rig.controls.observe(bus_event(timestamp=EPOCH))
        assert rig.snapshot()['value'] is True

    def test_without_a_connection_nothing_is_noted(self, monkeypatch):
        rig = make_rig(monkeypatch, connected=False)
        rig.controls.observe(bus_event())
        rig.bus.connected = True
        assert rig.snapshot()['value'] is None

    def test_without_a_bus_monitor_nothing_is_noted(self, rig):
        rig.bus_holder[0] = None
        rig.controls.observe(bus_event())
        rig.bus_holder[0] = rig.bus
        assert rig.snapshot()['value'] is None

    def test_every_control_is_checked_not_only_the_first(self, monkeypatch):
        project, device = channel_project()
        project.switch(device, 'O-3', 3, text='Channel B', links=('1/1/2',))
        project.status(device, 'O-4', 4, text='Channel B', links=('1/5/2',))
        rig = make_rig(monkeypatch, project)
        rig.controls.observe(bus_event(destination='1/5/2', value=1))
        second = rig.controls.snapshot(control_id(f'{"0" * 31}1/O-3'))
        assert second['value'] is True and rig.snapshot()['value'] is None

    def test_the_device_of_the_source_decides_not_only_the_address(self, monkeypatch):
        project, _ = channel_project()
        other = project.device(2, address='1.1.2')
        project.switch(other, 'O-1', 1, links=('1/1/2',))
        project.status(other, 'O-2', 2, links=('1/5/2',))
        rig = make_rig(monkeypatch, project)
        rig.controls.observe(bus_event(source='1.1.2', destination='1/5/1'))
        assert rig.snapshot()['value'] is None

    def test_a_reconnection_forgets_the_state(self, rig):
        rig.controls.observe(bus_event())
        rig.bus.connection_epoch = EPOCH + timedelta(seconds=20)
        assert rig.snapshot()['value'] is None

    def test_the_state_stays_while_the_connection_stays(self, rig):
        rig.controls.observe(bus_event())
        rig.snapshot()
        assert rig.snapshot()['value'] is True

    def test_a_new_project_model_forgets_the_state(self, rig):
        rig.controls.observe(bus_event())
        rig.model = rig.project.model()
        assert rig.snapshot()['value'] is None

    def test_reset_forgets_the_state_and_reads_the_project_again(self, rig):
        rig.controls.observe(bus_event())
        rig.controls.reset()
        assert rig.snapshot()['value'] is None


class TestStateAge:
    def test_a_state_is_valid_for_300_seconds(self, rig):
        rig.controls.observe(bus_event(value=1))
        rig.clock.now = 1000.0 + STATE_MAX_AGE
        assert rig.snapshot()['value'] is True

    def test_an_older_state_is_unknown_and_has_no_update_time(self, rig):
        rig.controls.observe(bus_event(value=1))
        rig.clock.now = 1000.0 + STATE_MAX_AGE + 0.001
        shot = rig.snapshot()
        assert shot['value'] is None and shot['updated_at'] is None

    def test_the_state_is_unknown_without_a_connection(self, rig):
        rig.controls.observe(bus_event(value=1))
        rig.bus.connected = False
        assert rig.snapshot()['value'] is None

    def test_the_constants_are_three_seconds_and_five_minutes(self):
        assert (FEEDBACK_TIMEOUT, STATE_MAX_AGE) == (3.0, 300.0)


class TestLanguage:
    def test_the_reasons_follow_the_language(self, monkeypatch):
        project, _ = channel_project(switch_links=())
        rig = make_rig(monkeypatch, project)
        english = str(rig.snapshot()['reason'])
        with using_language('de'):
            german = str(rig.snapshot()['reason'])
        assert german != english and str(rig.snapshot()['reason']) == english
        assert language() != 'de'


class TestSwitch:
    def test_a_command_is_written_to_the_command_address_and_reported_as_sent(self, rig):
        shot = rig.run(rig.controls.switch(rig.key, True))
        assert rig.bus.writes == [('1/1/1', True)]
        command = shot['last_command']
        assert (command['value'], command['state'], command['confirmed_at']) == (True, 'sent', None)

    def test_the_request_time_is_the_current_time_with_a_zone(self, rig):
        shot = rig.run(rig.controls.switch(rig.key, False))
        requested = datetime.fromisoformat(shot['last_command']['requested_at'])
        assert requested.tzinfo is not None and abs(requested - datetime.now().astimezone()) < timedelta(seconds=5)
        assert shot['last_command']['value'] is False

    def test_the_command_is_sending_while_the_write_runs(self, rig):
        states = []
        rig.bus.on_write = lambda: states.append(rig.snapshot()['last_command']['state'])
        rig.run(rig.controls.switch(rig.key, True))
        assert states == ['sending']

    def test_a_command_does_not_change_the_known_state(self, rig):
        rig.controls.observe(bus_event(value=0))
        shot = rig.run(rig.controls.switch(rig.key, True))
        assert shot['value'] is False

    @pytest.mark.parametrize('value', [1, 0, 'on', None, 1.0], ids=safe_id)
    def test_a_value_that_is_not_a_boolean_is_refused_and_nothing_is_written(self, rig, value):
        with refused(ControlUnavailable):
            rig.run(rig.controls.switch(rig.key, value))
        assert rig.bus.writes == []

    def test_an_unknown_control_is_refused(self, rig):
        with refused(ControlNotFound):
            rig.run(rig.controls.switch('switch-nothing', True))
        assert rig.bus.writes == []

    def test_a_control_with_a_reason_is_refused_with_that_reason(self, monkeypatch):
        project, _ = channel_project(switch_links=())
        rig = make_rig(monkeypatch, project)
        with refused(ControlUnavailable) as caught:
            rig.run(rig.controls.switch(rig.key, True))
        assert caught.value.args[0].source == NO_ADDRESS and rig.bus.writes == []

    def test_without_a_connection_nothing_is_written(self, monkeypatch):
        rig = make_rig(monkeypatch, connected=False)
        with refused(ControlUnavailable) as caught:
            rig.run(rig.controls.switch(rig.key, True))
        assert caught.value.args[0].source == bus_not_connected().source and rig.bus.writes == []

    def test_a_failed_write_marks_the_command_as_an_error_and_raises_again(self, rig):
        rig.bus.error = OSError('write failed')
        with pytest.raises(OSError):
            rig.run(rig.controls.switch(rig.key, True))
        assert rig.snapshot()['last_command']['state'] == 'error'

    def test_a_telegram_from_a_failed_command_never_confirms_it(self, rig, fixed_now):
        rig.bus.error = OSError('write failed')
        with pytest.raises(OSError):
            rig.run(rig.controls.switch(rig.key, True))
        rig.controls.observe(bus_event(value=1))
        command = rig.snapshot()['last_command']
        assert command['state'] == 'error' and command['confirmed_at'] is None

    def test_a_second_command_replaces_the_first(self, rig):
        rig.run(rig.controls.switch(rig.key, True))
        shot = rig.run(rig.controls.switch(rig.key, False))
        assert shot['last_command']['value'] is False and len(rig.bus.writes) == 2


class TestConfirmation:
    def test_the_matching_feedback_after_the_request_confirms_the_command(self, rig, fixed_now):
        rig.bus.on_write = lambda: rig.controls.observe(bus_event(value=1))
        shot = rig.run(rig.controls.switch(rig.key, True))
        assert shot['last_command']['state'] == 'confirmed'
        assert shot['last_command']['confirmed_at'] == bus_event().timestamp.isoformat()
        assert shot['value'] is True

    def test_feedback_of_the_other_value_does_not_confirm(self, rig, fixed_now):
        rig.bus.on_write = lambda: rig.controls.observe(bus_event(value=0))
        shot = rig.run(rig.controls.switch(rig.key, True))
        assert shot['last_command']['state'] == 'sent' and shot['last_command']['confirmed_at'] is None

    def test_older_feedback_does_not_confirm_a_new_command(self, rig, fixed_now):
        fixed_now.moment = EPOCH + timedelta(seconds=30)
        rig.run(rig.controls.switch(rig.key, True))
        rig.controls.observe(bus_event(value=1, timestamp=EPOCH + timedelta(seconds=29)))
        assert rig.snapshot()['last_command']['state'] == 'sent'

    def test_feedback_at_the_moment_of_the_request_confirms(self, rig, fixed_now):
        fixed_now.moment = EPOCH + timedelta(seconds=30)
        rig.run(rig.controls.switch(rig.key, True))
        rig.controls.observe(bus_event(value=1, timestamp=EPOCH + timedelta(seconds=30)))
        assert rig.snapshot()['last_command']['state'] == 'confirmed'

    def test_feedback_without_a_command_only_sets_the_state(self, rig):
        rig.controls.observe(bus_event(value=1))
        assert rig.snapshot()['last_command'] is None

    def test_a_confirmed_command_stays_confirmed_when_time_passes(self, rig, fixed_now):
        rig.bus.on_write = lambda: rig.controls.observe(bus_event(value=1))
        rig.run(rig.controls.switch(rig.key, True))
        rig.clock.now += 100
        assert rig.snapshot()['last_command']['state'] == 'confirmed'


class TestCommandState:
    def test_without_a_status_address_the_command_is_sent_without_feedback(self, monkeypatch):
        project, _ = channel_project(status_links=())
        rig = make_rig(monkeypatch, project)
        shot = rig.run(rig.controls.switch(rig.key, True))
        assert shot['last_command']['state'] == 'sent_no_feedback'

    def test_a_command_waits_three_seconds_for_feedback(self, rig):
        rig.run(rig.controls.switch(rig.key, True))
        rig.clock.now += FEEDBACK_TIMEOUT - 0.001
        assert rig.snapshot()['last_command']['state'] == 'sent'

    def test_after_three_seconds_without_feedback_the_command_is_unconfirmed(self, rig):
        rig.run(rig.controls.switch(rig.key, True))
        rig.clock.now += FEEDBACK_TIMEOUT
        assert rig.snapshot()['last_command']['state'] == 'unconfirmed'

    def test_the_state_of_a_command_is_computed_for_each_snapshot_not_stored(self, rig):
        rig.run(rig.controls.switch(rig.key, True))
        rig.clock.now += 10
        assert rig.snapshot()['last_command']['state'] == 'unconfirmed'
        rig.clock.now -= 10
        assert rig.snapshot()['last_command']['state'] == 'sent'

    def test_the_snapshot_holds_a_copy_of_the_command(self, rig):
        rig.run(rig.controls.switch(rig.key, True))
        rig.snapshot()['last_command']['state'] = 'changed'
        assert rig.snapshot()['last_command']['state'] == 'sent'

    def test_a_failed_command_stays_an_error(self, rig):
        rig.bus.error = OSError('failed')
        with pytest.raises(OSError):
            rig.run(rig.controls.switch(rig.key, True))
        rig.clock.now += 100
        assert rig.snapshot()['last_command']['state'] == 'error'

    def test_the_epoch_of_a_new_connection_forgets_the_command(self, rig):
        rig.run(rig.controls.switch(rig.key, True))
        rig.bus.connection_epoch = EPOCH + timedelta(seconds=20)
        assert rig.snapshot()['last_command'] is None


class TestRead:
    def test_a_read_asks_the_status_address_and_returns_the_snapshot(self, rig):
        shot = rig.run(rig.controls.read(rig.key))
        assert rig.bus.reads == ['1/5/1'] and shot['id'] == rig.key

    def test_the_answer_that_arrives_while_reading_is_part_of_the_snapshot(self, rig):
        rig.bus.on_read = lambda: rig.controls.observe(bus_event(value=1, service='GroupValueResponse'))
        assert rig.run(rig.controls.read(rig.key))['value'] is True

    def test_a_control_without_a_status_address_cannot_be_read(self, monkeypatch):
        project, _ = channel_project(status_links=())
        rig = make_rig(monkeypatch, project)
        with refused(ControlUnavailable) as caught:
            rig.run(rig.controls.read(rig.key))
        assert caught.value.args[0].source == NO_ADDRESS and rig.bus.reads == []

    def test_the_missing_feedback_is_reported_before_the_missing_connection(self, monkeypatch):
        project, _ = channel_project(status_links=())
        rig = make_rig(monkeypatch, project, connected=False)
        with refused(ControlUnavailable) as caught:
            rig.run(rig.controls.read(rig.key))
        assert caught.value.args[0].source == NO_ADDRESS

    def test_without_a_connection_nothing_is_read(self, monkeypatch):
        rig = make_rig(monkeypatch, connected=False)
        with refused(ControlUnavailable) as caught:
            rig.run(rig.controls.read(rig.key))
        assert caught.value.args[0].source == bus_not_connected().source and rig.bus.reads == []

    def test_an_unknown_control_is_refused(self, rig):
        with refused(ControlNotFound):
            rig.run(rig.controls.read('switch-nothing'))
        assert rig.bus.reads == []

    def test_a_read_does_not_change_the_project_data(self, rig):
        before = copy.deepcopy(rig.model.project_data())
        rig.run(rig.controls.read(rig.key))
        assert rig.model.project_data() == before
