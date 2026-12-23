"""The read-only bridge that answers the capture reader from an in-memory System B device."""
import pytest
from xknx.exceptions import ManagementConnectionError, ManagementConnectionTimeout
from xknx.telegram import apci

from configuration.conftest import refused
from downloads.ids import safe_id
from knxplain.simulation import system_b_reading
from knxplain.simulation.download import SimulatedSystemBDevice
from knxplain.simulation.system_b import SystemBDevice
from knxplain.simulation.system_b_reading import SystemBReading
from simulation.systemb_data import Context, run

IO_LIST = [0, 1, 2, 9, 3, 4]


def record(obj, pid, raw, data_type=2, **extra):
    """A captured property; PDT 2 has one byte, 4 has two."""
    width = {2: 1, 4: 2, 51: 1}[data_type]
    return {'object_index': obj, 'property_id': pid, 'count': len(raw) // width, 'data_hex': raw.hex(),
            'data_type': data_type, **extra}


def stable(entry):
    return {'before': entry, 'after': dict(entry)}


def reference(obj, base, pid=7):
    return stable(record(obj, pid, base.to_bytes(4, 'big'), 2) | {'count': 4})


class Product:
    """A reading of the model device and the resources that `build_resources` would derive from it."""

    def __init__(self, monkeypatch, *, device=None, segments=(), resources=(), layout='absolute', address='1.1.7',
                 tables=None, **captured):
        self.device = device or SimulatedSystemBDevice()
        self.seen = []
        self.resources = {'relative_segments': list(resources)}
        monkeypatch.setattr(system_b_reading, 'build_resources',
                            lambda app, baseline: self.seen.append((app, baseline)) or self.resources)
        snapshot = {'tables': {'layout': layout, **(tables or {})}, 'segments': list(segments), **captured}
        self.original = {'address': address, 'source_snapshot': snapshot}

    def reading(self, app='app'):
        return SystemBReading(self.device, app, self.original)


def resource(identifier, obj, raw, **extra):
    return {'id': identifier, 'object_index': obj, 'data_hex': raw.hex(), **extra}


class TestConstruction:
    def test_only_local_devices_are_accepted(self, monkeypatch):
        other = type('Other', (SimulatedSystemBDevice,), {})()

        with refused():
            Product(monkeypatch, device=other).reading()

    def test_the_native_device_is_accepted(self, monkeypatch):
        native = SystemBDevice(Context())

        assert Product(monkeypatch, device=native).reading().device is native

    def test_address_and_layout_come_from_the_reading(self, monkeypatch):
        bridge = Product(monkeypatch, address='2.3.4', layout='property_compact').reading()

        assert bridge.address == '2.3.4' and bridge.layout == 'property_compact'

    @pytest.mark.parametrize('layout, entries', [('property_compact', (18, 2)), ('absolute', (20, 4))])
    def test_the_table_types_follow_the_layout_and_the_runtime_objects(self, monkeypatch, layout, entries):
        device = SimulatedSystemBDevice(object_indices={1: 3, 2: 4, 3: 1, 4: 2, 5: 5})

        bridge = Product(monkeypatch, device=device, layout=layout).reading()

        assert bridge.table_types == {3: (4, 2), 4: entries, 1: (18, 2)}

    def test_the_captured_object_list_must_be_the_one_of_the_model(self, monkeypatch):
        with refused():
            Product(monkeypatch, io_list=IO_LIST + [7]).reading()

    def test_the_same_object_list_is_accepted(self, monkeypatch):
        assert Product(monkeypatch, io_list=IO_LIST).reading()

    def test_the_resources_are_built_from_the_captured_parts(self, monkeypatch):
        product = Product(monkeypatch, segments=[{'id': 's'}], properties=[record(0, 80, b'\x01')],
                          group_object_table={'g': 1})
        product.original['table_resource_segments'] = ['stale']

        product.reading('the app')

        app, baseline = product.seen[0]
        assert app == 'the app' and baseline['segments'] == [{'id': 's'}]
        assert baseline['properties'] == [record(0, 80, b'\x01')] and baseline['group_object_table'] == {'g': 1}
        assert baseline['tables'] == {'layout': 'absolute'} and baseline['address'] == '1.1.7'
        assert 'table_resource_segments' not in baseline

    def test_missing_captured_parts_are_empty(self, monkeypatch):
        product = Product(monkeypatch)
        product.reading()

        baseline = product.seen[0][1]
        assert (baseline['properties'], baseline['group_object_table']) == ([], None)


