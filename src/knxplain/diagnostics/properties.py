"""Bounded read-only samples, deliberately outside configuration acquisition."""
import asyncio
from datetime import datetime, timezone

from xknx.telegram import apci

from knxplain.configuration.reader import ReadOnlyConnection
from knxplain.i18n import t


def _now():
    return datetime.now(timezone.utc).isoformat()


async def read_system_b_group_object_sample(connection, *, element_limit=16, capture=None):
    """Sample object index 3/PID23; never resolve or correct an invalid count.

    This is an explicitly bounded diagnostic for the observed System-B profile.
    Index 0 and Description stay separate from sampled elements. Every sample
    uses a one-element request, keeping the response within a standard APDU.
    """
    if type(element_limit) is not int or not 1 <= element_limit <= 64:
        raise ValueError(t("Diagnostic sample limit must be an integer from 1 to 64"))
    conn = ReadOnlyConnection(connection)
    report = capture if capture is not None else {}
    report.update({'format': 'knxplain-property-diagnostic', 'version': 1,
        'started': _now(), 'object_index': 3, 'property_id': 23,
        'element_limit': element_limit, 'complete': False,
        'configuration_complete': False, 'written': False,
        'diagnostic_only': True, 'count_corrected': False,
        'status': 'pending', 'exchanges': [], 'samples': [], 'audit': conn.audit,
        'limitation': 'Decoded/reserialized APCI, not a raw network capture; '
                      'a stable bounded sample does not establish the active table length.'})

    async def exchange(request):
        row = {'request_hex': bytes(request.to_knx()).hex()}
        report['exchanges'].append(row)
        response = (await conn.request(request)).payload
        row.update(response_type=type(response).__name__,
                   response_hex=bytes(response.to_knx()).hex())
        return response

    async def value(pid, start, size):
        response = await exchange(apci.PropertyValueRead(
            object_index=3, property_id=pid, count=1, start_index=start))
        if (type(response) is not apci.PropertyValueResponse
                or response.object_index != 3 or response.property_id != pid
                or response.start_index != start or response.count != 1
                or len(response.data) != size):
            raise ValueError(t("Mismatched, negative or wrong-width property response"))
        return response.data

    async def metadata():
        kind = await value(1, 1, 2)
        state = await value(5, 1, 1)
        if kind != b'\x00\x09' or state != b'\x01':
            raise ValueError(t("Expected a loaded Group Object Table Object"))
        description = await exchange(apci.PropertyDescriptionRead(
            object_index=3, property_id=23, property_index=0))
        if (type(description) is not apci.PropertyDescriptionResponse
                or description.object_index != 3 or description.property_id != 23
                or (description.type_ & 0x3f) != 18
                or not 0 <= description.max_count <= 4095):
            raise ValueError(t("Expected a bounded PDT_GENERIC_02 array description"))
        count_bytes = await value(23, 0, 2)
        count = int.from_bytes(count_bytes, 'big')
        return {'object_type_hex': kind.hex(), 'load_state_hex': state.hex(),
            'description_type': description.type_, 'max_count': description.max_count,
            'property_index': description.property_index, 'access': description.access,
            'count_data_hex': count_bytes.hex(), 'reported_count': count,
            'count_exceeds_maximum': count > description.max_count}

    try:
        descriptor = await exchange(apci.DeviceDescriptorRead())
        if (type(descriptor) is not apci.DeviceDescriptorResponse
                or descriptor.descriptor != 0 or descriptor.value != 0x07b0):
            raise ValueError(t("Expected the observed System-B mask 07B0"))
        report['mask'] = '0x07B0'
        before = report['metadata_before'] = await metadata()
        bound = min(element_limit, before['max_count'])
        if not before['count_exceeds_maximum']:
            bound = min(bound, before['reported_count'])
        report['sample_bound'] = bound
        for pass_number in (1, 2):
            sample = {'pass': pass_number, 'elements': []}
            report['samples'].append(sample)
            for index in range(1, bound + 1):
                raw = await value(23, index, 2)
                sample['elements'].append({'index': index, 'data_hex': raw.hex()})
        after = report['metadata_after'] = await metadata()
        report['metadata_stable'] = before == after
        report['sample_stable'] = report['samples'][0]['elements'] == report['samples'][1]['elements']
        report['status'] = ('stable_diagnostic_sample'
            if report['metadata_stable'] and report['sample_stable'] else 'changed_during_diagnosis')
    except asyncio.CancelledError:
        report['status'] = 'diagnostic_interrupted'
        raise
    except Exception as error:
        report.update(status='diagnostic_failed', error=f'{type(error).__name__}: {error}')
    finally:
        report['finished'] = _now()
    return report
