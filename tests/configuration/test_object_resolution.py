"""Runtime object index of profile references: the procedure of the mask family, its evidence and its recheck."""
import asyncio

import pytest
from xknx.exceptions import ManagementConnectionError

from configuration.conftest import make_app, refused
from knxplain.configuration.errors import ConfigurationReadError
from knxplain.configuration.object_resolution import (CachedIoListAccess, ObjectResolver, ObjectTarget, io_list_index,
                                                      procedure)
from knxplain.downloads.targets import profile_objects
from knxplain.transport.answers import NEGATIVE_VALUE_ANSWER
from knxplain.transport.apdu import APDUError

PROFILE = {0: 0, 1: 1, 2: 2, 3: 9, 4: 3, 5: 4}
SYSTEM_B_LIST = (0, 1, 2, 3, 9, 4)
PROFILE_TARGET = ObjectTarget(3, 'profile')


def negative():
    return ManagementConnectionError(f'Property read for 0/71 {NEGATIVE_VALUE_ANSWER}')


class Device:
    """The property reads of a device: the IO list (PID 71) and the object type (PID 1) of every object index.
    `io_list=None` refuses PID_IO_LIST like a device without one; the object types then give the list."""

    def __init__(self, io_list=SYSTEM_B_LIST, types=None):
        self.io_list = None if io_list is None else list(io_list)
        self.types = list(types if types is not None else io_list)
        self.calls = []

    async def property(self, index, pid, count=1, start=1, max_apdu=15):
        self.calls.append((index, pid, count, start))
        if (index, pid) == (0, 71):
            if self.io_list is None:
                raise negative()
            if start == 0:
                return len(self.io_list).to_bytes(2, 'big')
            return b''.join(kind.to_bytes(2, 'big') for kind in self.io_list[start - 1:start - 1 + count])
        assert pid == 1, f'unexpected property {pid}'
        if index >= len(self.types):
            raise negative()
        return self.types[index].to_bytes(2, 'big')

    async def memory(self, address, size):
        return bytes(size)

    def io_list_reads(self):
        return [call for call in self.calls if call[:2] == (0, 71)]


def resolve(resolver, *targets):
    async def run():
        return [await resolver.runtime_index(target) for target in targets]
    return asyncio.run(run())


def index_of(resolver, reference=3):
    return resolve(resolver, ObjectTarget(reference, 'profile'))[0]


def system_b(device=None, objects=None):
    return ObjectResolver(device or Device(), dict(PROFILE if objects is None else objects), 'io_list')


class TestCachedIoListAccess:
    def test_reads_reach_the_device_until_the_list_is_primed(self):
        device = Device()
        access = CachedIoListAccess(device)

        count = asyncio.run(access.property(0, 71, start=0))

        assert count == b'\0\x06'
        assert device.io_list_reads() == [(0, 71, 1, 0)]

    def test_primed_list_answers_count_and_content_without_the_device(self):
        device = Device()
        access = CachedIoListAccess(device)
        access.prime([0, 1, 9])

        count = asyncio.run(access.property(0, 71, start=0))
        content = asyncio.run(access.property(0, 71, 3))

        assert count == b'\0\x03'
        assert content == b'\0\0\0\x01\0\x09'
        assert device.calls == []

    def test_primed_list_of_one_object_keeps_count_and_content_apart(self):
        access = CachedIoListAccess(Device())
        access.prime([7])

        count = asyncio.run(access.property(0, 71, start=0))
        content = asyncio.run(access.property(0, 71, 1))

        assert (count, content) == (b'\0\x01', b'\0\x07')

    @pytest.mark.parametrize(('index', 'pid', 'count', 'start'),
                             [(1, 71, 1, 0), (0, 72, 1, 0), (0, 71, 2, 0), (0, 71, 3, 2), (0, 71, 1, 1)])
    def test_other_reads_still_reach_the_device_after_priming(self, index, pid, count, start):
        device = Device(types=[0] * 5)
        access = CachedIoListAccess(device)
        access.prime([0, 1, 9])

        try:
            asyncio.run(access.property(index, pid, count, start))
        except AssertionError:
            pass  # the fake device knows only PID 71 and PID 1

        assert device.calls == [(index, pid, count, start)]

    def test_everything_else_belongs_to_the_inner_access(self):
        device = Device()

        data = asyncio.run(CachedIoListAccess(device).memory(0x100, 3))

        assert data == bytes(3)