class TestSegments:
    def test_a_captured_segment_becomes_the_allocation_of_its_object(self, monkeypatch):
        product = Product(monkeypatch, segments=[{'id': 's', 'base_address': 0x300}],
                          resources=[resource('s', 4, b'\x01\x02')])

        product.reading()

        base, raw = product.device.allocations[4]
        assert (base, bytes(raw), product.device.bases[4]) == (0x300, b'\x01\x02', 0x300)
        assert product.device.memory == {0x300: 1, 0x301: 2}

    @pytest.mark.parametrize('segments', [[{'id': 's'}], [{'id': 'other', 'base_address': 5}]], ids=safe_id)
    def test_a_segment_without_base_address_lies_at_its_object_address(self, monkeypatch, segments):
        product = Product(monkeypatch, segments=segments, resources=[resource('s', 3, b'\x01')])

        product.reading()

        assert product.device.allocations[3][0] == 0x30000

    def test_the_following_segments_are_stored_too(self, monkeypatch):
        product = Product(monkeypatch, resources=[resource('a', 1, b'\x01', offset=0), resource('b', 2, b'\x02')])

        product.reading()

        assert set(product.device.allocations) == {1, 2}

    def test_a_segment_at_another_offset_is_refused(self, monkeypatch):
        with refused():
            Product(monkeypatch, resources=[resource('a', 1, b'\x01', offset=2)]).reading()

    def test_two_segments_of_one_object_are_refused(self, monkeypatch):
        with refused():
            Product(monkeypatch, resources=[resource('a', 1, b'\x01'), resource('b', 1, b'\x02')]).reading()


class TestCapturedProperties:
    @pytest.mark.parametrize('section', ['load_properties', 'resource_properties', 'reference_properties',
                                         'write_properties'])
    def test_the_captured_metadata_of_every_section_is_seeded(self, monkeypatch, section):
        entry = reference(1, 0x500) if section == 'reference_properties' else stable(record(0, 80, b'\x05'))
        product = Product(monkeypatch, **{section: [entry]})

        product.reading()

        assert (product.device.properties[entry['before']['object_index'], entry['before']['property_id'], 1]
                == bytes.fromhex(entry['before']['data_hex'])[:1])

    def test_unstable_metadata_is_refused(self, monkeypatch):
        entry = {'before': record(0, 80, b'\x05'), 'after': record(0, 80, b'\x06')}

        with refused():
            Product(monkeypatch, load_properties=[entry]).reading()

    def test_single_properties_are_seeded_without_a_second_reading(self, monkeypatch):
        product = Product(monkeypatch, properties=[record(0, 80, b'\x00\x01\x00\x02', 4)])

        product.reading()

        assert product.device.properties[0, 80, 1] == b'\x00\x01'
        assert product.device.properties[0, 80, 2] == b'\x00\x02'
        assert product.device.descriptions[0, 80] == (4, False, 2, 255)

    def test_an_empty_property_keeps_a_capacity_of_one(self, monkeypatch):
        product = Product(monkeypatch, properties=[record(0, 80, b'')])

        product.reading()

        assert product.device.descriptions[0, 80] == (2, False, 1, 255)
        assert (0, 80, 1) not in product.device.properties

    @pytest.mark.parametrize('pid, writable', [(13, True), (27, True), (14, True), (56, False), (80, False)])
    def test_the_write_access_comes_from_the_model(self, monkeypatch, pid, writable):
        product = Product(monkeypatch, properties=[record(0, pid, b'\x01')])

        product.reading()

        assert product.device.descriptions[0, pid][1] is writable

    @pytest.mark.parametrize('entry', [
        record(0, 80, b'\x01') | {'count': 2}, record(0, 80, b'\x01') | {'data_type': 0x35, 'count': 2},
        record(0, 80, b'\x01') | {'data_type': 62}], ids=safe_id)
    def test_an_inconsistent_property_is_refused(self, monkeypatch, entry):
        # An unknown datatype is refused by xknx itself; the other two by the bridge with a translated text.
        context = pytest.raises(ValueError) if entry['data_type'] == 62 else refused()

        with context:
            Product(monkeypatch, properties=[entry]).reading()

    def test_a_reference_gives_the_object_an_empty_allocation(self, monkeypatch):
        product = Product(monkeypatch, reference_properties=[reference(2, 0x7000)])

        product.reading()

        assert product.device.bases[2] == 0x7000 and product.device.allocations[2] == (0x7000, bytearray())

    def test_a_reference_of_another_property_is_refused(self, monkeypatch):
        with refused():
            Product(monkeypatch, reference_properties=[reference(2, 0x7000, pid=8)]).reading()

    def test_a_reference_of_an_allocated_object_is_refused(self, monkeypatch):
        with refused():
            Product(monkeypatch, resources=[resource('a', 2, b'\x01')],
                    reference_properties=[reference(2, 0x7000)]).reading()


