"""The negative answer of a KNX property value read (nr_of_elem 0), as xknx reports it."""
from xknx.exceptions import ManagementConnectionError

# xknx raises a plain ManagementConnectionError with this text; timeouts and refusals are subclasses or other texts
NEGATIVE_VALUE_ANSWER = "returned nr_of_elem=0"


def is_negative_answer(error) -> bool:
    return type(error) is ManagementConnectionError and NEGATIVE_VALUE_ANSWER in str(error)