class ApduRecorder:
    """An inner access that records the maximum APDU size of every property read."""

    def __init__(self):
        self.sizes = []

    async def property(self, index, pid, count=1, start=1, max_apdu=15):
        self.sizes.append(max_apdu)
        return b''


class TestApduSizeOfReads:
    def test_a_read_without_a_size_uses_the_standard_apdu_size(self):
        inner = ApduRecorder()

        asyncio.run(CachedIoListAccess(inner).property(1, 5))

        assert inner.sizes == [15]

    @pytest.mark.parametrize('size', [9, 13, 254])
    def test_the_size_of_a_read_reaches_the_device(self, size):
        inner = ApduRecorder()

        asyncio.run(CachedIoListAccess(inner).property(1, 5, max_apdu=size))

        assert inner.sizes == [size]


class TestIoListIndex:
    @pytest.mark.parametrize(('reference', 'expected'), [(0, 0), (3, 4), (5, 5)])
    def test_unique_type_gives_its_position_in_the_list(self, reference, expected):
        assert io_list_index(PROFILE, list(SYSTEM_B_LIST), reference) == expected

    @pytest.mark.parametrize(('reference', 'expected'), [(1, 1), (2, 3), (3, 4)])
    def test_duplicate_types_are_told_apart_by_their_occurrence(self, reference, expected):
        objects = {1: 5, 2: 5, 3: 5}

        assert io_list_index(objects, [0, 5, 7, 5, 5], reference) == expected

    def test_occurrence_follows_the_reference_order_not_the_dict_order(self):
        objects = {2: 5, 1: 5}

        assert io_list_index(objects, [0, 5, 5], 1) == 1
        assert io_list_index(objects, [0, 5, 5], 2) == 2

    def test_missing_type_is_refused(self):
        with pytest.raises(APDUError):
            io_list_index(PROFILE, [0, 1, 2], 3)

    def test_type_that_appears_twice_in_the_device_but_once_in_the_profile_is_ambiguous(self):
        with pytest.raises(APDUError):
            io_list_index({1: 5}, [0, 5, 5], 1)

    def test_fewer_occurrences_in_the_device_than_in_the_profile_are_refused(self):
        with pytest.raises(APDUError):
            io_list_index({1: 5, 2: 5}, [0, 5], 2)


class TestProcedure:
    @pytest.mark.parametrize(('mask', 'strategy'), [
        ('MV-0020', 'object_type'), ('MV-0701', 'object_type'), ('MV-07B0', 'io_list'),
        ('MV-17B0', 'io_list'), ('MV-0010', None),
        # System 300 names its procedure from the mask data: the memory format has fixed objects, the property
        # format declares types only
        ('MV-0300-01000000000000000000', 'fixed'), ('MV-0300-01000001000000000000', 'io_list')])
    def test_the_mask_family_selects_the_procedure(self, mask, strategy):
        app = make_app(mask)

        assert procedure(app)[0] == strategy

    @pytest.mark.parametrize('mask', ['MV-0020', 'MV-07B0', 'MV-0010', 'MV-0300-01000001000000000000'])
    def test_the_profile_objects_are_those_of_the_application(self, mask):
        app = make_app(mask)

        assert procedure(app)[1] == profile_objects(app)

    def test_resolver_for_a_capture_takes_the_device_access_and_the_profile_objects(self):
        from knxplain.devices.masks.catalog import profile_for_application
        app, device = make_app('MV-07B0'), Device()

        resolver = ObjectResolver.for_capture(device, app, profile_for_application(app))

        assert (resolver.strategy, resolver.objects, resolver.access.inner) == ('io_list', PROFILE, device)


class TestResolverAccess:
    def test_a_plain_access_is_wrapped_for_the_io_list_cache(self):
        device = Device()

        resolver = ObjectResolver(device, {}, 'fixed')

        assert isinstance(resolver.access, CachedIoListAccess)
        assert resolver.access.inner is device

    def test_a_cached_access_is_shared_not_wrapped_again(self):
        cached = CachedIoListAccess(Device())

        resolver = ObjectResolver(cached, {}, 'fixed')

        assert resolver.access is cached