class TestAcknowledgeTable:
    @pytest.fixture
    def mask(self, monkeypatch):
        seen = []
        monkeypatch.setattr('knxplain.devices.masks.catalog.profile_for_application', lambda app: ('profile', app))
        monkeypatch.setattr('knxplain.devices.masks.system_b.configuration.acknowledge_property',
                            lambda profile: seen.append(profile) or (1, 53))
        return seen

    def test_the_captured_bitfield_is_a_writable_element_array(self, monkeypatch, mask):
        product = Product(monkeypatch, tables={'acknowledge_hex': '0a0b'})

        product.reading('the app')

        assert mask == [('profile', 'the app')]
        assert product.device.properties[1, 53, 1] == b'\x0a' and product.device.properties[1, 53, 2] == b'\x0b'
        assert product.device.descriptions[1, 53] == (51, True, 32, 255)
        assert product.device.element_arrays == frozenset({(1, 53)})

    def test_the_other_element_arrays_stay(self, monkeypatch, mask):
        product = Product(monkeypatch, tables={'acknowledge_hex': '00'})
        product.device.element_arrays = frozenset({(2, 9)})

        product.reading()

        assert product.device.element_arrays == frozenset({(2, 9), (1, 53)})

    def test_without_a_captured_bitfield_the_mask_is_not_asked(self, monkeypatch, mask):
        product = Product(monkeypatch)

        product.reading()

        assert mask == [] and product.device.element_arrays == frozenset()


def bridge(monkeypatch, **options):
    product = Product(monkeypatch, **options)
    return product.reading(), product.device


def ask(reading, payload):
    async def talk():
        async with reading.connection('1.1.7') as session:
            return await session.request(payload)

    return run(talk()).payload


class TestConnection:
    def test_the_connection_is_opened_and_closed(self, monkeypatch):
        reading, device = bridge(monkeypatch)

        async def talk():
            async with reading.connection('1.1.7') as session:
                assert session is reading and device.connected

        run(talk())

        assert not device.connected
        assert [c['service'] for c in device.calls] == ['Connect', 'Disconnect']

    def test_the_connection_is_closed_after_an_error(self, monkeypatch):
        reading, device = bridge(monkeypatch)

        async def talk():
            async with reading.connection('1.1.7'):
                raise KeyError('x')

        with pytest.raises(KeyError):
            run(talk())
        assert not device.connected

    def test_another_address_is_refused(self, monkeypatch):
        reading, device = bridge(monkeypatch)

        async def talk():
            async with reading.connection('1.1.8'):
                pass

        with refused():
            run(talk())
        assert device.calls == []


