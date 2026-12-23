"""The local rehearsal of a coupler job: the filter table of the reading, the image and the mask Load procedure."""
import asyncio
import copy

import pytest

from configuration.conftest import APP, make_app, refused, translated
from knxplain.configuration.image import coupler_snapshot
from knxplain.configuration.table_formats.router import format_filter
from knxplain.devices.tables import format_group_address
from knxplain.downloads.resources import filter_resource
from knxplain.programming.offline import OfflineCouplerExecution, OfflineProgrammingBackend
from knxplain.simulation import coupler

PRODUCT = 'ab' * 32
ADDRESS = '1.1.0'


def record(app, *addresses):
    _, _, length = filter_resource(app)
    return {'raw': format_filter(frozenset(addresses), length).hex(), 'size': length, 'use': None,
            'group_addresses': [format_group_address(a) for a in sorted(addresses)]}


@pytest.fixture
def archived(monkeypatch):
    """The content of the archive of one line coupler; the archive bytes themselves are only a token."""
    app = make_app('MV-091A')
    snapshot = coupler_snapshot(app, record(app, 1, 10), address=ADDRESS, product_sha256=PRODUCT)
    original = {'source_snapshot': snapshot, 'address': ADDRESS, 'product_sha256': PRODUCT,
                'table_configuration': {'filter': ['0/0/9']}}
    seen = []

    def load(raw):
        seen.append(raw)
        return app, original, PRODUCT
    monkeypatch.setattr(coupler, 'archive_application', load)
    return app, original, seen


def execution(**changes):
    return coupler.CouplerExecution(b'archive', **changes)


def reading_of(image, *, desired):
    source = image['source_snapshot']
    reading = copy.deepcopy(source)
    reading.update(address=image['address'], application=image['application'])
    reading['filter_table']['raw'] = (image['segments'][0]['data_hex'] if desired
                                      else source['filter_table']['raw'])
    return reading


class TestExecution:
    def test_the_source_comes_from_the_archive(self, archived):
        app, original, seen = archived
        assert execution().source() == (app, original) and seen == [b'archive']
        assert execution().native_profile_kind == 'router_filter' and execution().parameters == ()

    def test_only_couplers_have_this_execution(self, archived, monkeypatch):
        monkeypatch.setattr(coupler, 'archive_application', lambda raw: (make_app('MV-07B0'), {}, PRODUCT))
        with pytest.raises(ValueError) as caught:
            execution().source()
        assert translated(caught.value.args[0]) and 'CouplerExecution' in caught.value.args[0]

    def test_the_candidate_is_built_from_reading_and_configuration(self, archived):
        image = execution().candidate()
        assert image['address'] == ADDRESS and image['application'] == APP
        assert image['product_sha256'] == PRODUCT and image['table_configuration'] == {'filter': ['0/0/9']}
        assert image['segments'][0]['data_hex'] != archived[1]['source_snapshot']['filter_table']['raw']

    def test_a_coupler_job_changes_no_parameters(self, archived):
        with pytest.raises(ValueError) as caught:
            execution(parameters=(('a', '1'),)).candidate()
        assert translated(caught.value.args[0])

    def test_a_blocked_load_procedure_is_refused(self, archived, monkeypatch):
        monkeypatch.setattr(coupler, 'build_image',
                            lambda *a, **k: {'bound_load_plan': {'blockers': ['no-mcb']}})
        with pytest.raises(ValueError) as caught:
            execution().candidate()
        assert translated(caught.value.args[0]) and 'no-mcb' in caught.value.args[0]

    @pytest.mark.parametrize('desired', [True, False])
    def test_a_matching_fresh_reading(self, archived, desired):
        image = execution().candidate()
        assert execution().check_reading(reading_of(image, desired=desired), desired=desired) == {'values': {}}

    @pytest.mark.parametrize('desired', [True, False])
    def test_the_other_filter_state_is_refused(self, archived, desired):
        image = execution().candidate()
        with refused():
            execution().check_reading(reading_of(image, desired=not desired), desired=desired)

    @pytest.mark.parametrize('change', [
        {'complete': 1}, {'mask': '0x0900'}, {'filter_table': None}, {'filter_table': []}, {'address': '1.2.0'},
        {'application': 'x'}, {'filter_table': {}},
    ], ids=['incomplete', 'mask', 'no-table', 'table-list', 'address', 'application', 'no-raw'])
    def test_a_foreign_reading_is_refused(self, archived, change):
        image = execution().candidate()
        with refused():
            execution().check_reading({**reading_of(image, desired=True), **change}, desired=True)

    def test_there_is_no_difference_download(self):
        assert execution().difference_baseline({}, device_id='x') is None


