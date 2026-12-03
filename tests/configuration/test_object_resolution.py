import asyncio
from types import SimpleNamespace

import pytest

from knxplain.configuration.errors import ConfigurationReadError
from knxplain.configuration.object_resolution import CachedIoListAccess, ObjectResolver, ObjectTarget

PROFILE = {0: 0, 1: 1, 2: 2, 3: 9, 4: 3, 5: 4}


class Access:
    """Answers PID 71 of object 0 from `io_list` and PID 1 from `types`; counts every read."""

    def __init__(self, io_list=None, types=None):
        self.io_list, self.types, self.reads = io_list, types or {}, []

    async def property(self, index, pid, count=1, start=1, max_apdu=15):
        self.reads.append((index, pid, count, start))
        if (index, pid) == (0, 71) and self.io_list is not None:
            if start == 0:
                return len(self.io_list).to_bytes(2, 'big')
            return b''.join(t.to_bytes(2, 'big') for t in self.io_list[start - 1:start - 1 + count])
        if pid == 1 and index in self.types:
            return self.types[index].to_bytes(2, 'big')
        raise AssertionError(f'unexpected read {index}/{pid}')

    def io_reads(self):
        return [r for r in self.reads if r[:2] == (0, 71)]


def resolve(resolver, *targets):
    async def run():
        return [await resolver.runtime_index(t) for t in targets]
    return asyncio.run(run())


def test_fixed_target_is_read_directly_without_io_list():
    access = Access(io_list=[0, 1, 2, 9, 3, 4])
    resolver = ObjectResolver(access, PROFILE, 'io_list')
    assert resolve(resolver, ObjectTarget(4, 'fixed')) == [4]
    assert access.reads == []
    assert resolver.evidence() == {}


def test_profile_target_follows_the_io_list():
    resolver = ObjectResolver(Access(io_list=[0, 1, 2, 9, 4, 3]), PROFILE, 'io_list')
    assert resolve(resolver, ObjectTarget(5, 'profile'), ObjectTarget(4, 'profile')) == [4, 5]
    assert resolver.evidence() == {'object_resolution': 'io_list', 'io_list': [0, 1, 2, 9, 4, 3]}


def test_the_io_list_is_read_once_per_reading():
    access = Access(io_list=[0, 1, 2, 9, 3, 4])
    resolver = ObjectResolver(access, PROFILE, 'io_list')
    resolve(resolver, ObjectTarget(1, 'profile'), ObjectTarget(4, 'profile'), ObjectTarget(5, 'profile'))
    # Count, list, count again: the stability check of ResourceAccess, once for the whole reading
    assert access.io_reads() == [(0, 71, 1, 0), (0, 71, 6, 1), (0, 71, 1, 0)]


def test_a_shared_cached_access_serves_the_io_list_to_other_readers():
    access = Access(io_list=[0, 1, 2, 9, 3, 4])
    cached = CachedIoListAccess(access)
    resolve(ObjectResolver(cached, PROFILE, 'io_list'), ObjectTarget(5, 'profile'))
    first = len(access.io_reads())

    async def again():
        return await cached.property(0, 71, start=0), await cached.property(0, 71, 6)
    assert asyncio.run(again()) == (b'\x00\x06', bytes.fromhex('000000010002000900030004'))
    assert len(access.io_reads()) == first


def test_object_type_strategy_checks_pid_1_at_the_reference():
    access = Access(types={1: 1, 2: 1})
    resolver = ObjectResolver(access, PROFILE, 'object_type')
    assert resolve(resolver, ObjectTarget(1, 'profile')) == [1]
    assert access.io_reads() == []
    assert resolver.evidence() == {'object_resolution': 'object_type', 'object_types': [[1, 1]]}
    with pytest.raises(ConfigurationReadError, match='Objekttyp'):
        resolve(resolver, ObjectTarget(2, 'profile'))


