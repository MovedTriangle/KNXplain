"""Test helper: the object resolution evidence a hand-built reading of a 0705 product needs.

System 7 resolves profile references by object type (configuration/object_resolution.py): the reader reads PID 1
at each reference. In the 0705 profile every object type equals its index.
"""


def resolve_by_object_type(snapshot, *references):
    """The reading with procedure, checked object types and the PID 1 reads in front of its audit (in place)."""
    known = {tuple(pair) for pair in snapshot.get('object_types', [])}
    snapshot['object_resolution'] = 'object_type'
    snapshot['object_types'] = [list(pair) for pair in sorted(known | {(ref, ref) for ref in references})]
    snapshot['audit'][:0] = [{'type': 'PropertyValueRead', 'object_index': ref, 'property_id': 1, 'start_index': 1,
                              'count': 1} for ref in references]
    return snapshot