class TestRequests:
    def test_the_device_descriptor_is_the_mask(self, monkeypatch):
        reading, _ = bridge(monkeypatch)

        reply = ask(reading, apci.DeviceDescriptorRead(0))

        assert (reply.descriptor, reply.value) == (0, 0x07B0)

    @pytest.mark.parametrize('payload, service', [
        (apci.MemoryRead(address=0x100, count=2), 'MemoryRead'),
        (apci.MemoryExtendedRead(address=0x10000, count=2), 'UserMemoryRead')], ids=['low', 'high'])
    def test_memory_is_read_from_the_model(self, monkeypatch, payload, service):
        base = payload.address
        reading, device = bridge(monkeypatch, segments=[{'id': 's', 'base_address': base}],
                                 resources=[resource('s', 4, b'\x07\x08')])

        reply = ask(reading, payload)

        assert (reply.address, reply.data, reply.return_code) == (base, b'\x07\x08', 0)
        assert device.calls[1] == {'service': service, 'address': base, 'count': 2}

    def test_the_last_address_below_64_kib_is_low_memory(self, monkeypatch):
        reading, device = bridge(monkeypatch, segments=[{'id': 's', 'base_address': 0xFFFF}],
                                 resources=[resource('s', 4, b'\x07')])

        ask(reading, apci.MemoryRead(address=0xFFFF, count=1))

        assert device.calls[1]['service'] == 'MemoryRead'

    def test_a_property_description_is_read_from_the_model(self, monkeypatch):
        reading, _ = bridge(monkeypatch)

        reply = ask(reading, apci.PropertyDescriptionRead(object_index=4, property_id=27))

        assert (reply.object_index, reply.property_id, reply.type_, reply.max_count) == (4, 27, 24 | 128, 8)

    def test_the_count_of_a_description_has_two_bytes(self, monkeypatch):
        device = SimulatedSystemBDevice(device_properties={(0, 80): ((4, False, 0x0102, 255), b'')})
        reading, _ = bridge(monkeypatch, device=device)

        assert ask(reading, apci.PropertyDescriptionRead(object_index=0, property_id=80)).max_count == 0x0102

    @pytest.mark.parametrize('payload', [apci.PropertyDescriptionRead(object_index=0, property_id=99),
                                         apci.PropertyValueRead(object_index=0, property_id=99)],
                             ids=['description', 'value'])
    def test_an_absent_property_is_a_connection_error(self, monkeypatch, payload):
        reading, _ = bridge(monkeypatch)

        with pytest.raises(ManagementConnectionError):
            ask(reading, payload)

    @pytest.mark.parametrize('layout, obj, pdt, count', [
        ('absolute', 1, 4, 3), ('absolute', 2, 20, 1), ('property_compact', 2, 18, 3), ('absolute', 3, 18, 3)])
    def test_the_table_description_is_derived_from_the_memory(self, monkeypatch, layout, obj, pdt, count):
        reading, _ = bridge(monkeypatch, layout=layout, resources=[resource('s', obj, bytes(8))])

        reply = ask(reading, apci.PropertyDescriptionRead(object_index=obj, property_id=23))

        assert (reply.object_index, reply.property_id, reply.type_, reply.max_count) == (obj, 23, pdt, count)

    def test_property_23_of_another_object_is_an_ordinary_property(self, monkeypatch):
        reading, _ = bridge(monkeypatch)

        with pytest.raises(ManagementConnectionError):
            ask(reading, apci.PropertyDescriptionRead(object_index=4, property_id=23))

    def test_another_property_of_a_table_object_is_an_ordinary_property(self, monkeypatch):
        reading, _ = bridge(monkeypatch)

        assert ask(reading, apci.PropertyDescriptionRead(object_index=1, property_id=27)).type_ == 24
        assert ask(reading, apci.PropertyValueRead(object_index=1, property_id=1)).data == b'\x00\x01'

    TABLE = bytes.fromhex('0003' '1111' '2222' '3333')

    def table(self, monkeypatch, start, count):
        reading, _ = bridge(monkeypatch, resources=[resource('s', 1, self.TABLE)])
        return ask(reading, apci.PropertyValueRead(object_index=1, property_id=23, start_index=start, count=count))

    @pytest.mark.parametrize('start, count, raw', [
        (0, 1, '0003'), (1, 1, '1111'), (1, 3, '111122223333'), (2, 2, '22223333'), (3, 1, '3333')])
    def test_the_table_is_read_from_the_memory(self, monkeypatch, start, count, raw):
        reply = self.table(monkeypatch, start, count)

        assert (reply.data, reply.start_index, reply.count, reply.object_index, reply.property_id) == (
            bytes.fromhex(raw), start, count, 1, 23)

    def test_element_zero_of_a_table_with_wide_entries_is_the_count(self, monkeypatch):
        reading, _ = bridge(monkeypatch, resources=[resource('s', 2, bytes.fromhex('000111112222'))])

        reply = ask(reading, apci.PropertyValueRead(object_index=2, property_id=23, start_index=0, count=1))

        assert reply.data == b'\x00\x01'

    @pytest.mark.parametrize('start, count', [(0, 2), (0, 0), (1, 4), (3, 2), (4, 1)])
    def test_a_table_read_outside_the_extent_is_refused(self, monkeypatch, start, count):
        with refused():
            self.table(monkeypatch, start, count)

    def test_a_property_value_is_read_from_the_model(self, monkeypatch):
        reading, device = bridge(monkeypatch)

        reply = ask(reading, apci.PropertyValueRead(object_index=0, property_id=56, start_index=1, count=1))

        assert (reply.data, reply.object_index, reply.property_id, reply.start_index, reply.count) == (
            b'\x00\x0f', 0, 56, 1, 1)
        assert device.calls[1] == {'service': 'ReadProperty', 'object_index': 0, 'property_id': 56,
                                   'start_index': 1, 'count': 1}

    def test_a_write_is_not_accepted(self, monkeypatch):
        reading, _ = bridge(monkeypatch)

        with refused():
            ask(reading, apci.PropertyValueWrite(object_index=0, property_id=14, data=b'\x00'))

    def test_the_access_level_query_is_not_answered(self, monkeypatch):
        reading, _ = bridge(monkeypatch)

        with refused(ManagementConnectionTimeout):
            ask(reading, apci.AuthorizeRequest(0))


