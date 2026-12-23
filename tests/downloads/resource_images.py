"""Applications with edited mask files, segments, load operations and a fake runtime engine for the download tests
of `resources`, `absolute`, `property_transfers` and `targets`.

The mask files are the bundled ones: MV-07B0 System B (relative tables), MV-0300-01000001000000000000 System 300
(property tables), MV-0020 System 2 (memory tables), MV-091A router (filter table). `edit_resource` changes one
resource of such a mask, so a test names only the detail it breaks.
"""
import copy
import hashlib
from xml.etree import ElementTree

from configuration.conftest import make_app
from knxplain.downloads.runtime import PropertyDescription
from knxplain.transport.apdu import APDUCapacity

RELATIVE_MASK = 'MV-07B0'
PROPERTY_MASK = 'MV-0300-01000001000000000000'
MEMORY_MASK = 'MV-0020'
ROUTER_MASK = 'MV-091A'
BIG = APDUCapacity(255, 255)
SMALL = APDUCapacity(16, 16)


def _local(tag):
    return tag.rsplit('}', 1)[-1]


def _children_named(node, name):
    return [c for c in node if _local(c.tag) == name]


def resource_nodes(app, name):
    """The resources of this name in the current (not legacy) configurations of the mask."""
    configs = [c for c in app.mask_definition if _local(c.tag) == 'HawkConfigurationData'
               and c.get('LegacyVersion') is None]
    return [n for c in configs for n in c.iter() if _local(n.tag) == 'Resource' and n.get('Name') == name]


def edit_resource(app, name, *, access=None, location=None, kind=None, drop=None, nth=0):
    """Change one resource of the mask of `app`. `location` and `kind` are attribute changes of the `Location` and
    `ResourceType` element (None removes the attribute), `drop` removes a child element by its name. An empty
    `access` removes the `Access` attribute."""
    node = resource_nodes(app, name)[nth]
    if access is not None:
        node.attrib.pop('Access', None) if access == '' else node.set('Access', access)
    for child_name, changes in (('Location', location), ('ResourceType', kind)):
        for child in _children_named(node, child_name):
            for key, value in (changes or {}).items():
                child.attrib.pop(key, None) if value is None else child.set(key, value)
    for child_name in ([drop] if drop else []):
        for child in _children_named(node, child_name):
            node.remove(child)
    return app


def rename_resource(app, name, new_name):
    """Another name for the resource; None removes the name."""
    node = resource_nodes(app, name)[0]
    node.attrib.pop('Name', None) if new_name is None else node.set('Name', new_name)
    return app


def add_image_location(app, name, **attributes):
    node = resource_nodes(app, name)[0]
    node.insert(0, ElementTree.Element(node[0].tag.replace('Location', 'ImgLocation'), attributes))
    return app


def duplicate_resource(app, name):
    """A second resource of the same name, behind the first one."""
    node = resource_nodes(app, name)[0]
    parent = next(p for p in app.mask_definition.iter() if node in list(p))
    parent.append(copy.deepcopy(node))
    return app


def add_config(app, **attributes):
    """Another, empty `HawkConfigurationData`; `LegacyVersion` makes it a legacy one."""
    config = next(n for n in app.mask_definition if _local(n.tag) == 'HawkConfigurationData')
    app.mask_definition.append(ElementTree.Element(config.tag, attributes))
    return app


def mark_legacy(app):
    for config in _children_named(app.mask_definition, 'HawkConfigurationData'):
        config.set('LegacyVersion', '1')
    return app


def remove_configs(app):
    for config in _children_named(app.mask_definition, 'HawkConfigurationData'):
        app.mask_definition.remove(config)
    return app


def set_interface_objects(app, *objects):
    """Replace the interface objects of the mask: (index or None, object type)."""
    config = next(n for n in app.mask_definition if _local(n.tag) == 'HawkConfigurationData')
    holder = next(n for n in config if _local(n.tag) == 'InterfaceObjects')
    for child in list(holder):
        holder.remove(child)
    for index, kind in objects:
        attributes = {'ObjectType': str(kind)} | ({'Index': str(index)} if index is not None else {})
        holder.append(ElementTree.Element(holder.tag.replace('InterfaceObjects', 'InterfaceObject'), attributes))
    return app


def attrs(text):
    """Attributes from 'Name=value Name=value', so a parametrized case is a plain string."""
    return dict(pair.split('=') for pair in text.split())


def relative_app():
    return make_app(RELATIVE_MASK)


def property_app():
    return make_app(PROPERTY_MASK)


def memory_app():
    return make_app(MEMORY_MASK)


def router_app():
    return make_app(ROUTER_MASK)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def relative_segment(object_index, offset, raw, *, mask=None, id=None, **extra):
    """A relative segment of the image: `raw` at `offset` of the table of `object_index`."""
    segment = {'id': id or f'rel-{object_index}-{offset}', 'kind': 'relative', 'object_index': object_index,
               'offset': offset, 'size': len(raw), 'data_hex': raw.hex(), 'sha256': digest(raw), **extra}
    if mask is not None:
        segment['write_mask_hex'] = mask.hex()
    return segment