class TestReferenceBounds:
    @pytest.mark.parametrize('form', ['fixed', 'profile'])
    @pytest.mark.parametrize('reference', [-1, 256, 1000])
    def test_reference_outside_the_address_space_is_refused(self, form, reference):
        resolver = ObjectResolver(Device(), PROFILE, 'fixed')

        with refused(ConfigurationReadError) as caught:
            resolve(resolver, ObjectTarget(reference, form))

        assert caught.value.details == {'code': 'object_resolution_failed', 'object_reference': reference}

    @pytest.mark.parametrize('reference', [0, 255])
    def test_the_border_references_are_allowed(self, reference):
        resolver = ObjectResolver(Device(), PROFILE, 'fixed')

        assert resolve(resolver, ObjectTarget(reference, 'fixed')) == [reference]
        assert resolve(resolver, ObjectTarget(reference, 'profile')) == [reference]


class TestFixedTargets:
    @pytest.mark.parametrize('strategy', ['io_list', 'object_type', 'fixed', None])
    def test_a_fixed_target_is_its_own_index_without_any_read(self, strategy):
        device = Device()
        resolver = ObjectResolver(device, PROFILE, strategy)

        indices = resolve(resolver, ObjectTarget(0, 'fixed'), ObjectTarget(77, 'fixed'))

        assert indices == [0, 77]
        assert device.calls == []

    def test_a_fixed_target_leaves_no_resolution_evidence(self):
        resolver = ObjectResolver(Device(), PROFILE, 'io_list')
        resolve(resolver, ObjectTarget(4, 'fixed'))

        assert resolver.evidence() == {}


class TestFixedStrategy:
    def test_the_reference_is_the_index(self):
        device = Device()
        resolver = ObjectResolver(device, {1: 1}, 'fixed')

        assert resolve(resolver, ObjectTarget(2, 'profile'), ObjectTarget(9, 'profile')) == [2, 9]
        assert device.calls == []

    def test_the_procedure_is_named_in_the_evidence(self):
        resolver = ObjectResolver(Device(), {1: 1}, 'fixed')
        resolve(resolver, ObjectTarget(2, 'profile'))

        assert resolver.evidence() == {'object_resolution': 'fixed'}


class TestMissingStrategy:
    def test_a_mask_without_resolution_refuses_a_profile_target(self):
        resolver = ObjectResolver(Device(), PROFILE, None)

        with refused(ConfigurationReadError) as caught:
            resolve(resolver, PROFILE_TARGET)

        assert caught.value.details == {'code': 'object_resolution_failed', 'object_reference': 3}

    def test_a_refused_resolution_leaves_no_evidence(self):
        resolver = ObjectResolver(Device(), PROFILE, None)
        with refused(ConfigurationReadError):
            resolve(resolver, PROFILE_TARGET)

        assert resolver.evidence() == {}


class TestObjectTypeStrategy:
    def objects_resolver(self, device, objects=None):
        return ObjectResolver(device, {0: 0, 1: 1, 2: 2, 3: 3} if objects is None else objects, 'object_type')

    def test_the_reference_is_the_index_when_the_device_reports_the_declared_type(self):
        device = Device(types=[0, 1, 2, 3])
        resolver = self.objects_resolver(device)

        assert index_of(resolver, 2) == 2
        assert device.calls == [(2, 1, 1, 1)]

    def test_another_type_than_declared_is_refused(self):
        resolver = self.objects_resolver(Device(types=[0, 1, 9, 3]))

        with refused(ConfigurationReadError) as caught:
            index_of(resolver, 2)

        assert caught.value.details == {'code': 'object_resolution_failed', 'object_reference': 2,
                                        'object_type': 2}

    @pytest.mark.parametrize('answer', [b'', b'\x02', b'\0\0\x02'])
    def test_an_answer_of_the_wrong_length_is_refused(self, answer):
        class Short(Device):
            async def property(self, index, pid, count=1, start=1, max_apdu=15):
                return answer
        resolver = self.objects_resolver(Short(types=[0, 1, 2, 3]))

        with refused(ConfigurationReadError):
            index_of(resolver, 2)

    def test_an_object_beyond_the_profile_keeps_the_type_it_reports(self):
        resolver = self.objects_resolver(Device(types=[0, 1, 2, 3, 4, 0x1234]))

        assert index_of(resolver, 5) == 5
        assert resolver.evidence()['object_types'] == [[5, 0x1234]]

    def test_an_object_beyond_the_profile_still_needs_a_valid_answer(self):
        class Short(Device):
            async def property(self, index, pid, count=1, start=1, max_apdu=15):
                return b'\x01'
        resolver = self.objects_resolver(Short(types=[0] * 6))

        with refused(ConfigurationReadError) as caught:
            index_of(resolver, 5)

        assert caught.value.details['object_type'] is None

    def test_a_reference_of_type_zero_matches_a_declared_zero(self):
        resolver = self.objects_resolver(Device(types=[0, 1, 2, 3]))

        assert index_of(resolver, 0) == 0

    def test_the_evidence_lists_every_checked_object_sorted_by_reference(self):
        resolver = self.objects_resolver(Device(types=[0, 1, 2, 3]))
        resolve(resolver, ObjectTarget(3, 'profile'), ObjectTarget(1, 'profile'), ObjectTarget(2, 'profile'))

        assert resolver.evidence() == {'object_resolution': 'object_type',
                                       'object_types': [[1, 1], [2, 2], [3, 3]]}

    def test_a_failed_check_is_not_recorded(self):
        resolver = self.objects_resolver(Device(types=[0, 1, 9, 3]))
        resolve(resolver, ObjectTarget(1, 'profile'))
        with refused(ConfigurationReadError):
            index_of(resolver, 2)

        assert resolver.evidence()['object_types'] == [[1, 1]]


