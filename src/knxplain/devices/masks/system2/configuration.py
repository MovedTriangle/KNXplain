"""BCU2 LSM capture; no blind fallback to simple management."""
from knxplain.configuration.errors import ConfigurationReadError
from knxplain.i18n import t

STATE_RESOURCE = 'ApplicationLoadStatus'
MANAGEMENT_STYLE = 'lsm'
PARAMETER_KINDS = frozenset({'absolute', 'relative', 'property'})
OBJECT_RESOLUTION = 'object_type'


def accepts_state(raw):
    return raw == b'\1'


async def verify_live(access, profile):
    """Simple management keeps its tables behind the legacy pointers and has no load state machine that proves a
    loaded application."""
    from knxplain.devices.masks.system2.reader import management_style
    if await management_style(access, profile) != MANAGEMENT_STYLE:
        raise ConfigurationReadError(
            t(
                "BCU2 capture needs LSM management (ManagementStyle). Simple management has no proof of the load "
                "state and is refused."
            )
        )
