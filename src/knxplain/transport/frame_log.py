"""Optional record of all xknx logging (KNXnet/IP frames included) with timestamps, A5 Step 2a.

The gateway 10.10.1.61 dropped our tunnel during real jobs on 24 Nov 2026 without a record of the frames before.
With KNXPLAIN_FRAME_LOG set, the next disconnect leaves one. Only xknx loggers write to the file.
"""
import logging
from pathlib import Path

FORMAT = '%(asctime)s.%(msecs)03d %(name)s %(levelname)s %(message)s'


def enable_frame_log(path) -> logging.Handler:
    handler = logging.FileHandler(Path(path), encoding='utf-8')
    handler.setLevel(logging.DEBUG)
    handler.setFormatter(logging.Formatter(FORMAT, '%Y-%m-%d %H:%M:%S'))
    xknx = logging.getLogger('xknx')
    xknx.setLevel(logging.DEBUG)
    xknx.addHandler(handler)
    return handler
