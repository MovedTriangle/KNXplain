"""The download modes of the virtual fixture: plan selection and the retention check of unchosen allocations."""
import asyncio
import copy
from types import SimpleNamespace

import pytest

from configuration.conftest import refused
from knxplain.simulation import virtual_partial


def operation(index, **attributes):
    return {'index': index, 'operation': f'step{index}', 'attributes': attributes}


def image(**changes):
    operations = [operation(0), operation(1, LsmIdx='4'), operation(2, LsmIdx='1'), operation(3, ObjIdx='2'),
                  operation(4, ObjIdx='4'), operation(5, ObjIdx='3'),
                  {**operation(6, LsmIdx='4'), 'prepared_attributes': {'LsmIdx': '1'}}, operation(7)]
    plan = {'blockers': [], 'resource_binding_complete': True, 'operations': operations,
            'bindings': [{'index': 2, 'name': 'a'}, {'index': 4, 'name': 'b'}, {'index': 5, 'name': 'c'}]}
    plan.update(changes)
    return {'bound_load_plan': plan}


class TestSelectedPlan:
    @pytest.mark.parametrize('mode,kept,bindings', [
        ('full', [0, 1, 2, 3, 4, 5, 6, 7], [(2, 'a'), (4, 'b'), (5, 'c')]),
        ('par,grp', [0, 1, 2, 3, 4, 5, 6, 7], [(2, 'a'), (4, 'b'), (5, 'c')]),
        ('par', [0, 1, 4, 7], [(2, 'b')]),
        ('grp', [0, 2, 3, 5, 6, 7], [(1, 'a'), (3, 'c')]),
    ])
    def test_keeps_the_operations_of_the_chosen_objects(self, mode, kept, bindings):
        source = image()
        untouched = copy.deepcopy(source)
        plan = virtual_partial.selected_plan(source, mode)
        assert [op['operation'] for op in plan['operations']] == [f'step{i}' for i in kept]
        assert [op['index'] for op in plan['operations']] == list(range(len(kept)))
        assert [(b['index'], b['name']) for b in plan['bindings']] == bindings
        assert plan['mode'] == mode and source == untouched

    def test_a_plan_without_bindings_has_none(self):
        source = image()
        del source['bound_load_plan']['bindings']
        assert virtual_partial.selected_plan(source, 'full')['bindings'] == []

    def test_an_unknown_mode_is_refused(self):
        with refused():
            virtual_partial.selected_plan(image(), 'cfg')

    @pytest.mark.parametrize('change', [{'blockers': ['x']}, {'resource_binding_complete': False}],
                             ids=['blockers', 'incomplete'])
    def test_an_unbound_source_plan_is_refused(self, change):
        with refused():
            virtual_partial.selected_plan(image(**change), 'full')


class Engine:
    def __init__(self, mode, segments, chunk=2):
        self.virtual_context = SimpleNamespace(mode=mode)
        self.image = {'source_snapshot': {'segments': segments}}
        self.objects = {ref: ref + 10 for ref in (1, 2, 3, 4)}
        self.capacity = SimpleNamespace(memory_chunk_size=lambda: chunk)
        self.report, self.index, self.log = {}, 7, []

    async def prop(self, obj, pid, expected):
        self.log.append(('prop', obj, pid, expected))

    async def call(self, service, data, address, count):
        self.log.append((service, data, address, count))


def segment(ref, reference='00002000', data='0102030405', **more):
    return {'object_reference': ref, 'reference_hex': reference, 'data_hex': data, **more}


class TestRetention:
    def test_full_download_checks_nothing(self):
        engine = Engine('full', [segment(1)])
        asyncio.run(virtual_partial.verify_retention(engine))
        assert engine.log == [] and engine.report == {}

    def test_unchosen_allocations_are_read_back_in_chunks(self):
        engine = Engine('par', [segment(4), segment(1), segment(2, '00003100', 'aabb', offset=3)])
        asyncio.run(virtual_partial.verify_retention(engine))
        assert engine.log == [
            ('prop', 11, 7, b'\x00\x00\x20\x00'), ('MemoryRead', b'\x01\x02', 0x2000, 2),
            ('MemoryRead', b'\x03\x04', 0x2002, 2), ('MemoryRead', b'\x05', 0x2004, 1),
            ('prop', 12, 7, b'\x00\x00\x31\x00'), ('MemoryRead', b'\xaa\xbb', 0x3103, 2)]
        assert engine.report['retention_checks'] == [
            {'operation_index': 7, 'object_index': 11, 'bytes_verified': 5, 'scope': 'unchosen virtual allocation'},
            {'operation_index': 7, 'object_index': 12, 'bytes_verified': 2, 'scope': 'unchosen virtual allocation'}]

    def test_addresses_above_64_kib_use_user_memory(self):
        engine = Engine('grp', [segment(4, '0000ffff', '0102')], chunk=1)
        asyncio.run(virtual_partial.verify_retention(engine))
        assert engine.log[1:] == [('MemoryRead', b'\x01', 0xffff, 1), ('UserMemoryRead', b'\x02', 0x10000, 1)]
