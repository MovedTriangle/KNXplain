"""Fixed permanent identities for synthetic and historical test projects only."""
import copy
import uuid


def key(address):
    return uuid.uuid5(uuid.NAMESPACE_URL, 'knxplain:test-device:' + address).hex


def identified(raw):
    from knxplain.devices.keys import identify_import, profile_name
    # External import normalization supplies the shape. Fix random import IDs for
    # reproducible assertions; this helper is never available to runtime loaders.
    result = identify_import(raw)
    old_to_fixed = {k: key(d['individual_address']) for k, d in result['devices'].items()}
    def oid(value):
        owner, local = value.split('/', 1)
        return old_to_fixed[owner] + '/' + local
    result['devices'] = {old_to_fixed[k]: {**d, 'device_id': old_to_fixed[k],
        'profile_name': profile_name(d, old_to_fixed[k]),
        'communication_object_ids': [oid(x) for x in d['communication_object_ids']]}
        for k, d in result['devices'].items()}
    result['communication_objects'] = {oid(k): {**d, 'device_id': old_to_fixed[d['device_id']]}
                                       for k, d in result['communication_objects'].items()}
    for d in result['group_addresses'].values():
        d['communication_object_ids'] = [oid(x) for x in d['communication_object_ids']]
    def spaces(items):
        for d in items.values():
            d['devices'] = [old_to_fixed[k] for k in d['devices']]
            spaces(d['spaces'])
    spaces(result.get('locations', {}))
    for a in result.get('topology', {}).values():
        for line in a.get('lines', {}).values():
            line['devices'] = [old_to_fixed[k] for k in line.get('devices', [])]
    result.setdefault('addressing', {'scheme': 'trade-area-function', 'version': 1, 'areas': {}})
    result.setdefault('function_units', {})
    return result


def reading_device(snapshot):
    from fixture_data import current_project
    if snapshot.get('application', '').startswith('M-0001_A-0001'):
        from conftest import RAW
        return RAW['devices'][key(snapshot['address'])]
    return current_project()['devices'][key(snapshot['address'])]


def reading_filename(address, historical=False):
    if historical:
        from fixture_data import current_project
        device = current_project()['devices'][key(address)]
    else:
        from conftest import RAW
        device = RAW['devices'][key(address)]
    return device['profile_name'] + '.json'


def saved_record(snapshot):
    device = reading_device(snapshot)
    return {'format': 'knxplain-device-reading', 'version': 2,
            'device_id': device['device_id'], 'profile_name': device['profile_name'], 'snapshot': snapshot}


def profile_reading_bytes(path):
    """The reading stored in a profile file. The derived cache of the same file changes without a change of state."""
    import json
    from knxplain.devices.readings import reading_bytes
    return reading_bytes(json.loads(path.read_text())['reading'])


def write_profile(directory, snapshot):
    """Write a profile holding `snapshot` as its reading, without the checks of a real capture."""
    from knxplain.devices.profile_store import DeviceProfileStore
    device = reading_device(snapshot)
    directory.mkdir(parents=True, exist_ok=True)
    path = DeviceProfileStore(directory).path(device)
    path.write_bytes(DeviceProfileStore(directory).render(device, saved_record(snapshot)))
    return path


def touch_reading(path):
    """Change the reading of a profile file, as a new capture would."""
    import json
    from knxplain.devices.profile_store import DeviceProfileStore
    record = json.loads(path.read_text())
    reading = {**record['reading'], 'note': 'changed'}
    device = {'device_id': record['device_id'], 'profile_name': record['profile_name']}
    path.write_bytes(DeviceProfileStore(path.parent).render(device, reading))