class TestSecurityMode:
    @staticmethod
    def query(**changes):
        fields = {'interface_object_type': 17, 'object_instance': 1, 'property_id': 51, 'data': bytes(2), **changes}
        return apci.FunctionPropertyExtStateRead(**fields)

    @pytest.mark.parametrize('mode, data', [('off', b'\x00\x00'), ('on', b'\x00\x01')], ids=['off', 'on'])
    def test_the_model_answers_the_security_mode(self, monkeypatch, mode, data):
        reading, device = bridge(monkeypatch)
        device.security_mode = mode

        reply = ask(reading, self.query())

        assert (reply.interface_object_type, reply.object_instance, reply.property_id) == (17, 1, 51)
        assert reply.return_code == apci.ReturnCode.E_SUCCESS and reply.data == data

    def test_a_model_without_the_service_times_out(self, monkeypatch):
        reading, device = bridge(monkeypatch)
        device.security_mode = 'unsupported'

        with pytest.raises(ManagementConnectionTimeout):
            ask(reading, self.query())

    @pytest.mark.parametrize('changes', [{'interface_object_type': 18}, {'object_instance': 2}, {'property_id': 52},
                                         {'data': b'\x00\x01'}], ids=safe_id)
    def test_another_function_property_is_refused(self, monkeypatch, changes):
        reading, _ = bridge(monkeypatch)

        with refused():
            ask(reading, self.query(**changes))
