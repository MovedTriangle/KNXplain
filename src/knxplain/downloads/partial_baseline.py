"""Bounded read-only partial-download observations; never grants execution."""
import asyncio
from datetime import datetime, timezone
import hashlib

from xknx.telegram import IndividualAddress
from knxplain.configuration.reader import ReadOnlyConnection, read_configuration
from knxplain.devices.reader import read_device_mask
from xknx.management.procedures import dmp_interface_object_read_r
from knxplain.downloads.partial import PartialExecution, compile_partial_download
from knxplain.i18n import t


def now():
    return datetime.now(timezone.utc).isoformat()


async def metadata(management, address, contract):
    audit = []
    result = {'audit':audit, 'started':now(), 'complete':False}
    try:
        async with management.connection(IndividualAddress(address)) as connection:
            reader = ReadOnlyConnection(connection)
            result['audit'] = reader.audit
            result['mask'] = await read_device_mask(reader)

            async def prop(obj, pid, start=1, count=1):
                return await dmp_interface_object_read_r(reader, obj, pid, count, start)
            count = int.from_bytes(await prop(0, 71, 0), 'big')
            if not 1 <= count <= 256:
                raise ValueError(t("The current interface object count is invalid."))
            kinds = []
            # Keep requests within the conservative read budget.
            for start in range(1, count + 1, 4):
                raw = await prop(0, 71, start, min(4, count - start + 1))
                if len(raw) != 2 * min(4, count - start + 1):
                    raise ValueError(t("The interface object list is invalid."))
                kinds.extend(int.from_bytes(raw[i:i+2], 'big') for i in range(0,len(raw),2))
            mapping = {}
            for ref, typ in contract['types'].items():
                matches = [i for i, kind in enumerate(kinds) if kind == typ]
                if len(matches) != 1:
                    raise ValueError(t("The current object mapping is not unique."))
                mapping[ref] = matches[0]
            result['mapping'], result['properties'] = mapping, {}
            for ref, obj in mapping.items():
                kind = await prop(obj, 1)
                if kind != contract['types'][ref].to_bytes(2,'big'):
                    raise ValueError(t("The object mapping changed."))
                for pid in ([5,7,13] if ref in {4,5} else [5,7]):
                    data = await prop(obj,pid)
                    if len(data) != {5:1,7:4,13:5}[pid]:
                        raise ValueError(t("A property of the partial baseline has an invalid width."))
                    result['properties'][f'{ref}/{pid}'] = data.hex()
            result['complete'] = True
    except asyncio.CancelledError:
        raise
    except Exception as error:
        result['error'] = {'type':type(error).__name__,'message':str(error)}
    result['finished'] = now()
    return result


async def collect_partial_baseline(raw, management, *, timeout=180):
    context = PartialExecution(raw, 'par')
    app, original, contract = context.source()
    report = {'format':'knxplain-partial-baseline', 'version':1, 'started':now(),
        'address':original['address'], 'archive_sha256':hashlib.sha256(raw).hexdigest(),
        'read_only':True, 'written':False, 'complete':False, 'download_ready':False,
        'hardware_verified':False, 'atomic_snapshot':False, 'observations':[]}
    try:
        async with asyncio.timeout(timeout):
            before = await metadata(management,original['address'],contract)
            report['observations'].append(before)
            if not before['complete']:
                return report
            snapshot = await read_configuration(management,original['address'],app,original['product_sha256'])
            report['snapshot'] = snapshot
            after = await metadata(management,original['address'],contract)
            report['observations'].append(after)

            def comparable(r):
                return {k:r.get(k) for k in ('mask','mapping','properties')}
            if not after['complete'] or comparable(before) != comparable(after):
                raise ValueError(t("The partial baseline changed during the read-only acquisition."))

            def identity(key):
                data = bytes.fromhex(before['properties'][key])
                return {
                    'manufacturer': int.from_bytes(data[:2], 'big'),
                    'number': int.from_bytes(data[2:4], 'big'),
                    'version': data[4],
                }

            props = before['properties']
            observations = {'mask_compatible':before['mask'] == app.mask_version,
                'ap1_state':int(props['4/5'],16), 'ap1':identity('4/13'),
                'ap2_state':int(props['5/5'],16), 'ap2':identity('5/13')}
            baseline = {ref:bytes.fromhex(props[f'{ref}/7']) for ref in (4,5)}
            archived = {(s['id'],s['size']):s['data_hex'] for s in original['source_snapshot']['segments']}
            current = {(s['id'],s['size']):s['data_hex'] for s in snapshot['segments']}
            report['archive_parameter_payload_matches'] = archived == current
            report['partial_plan'] = compile_partial_download(app,original,mode='par',
                observations=observations, baseline=baseline)
            if archived != current:
                report['partial_plan']['blockers'].append({'code':'fresh_parameter_payload_differs_from_archive'})
                report['partial_plan']['resource_binding_complete'] = False
            report.update(
                complete=True,
                observations_for_compiler=observations,
                baseline_for_compiler={str(k): v.hex() for k, v in baseline.items()},
                acquisition_scope=(
                    'stable metadata around supported configuration read; not an atomic hardware snapshot'
                ),
            )
    except asyncio.CancelledError:
        raise
    except Exception as error:
        report['error'] = {'type': type(error).__name__, 'message': str(error)}
        if getattr(error, 'snapshot', None) is not None:
            report['partial_snapshot'] = error.snapshot
    finally:
        report['finished'] = now()
    return report
