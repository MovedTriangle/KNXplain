"""Per-mask read scope; 1900 is a coupler, not an M112 application.

Only 0705 reads its tables through the PID 7 references of objects 1 and 2 and proves their allocation by MCB
(PID 27) or bracketed product EEPROM extents; its mask file has no feature that tells it apart from 2705/5705.
"""


def for_definition(identifier):
    if identifier == 'MV-1900':
        return frozenset({'program_identity', 'filter_table', 'serial_identity', 'coupler_address'})
    if identifier == 'MV-0705':
        return frozenset({'program_identity', 'tables', 'order_info', 'configuration', 'table_allocations'})
    return (frozenset({'program_identity', 'tables', 'order_info', 'configuration'})
            if identifier in {'MV-0700', 'MV-0701', 'MV-2705', 'MV-5705'} else frozenset())
