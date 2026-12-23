"""Test ids that mutmut can select again.

mutmut 3 stores the node id of each test and later runs it by that id. An id with brackets, backslashes or
non-ASCII characters (pytest escapes them with backslashes) is cut wrongly, and the stats run stops with
"not found". `safe_id` writes the repr of a value with only plain ASCII characters.
"""


def safe_id(value):
    text = repr(value)
    if ' at 0x' in text:
        # A repr with a memory address differs in each pytest-xdist worker, so the workers collect other ids.
        text = type(value).__name__
    text = text.encode('ascii', 'backslashreplace').decode('ascii')
    return text.replace('\\', '/').replace('[', '(').replace(']', ')')
