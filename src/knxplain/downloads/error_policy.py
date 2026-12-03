"""Only positively classified control errors can be mapped or ignored.

Timeout, disconnect, malformed replies and zero-element property responses do
not establish ResourceNotFound and never become an ignorable write failure.
"""
from contextlib import asynccontextmanager
from knxplain.transport.apdu import check


class ControlError(ValueError):
    def __init__(self, cause, message, *, code=None, control_filter=None):
        check(cause in {'ResourceNotFound', 'CompareMismatch'}, 'Unknown control error cause')
        self.cause, self.code, self.control_filter = cause, code, control_filter
        super().__init__(message)


def compare(condition, message):
    if not condition:
        raise ControlError('CompareMismatch', message)


def mapping(attributes):
    from knxplain.downloads.plan import _number
    check(set(attributes) <= {'LdCtrlFilter','OriginalError','MappedError','AppliesTo'}, 'Unknown MapError field')
    return (
        _number(attributes, 'LdCtrlFilter', maximum=255),
        _number(attributes, 'OriginalError'),
        _number(attributes, 'MappedError'),
    )


@asynccontextmanager
async def operation_scope(engine, op):
    try:
        yield
    except ControlError as error:
        # Even a typed error cannot turn an attempted mutation into a safe skip.
        if op['operation'] not in {'LdCtrlCompareProp','LdCtrlCompareMem','LdCtrlCompareRelMem',
                                    'LdCtrlLoadImageProp','LdCtrlLoadImageMem','LdCtrlLoadImageRelMem'}:
            raise
        if error.code is not None and error.control_filter is not None:
            for filt, original, mapped in engine.error_maps:
                if filt in {0,error.control_filter} and original == error.code:
                    error.code = mapped
                    break
        handlers = [h for h in op.get('error_policy',[]) if h['Cause']==error.cause]
        if len(handlers) == 1 and handlers[0].get('Ignore','false') == 'true':
            engine.report.setdefault('ignored_control_errors',[]).append({'operation_index':engine.index,
                'cause':error.cause,'code':error.code,'message':str(error)})
            return
        raise
