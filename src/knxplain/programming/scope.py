"""The scope check that every real execution shares: only the bytes of the requested parameters and the
communication tables reproducible from the reading and the table configuration may change."""
import copy

from knxplain.configuration.image import build_image
from knxplain.configuration.tables import memory_table_ranges
from knxplain.downloads.markers import marker_for
from knxplain.downloads.engine import require
from knxplain.i18n import t, t_plural

TABLE_REBUILD = 'communication_table_rebuild'
TABLE_TARGET = ['tables', 1, 2, 3]
TABLE_KEYS = ('tables', 'table_segments', 'group_object_table', 'table_resource_segments')
NO_TABLES = (frozenset(), frozenset())


def _policy_kind_label(kind: str) -> str | None:
    labels = {'ets_parameter_policy': t('Parameter download policy'),
              'project_download_policy': t('project parameter policy')}
    return labels.get(kind)


def validate_job_scope(app, image, parameters, serial_number):
    """The complete real job scope: tables first, then every remaining segment byte against the parameters."""
    validate_table_scope(app, image)
    validate_parameter_scope(image, parameters, serial_number, table_area(app, image))
    if image.get('table_configuration') is not None:
        _require_unchanged_rebuild(app, image)


def validate_table_scope(app, image):
    """Without table configuration the tables stay as read. With it, the rebuild must reproduce them exactly."""
    original = image['source_snapshot']
    if image.get('table_configuration') is None:
        require(
            not _table_rebuilds(image)
            and image.get('table_segments') == original.get('table_segments')
            and image.get('tables') == original.get('tables')
            and image.get('group_object_table') == original.get('group_object_table')
            and not image.get('table_resource_segments'),
            t(
                'Group communication or own address changed: a real programming job without table configuration must '
                'not change the communication tables.'
            ),
        )
        return
    rebuilt = build_image(app, original, image['parameters'], address=image['address'],
                          product_sha256=image['product_sha256'], load_context=image.get('load_context'),
                          table_configuration=image['table_configuration'])
    require(all(image.get(key) == rebuilt.get(key) for key in TABLE_KEYS),
            t('The table bytes do not match the rebuild from the reading and the table configuration.'))
    require(image['segments'] == rebuilt['segments'],
            t('The segment bytes do not match the rebuild from the reading and the table configuration.'))
    require(image['changes'] == rebuilt['changes'],
            t('The list of changes does not match the rebuild from the reading and the table configuration.'))


def _require_unchanged_rebuild(app, image):
    """The resolved object activation must reproduce the reading: the rebuild without flag, link and parameter
    changes equals it byte for byte. Otherwise a wrong default or inference would rewrite untouched objects."""
    original = image['source_snapshot']
    try:
        unchanged = build_image(app, original, {}, address=image['address'], product_sha256=image['product_sha256'],
                                load_context=image.get('load_context'),
                                table_configuration={'links': copy.deepcopy(original['tables']['links']), 'flags': {}})
    except ValueError:
        unchanged = {'segments': []}
    # The product writes an ETS download marker that the reading holds only as a supplemental segment.
    rebuilt = [s for s in unchanged['segments'] if not _admitted_marker(image, s)]
    require(
        _bytes(rebuilt) == _bytes(original['segments'])
        and _bytes(unchanged.get('table_segments', [])) == _bytes(original.get('table_segments', []))
        and unchanged.get('tables') == original.get('tables')
        and unchanged.get('group_object_table') == original.get('group_object_table'),
        t(
            'The resolved object activation does not reproduce the reading byte for byte without changes. A real '
            'programming job would overwrite unchanged group objects.'
        ),
    )


def _bytes(segments) -> list:
    """Placement and content of segments, without image metadata such as write masks and checksums. A relative
    segment is placed by its reference: the image names it so, the reading also holds the runtime index."""
    return [(s.get('id'), s.get('address'), s.get('object_reference'), s['data_hex']) for s in segments]


def table_area(app, image):
    """Segment ids and absolute addresses of the tables a table rebuild names as target ['tables', 1, 2, 3].

    Property formats (System B) replace whole relative table allocations, memory formats write within the
    captured table ranges. Everything else, e.g. a pointer in the parameter segment, stays outside.
    """
    rebuilds = _table_rebuilds(image)
    require(
        all(change.get('target') == TABLE_TARGET for change in rebuilds),
        t(
            'Unknown table target of a table change: only the address table, the association table and the group '
            'object table are allowed.'
        ),
    )
    objects = {number for change in rebuilds for number in change['target'][1:]}
    if not objects:
        return NO_TABLES
    snapshot = image['source_snapshot']
    # The table target names references; the reading's object_index is the runtime index it was read at
    ids = frozenset(s['id'] for s in snapshot['segments']
                    if s.get('kind') == 'relative' and s.get('object_reference') in objects)
    addresses = frozenset(address for start, end in memory_table_ranges(app, snapshot, objects)
                          for address in range(start, end))
    return ids, addresses