class TestIoListStrategy:
    def test_the_index_is_the_position_of_the_type_in_the_object_list(self):
        resolver = system_b()

        assert index_of(resolver, 3) == 4
        assert index_of(resolver, 4) == 3
        assert index_of(resolver, 5) == 5

    def test_a_reference_outside_the_profile_is_refused(self):
        device = Device()
        resolver = system_b(device)

        with refused(ConfigurationReadError) as caught:
            index_of(resolver, 99)

        assert caught.value.details == {'code': 'object_resolution_failed', 'object_reference': 99}
        assert device.calls == []

    def test_the_object_list_is_read_from_the_device_once(self):
        device = Device()
        resolver = system_b(device)

        first = index_of(resolver, 3)
        reads = len(device.calls)
        second = index_of(resolver, 4)

        assert (first, second) == (4, 3)
        assert reads > 0
        assert len(device.calls) == reads

    def test_the_checked_list_is_primed_for_later_readers_of_the_access(self):
        device = Device()
        resolver = system_b(device)
        index_of(resolver)
        reads = len(device.calls)

        count = asyncio.run(resolver.access.property(0, 71, start=0))

        assert count == b'\0\x06'
        assert len(device.calls) == reads

    def test_duplicate_object_types_are_resolved_by_their_occurrence(self):
        device = Device(io_list=(0, 5, 7, 5))
        resolver = system_b(device, {1: 5, 2: 5})

        assert resolve(resolver, ObjectTarget(1, 'profile'), ObjectTarget(2, 'profile')) == [1, 3]

    def test_a_missing_type_is_refused_with_its_type_in_the_details(self):
        resolver = system_b(Device(io_list=(0, 1, 2)))

        with refused(ConfigurationReadError) as caught:
            index_of(resolver, 3)

        assert caught.value.details == {'code': 'object_resolution_failed', 'object_reference': 3,
                                        'object_type': 9}

    def test_an_object_list_that_cannot_be_read_is_refused(self):
        resolver = system_b(Device(io_list=[], types=[0]))

        with refused(ConfigurationReadError) as caught:
            index_of(resolver)

        assert caught.value.details == {'code': 'object_resolution_failed', 'object_reference': 3}

    def test_the_object_list_is_not_primed_after_a_failed_read(self):
        resolver = system_b(Device(io_list=[], types=[0]))
        with refused(ConfigurationReadError):
            index_of(resolver)

        assert resolver.evidence() == {'object_resolution': 'io_list'}

    def test_a_device_without_io_list_resolves_through_the_object_type_scan(self):
        device = Device(io_list=None, types=SYSTEM_B_LIST)
        resolver = system_b(device)

        assert index_of(resolver, 3) == 4
        assert resolver.evidence() == {'object_resolution': 'io_list', 'io_list': list(SYSTEM_B_LIST),
                                       'io_list_source': 'object_type_scan'}

    def test_the_evidence_holds_the_list_but_names_no_source_for_a_real_io_list(self):
        resolver = system_b()
        index_of(resolver)

        assert resolver.evidence() == {'object_resolution': 'io_list', 'io_list': list(SYSTEM_B_LIST)}

    def test_the_evidence_list_is_a_copy(self):
        resolver = system_b()
        index_of(resolver)

        resolver.evidence()['io_list'].append(99)

        assert resolver.evidence()['io_list'] == list(SYSTEM_B_LIST)


