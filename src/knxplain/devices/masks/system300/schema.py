"""system300 schemas; concrete procedures are admitted in capabilities.py."""
from knxplain.devices.masks.system300.definitions import DEFINITIONS

MANAGEMENT_MODEL = 'PropertyBased'
DECLARED_MASKS = frozenset(definition.MASK for definition in DEFINITIONS)
READ_MASKS = DECLARED_MASKS
IMPLEMENTATION_STATUS = 'family_readers'
