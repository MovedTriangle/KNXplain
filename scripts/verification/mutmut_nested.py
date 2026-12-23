"""Starts mutmut so that it also mutates decorated functions inside functions. run_mutmut.sh calls this file.

mutmut skips each decorated function, because a second copy of a module-level route would register it twice. The web
routes are nested in `register(app, web)`: only `register` is copied, and only one copy runs. Without this change
the bodies of nearly all routes get no mutant.
"""
import sys

import libcst as cst
from mutmut.__main__ import cli
from mutmut.mutation import file_mutation

_skip = file_mutation.MutationVisitor._skip_node_and_children


def _skip_except_nested(self, node):
    if (isinstance(node, cst.FunctionDef) and node.decorators
            and node.name.value not in file_mutation.NEVER_MUTATE_FUNCTION_NAMES):
        outer = self.get_metadata(file_mutation.OuterFunctionProvider, node, None)
        if isinstance(outer, cst.FunctionDef) and outer is not node:
            return False  # the decorators themselves stay unchanged: mutmut skips each cst.Decorator
    return _skip(self, node)


file_mutation.MutationVisitor._skip_node_and_children = _skip_except_nested

if __name__ == '__main__':
    sys.exit(cli())
