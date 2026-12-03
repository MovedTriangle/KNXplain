"""cemi_server schemas; concrete procedures are admitted in capabilities.py."""
from knxplain.devices.masks.cemi_server.definitions import DEFINITIONS

MANAGEMENT_MODEL = 'None'
DECLARED_MASKS = frozenset(definition.MASK for definition in DEFINITIONS)
READ_MASKS = DECLARED_MASKS
IMPLEMENTATION_STATUS = 'family_readers'