@pytest.fixture
def device(archived):
    return coupler.CouplerDevice(execution())


def plan(*names, bindings=()):
    operations = []
    for index, name in enumerate(names):
        op = {'index': index, 'operation': name}
        if name == 'LdCtrlWriteMem':
            op.update(target={'address_space': 'LcFilter'}, image_bindings=list(bindings))
        operations.append(op)
    return {'operations': operations}


def run(device, value):
    journal = []
    return device.run(value, journal.append), journal


class TestDevice:
    def test_starts_with_the_filter_of_the_reading(self, archived, device):
        app, original, _ = archived
        _, start, length = filter_resource(app)
        assert (device.start, len(device.filter)) == (start, length)
        assert device.filter.hex() == original['source_snapshot']['filter_table']['raw']
        assert device.states == {} and device.connected is False

    def test_a_reading_of_another_size_is_refused(self, archived):
        archived[1]['source_snapshot']['filter_table']['raw'] = '00'
        with pytest.raises(ValueError) as caught:
            coupler.CouplerDevice(execution())
        assert translated(caught.value.args[0])

    def test_memory_reads_stay_inside_the_table(self, device):
        end = device.start + len(device.filter)
        device.filter[-1] = 9
        assert asyncio.run(device.router_memory(end - 1, 1)) == b'\x09'
        assert asyncio.run(device.router_memory(device.start, 2)) == bytes(device.filter[:2])
        for address, count in ((device.start - 1, 1), (end - 1, 2), (end, 1)):
            with pytest.raises(ValueError) as caught:
                asyncio.run(device.router_memory(address, count))
            assert translated(caught.value.args[0])

    def test_a_fresh_reading_holds_the_model_bytes(self, device):
        device.filter[0] |= 0x04
        snapshot = asyncio.run(device.reading())
        assert snapshot['filter_table']['raw'] == bytes(device.filter).hex()
        assert snapshot['filter_table']['group_addresses'] == ['0/0/1', '0/0/2', '0/0/10']
        assert snapshot['address'] == ADDRESS and snapshot['source_sha256'] == PRODUCT
        assert snapshot['application'] == APP


class TestProperties:
    """The model knows two properties: the object list and the load state of the router object."""

    @pytest.mark.parametrize(('request_', 'answer'), [
        ((0, 71, 1, 0), b'\0\2'), ((0, 71, 2, 1), b'\0\0\0\6'), ((1, 5), b'\1'),
    ], ids=['object-count', 'object-list', 'load-state'])
    def test_known_reads(self, device, request_, answer):
        assert asyncio.run(device.property(*request_)) == answer

    @pytest.mark.parametrize('request_', [
        (0, 71), (0, 71, 2, 2), (0, 71, 3, 1), (0, 5), (1, 71, 1, 0), (1, 71, 2, 1), (1, 7), (2, 5), (1, 5, 2),
        (1, 5, 1, 0), (1, 5, 1, 2),
    ], ids=lambda value: '-'.join(map(str, value)))
    def test_every_other_read_is_refused(self, device, request_):
        with pytest.raises(ValueError) as caught:
            asyncio.run(device.property(*request_))
        assert translated(caught.value.args[0])


class TestOfflineBackendReading:
    def test_a_coupler_with_a_load_status_resource_can_be_read(self, archived):
        backend = OfflineProgrammingBackend(OfflineCouplerExecution(b'archive'))
        snapshot = asyncio.run(backend.acquire(backend.context))
        assert snapshot['filter_table']['raw'] == archived[1]['source_snapshot']['filter_table']['raw']


@pytest.fixture
def refusals(monkeypatch):
    """The texts of the refused steps, before the report turns them into plain text."""
    messages = []
    original = coupler.require

    def spy(condition, message):
        if not condition:
            messages.append(message)
        original(condition, message)
    monkeypatch.setattr(coupler, 'require', spy)
    return messages


def assert_translated_refusal(report, refusals):
    [message] = refusals
    assert translated(message) and report['error'] == str(message) and '{' not in message
    assert all(translated(v) for k, v in message.values.items() if k == 'problem')


