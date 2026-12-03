"""A5 Step 2a: KNXnet/IP frames with timestamps, so the next gateway disconnect leaves a record."""
import logging
import re

from knxplain.transport.frame_log import enable_frame_log


def test_xknx_frames_land_in_the_file_with_millisecond_timestamps(tmp_path):
    path = tmp_path / 'frames.log'
    handler = enable_frame_log(path)
    try:
        logging.getLogger('xknx.knx').debug('Received from 10.10.1.61:3671: DISCONNECT_REQUEST')
        logging.getLogger('xknx.log').warning('Received DisconnectRequest from tunnelling server.')
    finally:
        logging.getLogger('xknx').removeHandler(handler)
    lines = path.read_text().splitlines()
    assert len(lines) == 2
    assert re.match(r'^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3} xknx\.knx DEBUG Received from', lines[0])
    assert 'DisconnectRequest' in lines[1]


def test_other_loggers_stay_out_of_the_frame_file(tmp_path):
    path = tmp_path / 'frames.log'
    handler = enable_frame_log(path)
    try:
        logging.getLogger('uvicorn').warning('not a frame')
    finally:
        logging.getLogger('xknx').removeHandler(handler)
    assert path.read_text() == ''