class TestEvidence:
    def test_nothing_resolved_nothing_to_prove(self):
        assert system_b().evidence() == {}

    def test_a_resolver_without_procedure_has_no_evidence(self):
        resolver = ObjectResolver(Device(), {}, None)

        assert resolver.evidence() == {}


class TestVerifyUnchanged:
    def verify(self, resolver):
        asyncio.run(resolver.verify_unchanged())

    def test_nothing_resolved_nothing_to_read_again(self):
        device = Device()

        self.verify(system_b(device))

        assert device.calls == []

    def test_an_unchanged_object_list_passes(self):
        device = Device()
        resolver = system_b(device)
        index_of(resolver)

        self.verify(resolver)

    def test_the_object_list_is_read_again_from_the_device_not_from_the_cache(self):
        device = Device()
        resolver = system_b(device)
        index_of(resolver)
        reads = len(device.io_list_reads())

        self.verify(resolver)

        assert len(device.io_list_reads()) > reads

    def test_a_changed_object_list_rejects_the_reading(self):
        device = Device()
        resolver = system_b(device)
        index_of(resolver)
        device.io_list = [0, 1, 2, 3, 4, 9]

        with refused(ConfigurationReadError):
            self.verify(resolver)

    def test_an_object_list_that_became_unreadable_rejects_the_reading(self):
        device = Device()
        resolver = system_b(device)
        index_of(resolver)
        device.io_list = []

        with refused(ConfigurationReadError):
            self.verify(resolver)

    def test_the_same_list_from_another_source_rejects_the_reading(self):
        device = Device()
        resolver = system_b(device)
        index_of(resolver)
        device.io_list = None

        with refused(ConfigurationReadError):
            self.verify(resolver)

    def test_unchanged_object_types_pass(self):
        device = Device(types=[0, 1, 2, 3])
        resolver = ObjectResolver(device, {1: 1, 2: 2, 3: 3}, 'object_type')
        resolve(resolver, ObjectTarget(1, 'profile'), ObjectTarget(3, 'profile'))

        self.verify(resolver)

    @pytest.mark.parametrize('changed', [1, 3])
    def test_a_changed_object_type_rejects_the_reading(self, changed):
        device = Device(types=[0, 1, 2, 3])
        resolver = ObjectResolver(device, {1: 1, 2: 2, 3: 3}, 'object_type')
        resolve(resolver, ObjectTarget(1, 'profile'), ObjectTarget(3, 'profile'))
        device.types[changed] = 0x77

        with refused(ConfigurationReadError):
            self.verify(resolver)

    def test_an_object_type_beyond_the_profile_is_checked_again_too(self):
        device = Device(types=[0, 1, 2, 3, 4, 0x1234])
        resolver = ObjectResolver(device, {1: 1}, 'object_type')
        index_of(resolver, 5)
        device.types[5] = 0x4321

        with refused(ConfigurationReadError):
            self.verify(resolver)


class TestValuesOfRefusals:
    """The user text names what failed: these are the values that fill its placeholders."""

    def test_a_reference_outside_the_profile_is_named(self):
        with refused(ConfigurationReadError) as caught:
            index_of(system_b(), 99)

        assert caught.value.args[0].values == {'reference': 99}

    def test_another_type_than_declared_names_the_object_and_both_types(self):
        resolver = ObjectResolver(Device(types=[0, 1, 9, 3]), {0: 0, 1: 1, 2: 2, 3: 3}, 'object_type')

        with refused(ConfigurationReadError) as caught:
            index_of(resolver, 2)

        assert caught.value.args[0].values == {'reference': 2, 'actual': '0009', 'kind': 2}

    def test_an_object_list_that_cannot_be_read_gives_the_reason(self):
        resolver = system_b(Device(io_list=[], types=[0]))

        with refused(ConfigurationReadError) as caught:
            index_of(resolver)

        assert caught.value.args[0].values == {'error': caught.value.__cause__}

    def test_a_missing_object_type_names_the_type_and_the_reference(self):
        resolver = system_b(Device(io_list=(0, 1, 2)))

        with refused(ConfigurationReadError) as caught:
            index_of(resolver, 3)

        assert caught.value.args[0].values == {'kind': 9, 'reference': 3}