class TestProcedure:
    def binding(self, device, offset, data, mask=None):
        value = {'offset': device.start + offset, 'data_hex': data}
        if mask is not None:
            value['write_mask_hex'] = mask
        return value

    def test_clear_and_write_the_filter(self, device):
        size = len(device.filter)
        bindings = [self.binding(device, 0, '0102'), self.binding(device, size - 2, '00ff', '00ff')]
        value = plan('LdCtrlConnect', 'LdCtrlClearLCFilterTable', 'LdCtrlWriteMem', 'LdCtrlDisconnect',
                     'LdCtrlDelay', bindings=bindings)
        report, journal = run(device, value)
        assert journal == [{'mutations': [1, 2], 'restart_attempted': False}]
        assert bytes(device.filter) == b'\x01\x02' + bytes(size - 3) + b'\xff'
        assert report == {
            'success': True, 'simulation_only': True, 'hardware_verified': False, 'written': False,
            'channel_closed': True, 'bytes_verified': 3,
            'trace': [{'operation': op['operation'], 'index': op['index']} for op in value['operations']],
            'native_profile_kind': 'router_filter', 'model_assumptions': coupler.ASSUMPTIONS}

    def test_verified_bytes_add_up_over_several_writes(self, device):
        value = plan('LdCtrlConnect', 'LdCtrlWriteMem', 'LdCtrlWriteMem', 'LdCtrlDisconnect',
                     bindings=[self.binding(device, 0, '01')])
        assert run(device, value)[0]['bytes_verified'] == 2

    def test_an_open_connection_fails_the_run(self, device):
        report, _ = run(device, plan('LdCtrlConnect'))
        assert report['success'] is False and report['channel_closed'] is False
        assert report['error']

    @pytest.mark.parametrize('names', [
        ('LdCtrlUnload',), ('LdCtrlClearLCFilterTable',), ('LdCtrlDisconnect',),
    ], ids=['unknown', 'clear-unconnected', 'disconnect-unconnected'])
    def test_a_refused_step_stops_the_run(self, device, names):
        before = bytes(device.filter)
        report, _ = run(device, plan(*names, 'LdCtrlConnect'))
        assert report['success'] is False and report['trace'] == [] and report['error']
        assert report['channel_closed'] is True and bytes(device.filter) == before

    @pytest.mark.parametrize('offset,data,mask,space', [
        (0, '01', None, 'Memory'), (-1, '01', None, 'LcFilter'), ('end', '0102', None, 'LcFilter'),
        (0, '01', '0f', 'LcFilter'), (0, '01', '00', 'LcFilter'),
    ], ids=['space', 'before', 'beyond', 'partial-mask', 'read-back'])
    def test_a_write_that_does_not_fit_is_refused(self, device, refusals, offset, data, mask, space):
        offset = len(device.filter) - 1 if offset == 'end' else offset
        before = bytes(device.filter)
        value = plan('LdCtrlConnect', 'LdCtrlWriteMem', 'LdCtrlDisconnect',
                     bindings=[self.binding(device, offset, data, mask)])
        value['operations'][1]['target'] = {'address_space': space}
        report, _ = run(device, value)
        assert report['success'] is False and report['bytes_verified'] == 0 and bytes(device.filter) == before
        assert [t['operation'] for t in report['trace']] == ['LdCtrlConnect']
        assert_translated_refusal(report, refusals)

    def test_a_write_without_a_target_is_refused(self, device):
        value = plan('LdCtrlConnect', 'LdCtrlWriteMem', bindings=[])
        del value['operations'][1]['target']
        assert run(device, value)[0]['success'] is False

    def test_clearing_zeroes_the_whole_table(self, device):
        report, _ = run(device, plan('LdCtrlConnect', 'LdCtrlClearLCFilterTable', 'LdCtrlDisconnect'))
        assert report['success'] is True and bytes(device.filter) == bytes(len(device.filter))
        assert report['bytes_verified'] == 0

    @pytest.mark.parametrize('names,step', [
        (('LdCtrlUnload',), 'LdCtrlUnload'), (('LdCtrlDisconnect',), 'LdCtrlDisconnect'),
        (('LdCtrlConnect',), None),
    ], ids=['unknown', 'unconnected', 'left-open'])
    def test_the_report_names_the_refused_step_in_a_translated_text(self, device, refusals, names, step):
        report, _ = run(device, plan(*names))
        assert_translated_refusal(report, refusals)
        assert step is None or step in report['error']

    def test_the_refusal_of_a_foreign_step_is_a_translated_text(self):
        assert translated(coupler.outside())
