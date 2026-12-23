"""Product fixups write the two-octet address of a mask entry into a code segment, with an audit record."""
import copy
import hashlib
from xml.etree import ElementTree

import pytest

from configuration.conftest import NS, SEGMENT, make_app
from knxplain.configuration.fixups import apply_fixups
from knxplain.transport.apdu import APDUError


def fixups(*rows):
    """Fixup XML from (function, segment, offsets) rows."""
    body = ''.join(f'<Fixup FunctionRef="{function}" CodeSegment="{segment}">'
                   + ''.join(f'<Offset>{offset}</Offset>' for offset in offsets) + '</Fixup>'
                   for function, segment, offsets in rows)
    return f'<Fixups>{body}</Fixups>'


def mask(*entries):
    """Mask definition with MaskEntry elements from (name, address text) rows; a row may give raw attributes."""
    body = ''.join(f'<MaskEntry {address}/>' if name is None else f'<MaskEntry Name="{name}" Address="{address}"/>'
                   for name, address in entries)
    return ElementTree.fromstring(f'<MaskVersion xmlns="{NS}">{body}</MaskVersion>')


def application(*rows, entries=(('UserRam', '0x1234'), ('Eeprom', '4660'))):
    app = make_app(static=fixups(*rows))
    app.mask_definition = mask(*entries)
    return app


def code(data='00000000aabb', **extra):
    raw = bytes.fromhex(data)
    return [{'id': SEGMENT, 'data_hex': data, 'sha256': hashlib.sha256(raw).hexdigest(), **extra},
            {'id': 'other', 'data_hex': '00'}]


class TestApplyFixups:
    def test_the_mask_entry_address_is_written_at_each_offset(self):
        result, _ = apply_fixups(application(('UserRam', SEGMENT, (0, 4))), code())

        assert result[0]['data_hex'] == '12340000' '1234'
        assert result[0]['sha256'] == hashlib.sha256(bytes.fromhex('123400001234')).hexdigest()

    def test_each_written_offset_is_recorded_with_the_bytes_before(self):
        _, records = apply_fixups(application(('UserRam', SEGMENT, (3,))), code())

        assert records == [{'segment': SEGMENT, 'offset': 3, 'before_hex': '00aa', 'data_hex': '1234',
                            'entry': 'UserRam', 'source': 'product_fixup_and_mask_entry'}]

    @pytest.mark.parametrize('address', ['4660', '04660'])
    def test_a_decimal_mask_address_is_read_as_decimal(self, address):
        app = application(('Eeprom', SEGMENT, (0,)), entries=(('Eeprom', address),))

        assert apply_fixups(app, code())[0][0]['data_hex'].startswith('1234')

    def test_a_mask_entry_without_name_is_found_by_its_id(self):
        app = application(('MaskId', SEGMENT, (0,)), entries=((None, 'Id="MaskId" Address="0x0102"'),))

        assert apply_fixups(app, code())[0][0]['data_hex'].startswith('0102')

    @pytest.mark.parametrize(('address', 'data'), [('0', '0000'), ('0xFFFF', 'ffff')])
    def test_the_whole_two_octet_range_is_accepted(self, address, data):
        app = application(('Entry', SEGMENT, (0,)), entries=(('Entry', address),))

        assert apply_fixups(app, code())[0][0]['data_hex'].startswith(data)

    def test_a_mask_entry_without_address_is_refused(self):
        app = application(('Entry', SEGMENT, (0,)), entries=((None, 'Name="Entry"'),))

        with pytest.raises(APDUError):
            apply_fixups(app, code())

    def test_overlapping_fixups_that_agree_on_the_shared_byte_are_accepted(self):
        app = application(('UserRam', SEGMENT, (0,)), ('Next', SEGMENT, (1,)),
                          entries=(('UserRam', '0x1234'), ('Next', '0x3456')))

        assert apply_fixups(app, code())[0][0]['data_hex'].startswith('123456')

    def test_4096_offsets_are_accepted(self):
        app = application(('UserRam', SEGMENT, (0,) * 4096))

        assert len(apply_fixups(app, code())[1]) == 4096

    def test_an_empty_offset_is_refused(self):
        app = make_app(static=f'<Fixups><Fixup FunctionRef="UserRam" CodeSegment="{SEGMENT}"><Offset/></Fixup>'
                              '</Fixups>')
        app.mask_definition = mask(('UserRam', '0x1234'))

        with pytest.raises(APDUError):
            apply_fixups(app, code())

    def test_the_write_mask_opens_the_written_bytes(self):
        result, _ = apply_fixups(application(('UserRam', SEGMENT, (2,))), code(write_mask_hex='ff0000ff0000'))

        assert result[0]['write_mask_hex'] == 'ff00ffff0000'

    def test_a_segment_without_write_mask_gets_none(self):
        result, _ = apply_fixups(application(('UserRam', SEGMENT, (2,))), code())

        assert 'write_mask_hex' not in result[0]

    def test_the_input_segments_stay_unchanged(self):
        segments = code()
        before = copy.deepcopy(segments)

        apply_fixups(application(('UserRam', SEGMENT, (0,))), segments)

        assert segments == before

    def test_without_fixups_the_segments_are_copied_unchanged(self):
        segments = code()

        result, records = apply_fixups(make_app(), segments)

        assert (result, records) == (segments, []) and result is not segments

    def test_two_fixups_may_write_the_same_bytes(self):
        app = application(('UserRam', SEGMENT, (0,)), ('UserRam', SEGMENT, (0,)))

        assert apply_fixups(app, code())[0][0]['data_hex'].startswith('1234')

    def test_the_last_offset_that_fits_two_bytes_is_accepted(self):
        result, _ = apply_fixups(application(('UserRam', SEGMENT, (4,))), code())

        assert result[0]['data_hex'].endswith('1234')

    @pytest.mark.parametrize(('rows', 'entries'), [
        ((('Missing', SEGMENT, (0,)),), (('UserRam', '0x1234'),)),
        ((('UserRam', 'unknown', (0,)),), (('UserRam', '0x1234'),)),
        ((('UserRam', SEGMENT, ()),), (('UserRam', '0x1234'),)),
        ((('UserRam', SEGMENT, (5,)),), (('UserRam', '0x1234'),)),
        ((('UserRam', SEGMENT, (-1,)),), (('UserRam', '0x1234'),)),
        ((('UserRam', SEGMENT, (0,)), ('Eeprom', SEGMENT, (1,))), (('UserRam', '0x1234'), ('Eeprom', '0x5678'))),
        ((('UserRam', SEGMENT, (0,)),), (('UserRam', '0x1234'), ('UserRam', '0x1234'))),
        ((('UserRam', SEGMENT, (0,)),), (('UserRam', '0x10000'),)),
        ((('UserRam', SEGMENT, (0,)),), (('UserRam', '-1'),)),
    ])
    def test_an_unsound_fixup_is_refused(self, rows, entries):
        with pytest.raises(APDUError):
            apply_fixups(application(*rows, entries=entries), code())

    def test_more_than_4096_offsets_are_refused(self):
        app = application(('UserRam', SEGMENT, (0,) * 4097))

        with pytest.raises(APDUError):
            apply_fixups(app, code())

    def test_a_segment_id_that_appears_twice_is_refused(self):
        with pytest.raises(APDUError):
            apply_fixups(application(('UserRam', SEGMENT, (0,))), code() + code())

    def test_without_a_mask_no_entry_is_available(self):
        app = application(('UserRam', SEGMENT, (0,)))
        app.mask_definition = None

        with pytest.raises(APDUError):
            apply_fixups(app, code())