def validate_parameter_scope(image, parameters, serial_number, area=NO_TABLES):
    """Pure bounded check of the parameter bytes only. It does not check tables: real jobs must use
    validate_job_scope, which runs validate_table_scope first.

    `area` (from table_area) holds the table bytes that validate_table_scope proved reproducible. The device is
    bound by its serial number, mask and program, which the adapter reads live before any write.
    """
    require(len(serial_number) == 12 and all(c in '0123456789abcdefABCDEF' for c in serial_number),
            t('The twelve-digit serial number of the device is missing.'))
    require(image['parameters'] == dict(parameters), t('The image does not carry exactly the requested parameters.'))
    table_ids, table_addresses = area
    allowed = _parameter_bits(image)
    allowed.update(dict.fromkeys(table_addresses, 0xFF))
    source = {s['id']: s for s in image['source_snapshot']['segments']}
    outside = []
    for segment in image['segments']:
        if _admitted_marker(image, segment):
            continue
        require(
            segment['id'] in source,
            t(
                'The image writes the memory area {segment}, which was not read. A real job writes only areas that '
                'were read.',
                segment=segment['id'],
            ),
        )
        if segment['id'] in table_ids:
            continue
        before, after = bytes.fromhex(source[segment['id']]['data_hex']), bytes.fromhex(segment['data_hex'])
        require(
            len(before) == len(after),
            t('The image changes the size of the memory area {segment}.', segment=segment['id']),
        )
        outside += [
            i for i, (a, b) in enumerate(zip(before, after)) if (a ^ b) & ~allowed.get(segment['address'] + i, 0)
        ]
    require(not outside, t('The image changes bits outside the requested parameters and the communication tables.'))


def _admitted_marker(image, segment) -> bool:
    """A proven ETS download marker (downloads.markers) that the reading holds only as a supplemental segment. Its
    bytes must be exactly the ones ETS writes."""
    marker = marker_for(image.get('application'), segment['id'])
    supplemental = image['source_snapshot'].get('supplemental_segments', [])
    if marker is None or not any((s['id'], s['address'], s['size']) == (marker.segment, marker.address, marker.size)
                                 for s in supplemental):
        return False
    require(
        segment['address'] == marker.address and segment['data_hex'] == marker.written_hex,
        t('The image writes {segment} with other bytes than the proven ETS download marker.', segment=segment['id']),
    )
    return True


def _parameter_bits(image) -> dict[int, int]:
    """Address -> bit mask of the requested parameters. Parameter changes carry no kind; every other non-table change
    is a derived rewrite, which no request covers and which therefore stays refused."""
    source = {s['id']: s for s in image['source_snapshot']['segments']}
    allowed = {}
    for change in image['changes']:
        if change.get('kind') == TABLE_REBUILD:
            continue
        require(change.get('kind') is None and 'offset' in change, _policy_rewrite_message(image, change))
        kind, target = change.get('target', [None, None])[:2]
        require(
            kind == 'segment' and target in source, t('A requested parameter lies outside the memory that was read.')
        )
        start = source[target]['address'] + change['offset']
        for i, bits in enumerate(bytes.fromhex(change['mask_hex'])):
            allowed[start + i] = allowed.get(start + i, 0) | bits
    return allowed


def _policy_rewrite_message(image, change) -> str:
    """Refusal: a re-derived parameter policy names policy, target and changed read bytes, any other kind
    gets a generic sentence."""
    kind = change.get('kind') or t('without kind')
    target = change.get('target') or [t('unknown')]
    name = ' '.join(str(part) for part in target[1:]) or str(target[0])
    label = _policy_kind_label(kind)
    if label is None:
        return t(
            'Unexpected change of kind {kind} at {name}. A real programming job may change only requested parameters '
            'and the communication tables rebuilt from the reading.',
            kind=kind,
            name=name,
        )
    before = next((s for s in image['source_snapshot']['segments'] if s['id'] == name), None)
    after = next((s for s in image['segments'] if s['id'] == name), None)
    changed = name
    if before is not None and after is not None:
        pairs = zip(bytes.fromhex(before['data_hex']), bytes.fromhex(after['data_hex']))
        changed = t_plural(
            '{count} byte in {name}', '{count} bytes in {name}', sum(a != b for a, b in pairs), name=name
        )
    return t(
        'The rebuilt {policy} differs from the reading: it changes {changed} without a requested parameter. A real '
        'programming job stays blocked until the rebuild for this product matches the bytes read from the device.',
        policy=label,
        changed=changed,
    )


def _table_rebuilds(image):
    return [change for change in image['changes'] if change.get('kind') == TABLE_REBUILD]
