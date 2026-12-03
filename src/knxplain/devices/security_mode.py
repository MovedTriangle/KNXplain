"""KNX Data Secure security mode of a device, reads it before a download.

It sends one unauthenticated A_FunctionPropertyExtState_Read to the security
interface object: ReadFunctionPropExtAsync(17, 0, 51, new byte[2]). Its occurrence 0 is instance 1 on the wire.
No other security property is ever read.
"""
from knxplain.i18n import t

OBJECT_TYPE = 17
INSTANCE = 1
PROPERTY_ID = 51
QUERY = bytes(2)
STATES = ('off', 'on', 'unknown')


def is_query(object_type, instance, property_id, data) -> bool:
    """True only for the exact query; every other function property request stays forbidden."""
    return (object_type, instance, property_id, bytes(data)) == (OBJECT_TYPE, INSTANCE, PROPERTY_ID, QUERY)


def security_state(return_code: int, data: bytes) -> str:
    """off is return code 0, two data bytes and data[1] == 0. Anything unclear is unknown."""
    if return_code != 0 or len(data) != 2:
        return 'unknown'
    return 'off' if data[1] == 0 else 'on'


def security_record(return_code, data, reason=None) -> dict:
    """Snapshot field `security_mode`. A device without an answer has neither return code nor data, but a reason."""
    record = {'return_code': return_code, 'data_hex': None if data is None else bytes(data).hex(),
              'state': 'unknown' if return_code is None else security_state(return_code, bytes(data))}
    if reason is not None:
        record['reason'] = reason
    return record


AUDIT_ROW = {'type': 'FunctionPropertyExtStateRead', 'interface_object_type': OBJECT_TYPE, 'object_instance': INSTANCE,
             'property_id': PROPERTY_ID, 'data_hex': QUERY.hex()}


def validate_capture(secure_capable: bool, snapshot: dict) -> None:
    """The stored state belongs to exactly one audited query of a secure-capable product and matches its answer."""
    rows = [row for row in snapshot['audit'] if row.get('type') == AUDIT_ROW['type']]
    if any(row != AUDIT_ROW for row in rows):
        raise ValueError(t("The log contains a function property query other than the security state."))
    record = snapshot.get('security_mode')
    if record is None:
        if rows:
            raise ValueError(t("The security state query has no stored result."))
        return
    if not secure_capable or len(rows) != 1:
        raise ValueError(t("The security state is not proven by exactly one query of a secure-capable product."))
    if not _consistent(record):
        raise ValueError(t("The stored security state does not match the reply of the device."))


def _consistent(record) -> bool:
    if not isinstance(record, dict) or not set(record) <= {'return_code', 'data_hex', 'state', 'reason'}:
        return False
    code, data = record.get('return_code'), record.get('data_hex')
    if code is None:
        return data is None and record.get('state') == 'unknown' and isinstance(record.get('reason'), str) \
            and bool(record['reason'])
    if type(code) is not int or not 0 <= code <= 255 or not isinstance(data, str):
        return False
    try:
        return record.get('state') == security_state(code, bytes.fromhex(data))
    except ValueError:
        return False


def snapshot_state(snapshot) -> str | None:
    """Stored state of a capture; None when the capture has no security mode (all captures before this read)."""
    record = (snapshot or {}).get('security_mode')
    return record.get('state') if isinstance(record, dict) else None
