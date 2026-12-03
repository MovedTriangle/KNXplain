"""CRC algorithm conventions, independent of KNX segment/input selection.

These pure functions do not select a hardware profile or supply any bus bytes.
The AUG check value is fixed mathematically; existing device CRC paths remain
unchanged until their algorithm convention and input binding are established.
"""
import binascii


def crc16_ccitt_false(data: bytes) -> int:
    """Direct FFFF convention, check29B1; retained for captured Gira0705 data.

    This explicit convention is not the AUG algorithm or a default for System B.
    """
    if type(data) is not bytes:
        raise TypeError('CRC data must be bytes')  # i18n-ok: technical
    return binascii.crc_hqx(data, 0xffff)


def crc16_ccitt_aug(data: bytes) -> int:
    """Direct CRC-16/AUG-CCITT, check 123456789 -> E5CC.

    Poly=1021, direct Init=1D0F, RefIn/RefOut=false, XorOut=0.
    No extra zero bytes or bits are appended by this direct implementation.
    """
    if type(data) is not bytes:
        raise TypeError('CRC data must be bytes')  # i18n-ok: technical
    return binascii.crc_hqx(data, 0x1d0f)


def crc16_ccitt_augmented_register(data: bytes) -> int:
    """Independent serial polynomial-division form: FFFF and 16 final zeros.

    Input bits enter the register at the low end; this is not the high-byte
    XOR update convention used by crc_hqx. Both routines process MSB first.
    The initialization/finalization are fixed together to prevent mixing.
    """
    if type(data) is not bytes:
        raise TypeError('CRC data must be bytes')  # i18n-ok: technical
    register = 0xffff
    for value in data:
        for bit in range(7, -1, -1):
            high = register & 0x8000
            register = ((register << 1) | ((value >> bit) & 1)) & 0xffff
            if high:
                register ^= 0x1021
    for _ in range(16):
        high = register & 0x8000
        register = (register << 1) & 0xffff
        if high:
            register ^= 0x1021
    return register


def convention_evidence():
    """Reproducible math observations; no inferred prefix or device selection."""
    vectors = []
    for data in (b'', b'A', b'123456789', b'A' * 256, bytes(range(256))):
        direct = crc16_ccitt_aug(data)
        serial = crc16_ccitt_augmented_register(data)
        vectors.append({'data_hex': data.hex(), 'length': len(data),
            'direct_init_ffff': f'{binascii.crc_hqx(data, 0xffff):04x}',
            'direct_init_1d0f': f'{direct:04x}',
            'serial_init_ffff_augmented_16_bits': f'{serial:04x}',
            'direct_ffff_on_data_plus_two_zero_bytes': f'{binascii.crc_hqx(data + bytes(2), 0xffff):04x}',
            'equivalent_forms_match': direct == serial})
    return {'format': 'knxplain-crc-algorithm-conventions', 'version': 1,
        'polynomial': '1021', 'refin': False, 'refout': False, 'xorout': '0000',
        'direct_aug': {'init': '1d0f', 'extra_final_bits': 0, 'check': 'e5cc'},
        'serial_aug': {'init': 'ffff', 'extra_final_bits': 16, 'check': 'e5cc',
                       'update': 'shift_message_bits_into_low_end_then_polynomial_reduce'},
        'crc_hqx_ffff_with_appended_zero_bytes_is_not_serial_augmentation': True,
        'vectors': vectors, 'actual_input_prefix_proven': False,
        'pid27_input_binding_proven': False, 'selected_execution_crc': None,
        'execution_crc_changed': False}
