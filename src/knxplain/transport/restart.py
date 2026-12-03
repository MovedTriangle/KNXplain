"""Offline Basic Restart bytes and evidence requirements, without a sender.

Application Layer v02.01.01 §3.4.2.2, Figures 39–41. This is separate from
RestartModel and from any real transport. It neither implements Master Reset
nor treats transport confirmation as proof of a completed restart/download.
"""
from knxplain.transport.apdu import APDUError


def encode_basic_restart() -> bytes:
    """Return APCI/data only, with TPCI cleared and no extra data."""
    return bytes.fromhex('0380')


def validate_basic_restart(raw: bytes) -> None:
    """Accept only the Basic Restart request, never reset/response variants."""
    if type(raw) is not bytes or raw != encode_basic_restart():
        raise APDUError('Expected exactly the Basic Restart request 0380')  # i18n-ok: technical


def basic_restart_contract() -> dict:
    """Return fresh report data, not an executable or satisfied completion plan."""
    return {
        'source': 'Application Layer v02.01.01 §3.4.2.2, Figures 39–41',
        'request_apci_data_hex': encode_basic_restart().hex(),
        'request_kind': 'basic_restart_only',
        'remote_application_response_expected': False,
        'transport_confirmation_is_completion_proof': False,
        'connection_may_break': True,
        'disconnect_indication_guaranteed': False,
        'master_reset_supported': False,
        'sender_implemented': True,
        'sender_scope': 'Gated UDP connected sender; tested with a loopback peer, no hardware authorization',
        'profile_completion_proven': False,
        'execution_authorized': False,
        'local_requirements_still_open': [
            'Profile-specific restart necessity, mode and timing',
            'Bounded reconnect and identity/load-state verification',
            'Fresh configuration readback against the intended image',
            'No automatic application replay after ambiguous delivery',
        ],
    }