@pytest.mark.parametrize('io_list', [[0, 1, 2, 9, 3], [0, 1, 2, 9, 3, 4, 4]])
def test_missing_or_ambiguous_type_is_refused(io_list):
    resolver = ObjectResolver(Access(io_list=io_list), PROFILE, 'io_list')
    with pytest.raises(ConfigurationReadError) as error:
        resolve(resolver, ObjectTarget(5, 'profile'))
    assert error.value.details['object_reference'] == 5


def test_a_reference_outside_the_profile_is_refused_where_the_io_list_resolves():
    with pytest.raises(ConfigurationReadError, match='Profil'):
        resolve(ObjectResolver(Access(io_list=[0]), PROFILE, 'io_list'), ObjectTarget(7, 'profile'))


def test_an_object_type_family_reads_a_manufacturer_object_at_its_index_with_type_evidence():
    """Objects beyond the mask profile (MDT 0705: object 6) stay at their index, as the System 7 adapter writes."""
    access = Access(types={6: 0x1234})
    resolver = ObjectResolver(access, PROFILE, 'object_type')
    assert resolve(resolver, ObjectTarget(6, 'profile')) == [6]
    assert resolver.evidence() == {'object_resolution': 'object_type', 'object_types': [[6, 0x1234]]}
    access.types[6] = 0x1235
    with pytest.raises(ConfigurationReadError, match='während des Lesens geändert'):
        asyncio.run(resolver.verify_unchanged())


def test_a_mask_without_a_resolution_procedure_refuses_profile_targets():
    resolver = ObjectResolver(Access(), PROFILE, None)
    assert resolve(resolver, ObjectTarget(3, 'fixed')) == [3]
    with pytest.raises(ConfigurationReadError, match='keine Objektauflösung'):
        resolve(resolver, ObjectTarget(3, 'profile'))


def test_verify_unchanged_detects_a_changed_io_list():
    access = Access(io_list=[0, 1, 2, 9, 3, 4])
    resolver = ObjectResolver(access, PROFILE, 'io_list')
    resolve(resolver, ObjectTarget(5, 'profile'))
    asyncio.run(resolver.verify_unchanged())
    access.io_list = [0, 1, 2, 9, 4, 3]
    with pytest.raises(ConfigurationReadError, match='während des Lesens geändert'):
        asyncio.run(resolver.verify_unchanged())


def test_verify_unchanged_detects_a_changed_object_type():
    access = Access(types={1: 1})
    resolver = ObjectResolver(access, PROFILE, 'object_type')
    resolve(resolver, ObjectTarget(1, 'profile'))
    access.types[1] = 2
    with pytest.raises(ConfigurationReadError, match='während des Lesens geändert'):
        asyncio.run(resolver.verify_unchanged())


def test_a_fixed_mask_reads_profile_references_at_their_index():
    access = Access()
    resolver = ObjectResolver(access, {}, 'fixed')
    assert resolve(resolver, ObjectTarget(10, 'profile')) == [10]
    assert access.reads == []
    assert resolver.evidence() == {'object_resolution': 'fixed'}


@pytest.mark.parametrize('family,strategy', [('system_b', 'io_list'), ('system7', 'object_type'),
                                             ('system2', 'object_type'), ('system1', None)])
def test_each_family_names_its_procedure(family, strategy, monkeypatch):
    from knxplain.configuration import object_resolution
    monkeypatch.setattr(object_resolution, 'profile_objects', lambda app: PROFILE)
    resolver = ObjectResolver.for_capture(Access(), SimpleNamespace(), SimpleNamespace(family=family))
    assert resolver.strategy == strategy


@pytest.mark.parametrize('builder,strategy', [('property_tables', 'io_list'), ('legacy', 'fixed')])
def test_system300_derives_its_procedure_from_the_declared_interface_objects(builder, strategy):
    import family_products
    from knxplain.devices.masks.catalog import profile_for_application
    app, _ = getattr(family_products, builder)()
    assert ObjectResolver.for_capture(Access(), app, profile_for_application(app)).strategy == strategy
