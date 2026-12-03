"""system2 schemas; concrete procedures are admitted in capabilities.py."""
from knxplain.devices.masks.system2.definitions import DEFINITIONS

MANAGEMENT_MODEL = 'Bcu2'
DECLARED_MASKS = frozenset(definition.MASK for definition in DEFINITIONS)
READ_MASKS = DECLARED_MASKS
IMPLEMENTATION_STATUS = 'family_readers'
