"""Builders for the job, order and backend tests: synthetic archives and local fakes only."""
from simulation.system7_data import (ASSOCIATION_AT, ADDRESS_AT, HARDWARE, OBJECTS_AT, PARAMETERS_AT, PRODUCT_STYLE,
                                     UNLOAD, archive, base_reading, lsm, once, procedure, product, segment, with_mcb)

SERIAL = '0083a1b2c3d4'
DEVICE_ID = 'c' * 32

TASK_PROCEDURE = procedure(
    f'<LdCtrlCompareProp ObjIdx="0" PropId="78" InlineData="{HARDWARE}"/>', UNLOAD,
    lsm(1, segment(1, ADDRESS_AT, 16)), lsm(2, segment(2, ASSOCIATION_AT, 16)),
    lsm(3, segment(3, PARAMETERS_AT, 22, 128), segment(3, OBJECTS_AT, 16, 128),
        f'<LdCtrlTaskSegment LsmIdx="3" Address="{PARAMETERS_AT}"/>'),
    '<LdCtrlLoadImageProp ObjIdx="3" PropId="27" Count="2"/>')


@once
def task_archive():
    """A System 7 (0705) archive with a task descriptor, which the local MDT load model requires."""
    item = product('MV-0705', TASK_PROCEDURE, program=f'{PRODUCT_STYLE} PeiType="0"')
    return archive(item, with_mcb(base_reading(item, '0x0705')))[0]
