"""A real full job without any byte change is refused; a table-only change is a change (A4 Step 6, 1.1.7)."""
import copy

import pytest

from knxplain.programming.service import nothing_to_write

SOURCE = {'segments': [{'address': 16, 'size': 2, 'data_hex': '0102'}],
          'table_segments': [{'address': 64, 'size': 1, 'data_hex': '00'}],
          'tables': {'links': [[18, '6/2/0']]},
          'group_object_table': {'object_index': 3, 'property_id': 23, 'data_hex': '4f08', 'sha256': 'a'}}


def image(**changes):
    result = {**copy.deepcopy(SOURCE), 'source_snapshot': copy.deepcopy(SOURCE)}
    result.update(changes)
    return result


def test_an_unchanged_image_has_nothing_to_write():
    assert nothing_to_write(image()) is True


@pytest.mark.parametrize('changes', [
    # the read flag of object 18 on 1.1.7: 4f -> 47
    pytest.param(dict(group_object_table={**SOURCE['group_object_table'], 'data_hex': '4708', 'sha256': 'b'}),
                 id='flag in the group object table'),
    pytest.param(dict(segments=[{'address': 16, 'size': 2, 'data_hex': '0103'}]), id='parameter'),
    pytest.param(dict(table_segments=[{'address': 64, 'size': 1, 'data_hex': '01'}]), id='table segment')])
def test_a_changed_byte_is_a_change(changes):
    assert nothing_to_write(image(**changes)) is False
