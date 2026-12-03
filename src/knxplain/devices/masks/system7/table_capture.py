"""Bound legacy table reads using exact product EEPROM extents and live bases.

This describes readable raw ranges, not a verified device allocation or CRC.
"""
from knxplain.products.application import _child, _children, _local_name


def product_table_extents(app, tables, parameter_segments):
    if app.mask_version != 0x0705 or tables.get('layout') != 'memory':
        return []
    static = _child(app.program, 'Static')
    code = _children(_child(static, 'Code'), 'AbsoluteSegment')
    result = []
    for index, name, location in [(1, 'AddressTable', 'address_location'),
                                  (2, 'AssociationTable', 'association_location')]:
        node = _child(static, name)
        if node is None or node.get('Offset', '0') != '0':
            return []
        matches = [s for s in code if s.get('Id') == node.get('CodeSegment')]
        if len(matches) != 1:
            return []
        segment = matches[0]
        start, size = int(segment.get('Address', '-1')), int(segment.get('Size', '0'))
        allocations = {(int(n.get('Address', '-1')), int(n.get('Size', '0')))
            for n in app.program.iter() if _local_name(n.tag) == 'LdCtrlAbsSegment'
            and n.get('LsmIdx') == str(index) and n.get('MemType') == '3'}
        if (allocations != {(start, size)} or not 0 <= start < start + size <= 65536
                or tables.get(location) != start):
            return []
        if any(s.get('id') != segment.get('Id') and s.get('address') is not None
               and s['address'] < start + size and start < s['address'] + s['size']
               for s in parameter_segments):
            return []
        result.append({'object_index': index, 'code_segment': segment.get('Id'),
                       'address': start, 'size': size})
    if (
        result[0]['address'] < result[1]['address'] + result[1]['size']
        and result[1]['address'] < result[0]['address'] + result[0]['size']
    ):
        return []
    if sum(s['size'] for s in result + parameter_segments) > 65536:
        return []
    return result