def absolute_segment(address, raw, *, id=None, mask=None, **extra):
    segment = {'id': id or f'abs-{address}', 'kind': 'absolute', 'address': address, 'size': len(raw),
               'data_hex': raw.hex(), 'sha256': digest(raw), **extra}
    if mask is not None:
        segment['write_mask_hex'] = mask.hex()
    return segment


def op(name, attributes=None, *, index=0, source='profile', **extra):
    """One operation of a load plan."""
    return {'operation': name, 'attributes': dict(attributes or {}), 'index': index, 'source': source, **extra}


def load_plan(*operations, blockers=()):
    """A load plan as `plan.py` leaves it; the operations get their position as `index` when they have none."""
    numbered = [dict(o, index=i) if o['index'] == 0 else o for i, o in enumerate(operations)]
    return {'operations': numbered, 'blockers': [dict(b) for b in blockers], 'bindings': []}


def resources_of(*, tables=(), segments=(), properties=(), blockers=(), table_properties=None):
    """The `build_resources` result in the fields that `bind_load_plan` reads."""
    result = {'tables': [dict(t) for t in tables], 'relative_segments': [dict(s) for s in segments],
              'properties': [dict(p) for p in properties], 'blockers': [dict(b) for b in blockers]}
    if table_properties is not None:
        result['table_properties'] = [dict(t) for t in table_properties]
    return result


def table_record(index, size, *, resource=None):
    return {'resource': resource or f'Table{index}', 'object_index': index, 'size': size, 'count': 0,
            'segment_id': f'knxplain-resource-{index}', 'source': 'captured_property_serialization'}


def property_record(object_index, property_id, raw, *, start_index=1, count=1, **extra):
    return {'object_index': object_index, 'property_id': property_id, 'start_index': start_index, 'count': count,
            'data_hex': raw.hex(), **extra}


def request(object_index, property_id, *, start_index=1, count=1, **extra):
    return {'object_index': object_index, 'property_id': property_id, 'start_index': start_index, 'count': count,
            **extra}


class FakeEngine:
    """The part of the runtime engine that `write_property` uses. `memory` is the device: (object, pid, index) ->
    bytes of one element. `calls` lists the services that were sent; `reads` the logical property reads."""

    def __init__(self, *, pdt=2, writable=True, max_count=100, write_level=15, session_level=15, contract=None,
                 capacity=BIG, partial_context=None, device=None, confirmation=b'', object_index=0):
        self.index = 7
        self.objects = {0: object_index, 1: 1, 2: 2}
        self.capacity = capacity
        self.contract = {'properties': {(0, 52): {'pdt': pdt, 'width': 1}}} | (contract or {})
        self.descriptions = {}
        self.add_description(object_index, 52, pdt=pdt, writable=writable, max_count=max_count,
                             write_level=write_level)
        self.session_level = session_level
        self.report = {'skipped_unchanged_properties': []}
        self.written_properties = {}
        self.partial_context = partial_context
        self.device = dict(device or {})
        self.calls, self.reads, self.confirmation = [], [], confirmation

    def add_description(self, obj, pid, *, pdt=2, writable=True, max_count=100, write_level=15):
        self.descriptions[obj, pid] = PropertyDescription(obj, pid, 0, pdt, writable, max_count, 15, write_level)

    def _authorize(self, desc, start, count, *, write=False):
        desc.authorize(start, count, write=write, level=self.session_level)

    async def prop(self, obj, pid, start=1, count=1, expected=None):
        self.reads.append((obj, pid, start, count, expected))
        width = self.descriptions[obj, pid].width
        raw = b''.join(self.device.get((obj, pid, start + n), bytes(width)) for n in range(count))
        if expected is not None and raw != expected:
            raise ValueError('read-back differs')
        return raw

    async def call(self, service, expected=None, **fields):
        """A WriteProperty stores its elements in the device, like the real device does."""
        self.calls.append((service, expected, fields))
        data, width = fields['data'], self.descriptions[fields['object_index'], fields['property_id']].write_width
        for n in range(fields['count']):
            self.device[fields['object_index'], fields['property_id'], fields['start_index'] + n] = (
                data[n * width:(n + 1) * width])
        return self.confirmation or data


def write_operation(raw, *, object_index=0, property_id=52, start_index=1, count=None, mask=None, **extra):
    """A `LdCtrlWriteProp` operation with prepared data."""
    count = len(raw) if count is None else count
    operation = op('LdCtrlWriteProp', {'PropId': str(property_id)}, prepared_data_hex=raw.hex(),
                   property_request=request(object_index, property_id, start_index=start_index, count=count),
                   **extra)
    if mask is not None:
        operation['write_mask_hex'] = mask.hex()
    return operation
