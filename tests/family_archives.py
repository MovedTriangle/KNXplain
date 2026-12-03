"""Offline programming archives from the synthetic family products, and one local job run over them.

The product archive holds only the synthetic application program; the mask comes from the bundled mask files.
No hardware evidence and no bus access.
"""
import asyncio
import hashlib
import io
import json
import zipfile
from xml.etree import ElementTree as E

from knxplain.configuration.archive import package_image
from knxplain.configuration.image import build_image
from knxplain.configuration.reader import read_configuration
from family_products import M112_PROCEDURE, PROGRAM, Management, WirePeer, product, system7, system_b

M112_SEGMENTS = {'AT': (16384, 9), 'ZT': (16640, 9), 'OT': (16896, 39), 'S1': (4096, 1)}
LOAD_STATES = 46821  # 0xB6E5: ApplicationId (0700), then the load states 0xB6EA..0xB6ED

# Product procedure for the property tables of system_b(): the System B mask sequence without merges, error mapping,
# PEI program unload and the 17B0 zero-element PID 53 write; segment sizes are the serialized tables
# (count word + entries)
SYSTEM_B_PROCEDURE = """<LoadProcedures><LoadProcedure>
  <LdCtrlConnect/>
  <LdCtrlUnload LsmIdx="4"/><LdCtrlUnload LsmIdx="3"/><LdCtrlUnload LsmIdx="2"/>
  <LdCtrlUnload LsmIdx="1"/>
  <LdCtrlLoad LsmIdx="4"/>
  <LdCtrlLoad LsmIdx="3"/><LdCtrlRelSegment LsmIdx="3" Size="18" Mode="0" Fill="0"/>
  <LdCtrlLoad LsmIdx="1"/><LdCtrlRelSegment LsmIdx="1" Size="6" Mode="0" Fill="0"/>
  <LdCtrlLoad LsmIdx="2"/><LdCtrlRelSegment LsmIdx="2" Size="14" Mode="0" Fill="0"/>
  <LdCtrlWriteRelMem ObjIdx="3" Offset="0" Size="18" Verify="true"/>
  <LdCtrlWriteRelMem ObjIdx="2" Offset="0" Size="14" Verify="true"/>
  <LdCtrlWriteRelMem ObjIdx="1" Offset="0" Size="6" Verify="true"/>
  <LdCtrlWriteProp ObjIdx="4" PropId="13" Verify="true" InlineData="0000000000"/>
  <LdCtrlLoadCompleted LsmIdx="4"/><LdCtrlLoadCompleted LsmIdx="3"/><LdCtrlLoadCompleted LsmIdx="2"/>
  <LdCtrlLoadCompleted LsmIdx="1"/>
  <LdCtrlRestart/>
</LoadProcedure></LoadProcedures>"""


def m112(mask, com_objects=()):
    """System 7 product with its own load procedure; the peer answers memory and property load states."""
    _, peer = system7()
    peer.data.pop(46826), peer.data.pop(46828)
    peer.data[LOAD_STATES] = PROGRAM + b'\1\1\1\1'  # 0700 keeps its ApplicationId in memory at 0xB6E5
    peer.data[46840] = b'\x41\x00'  # 0700 GroupAssociationTablePtr
    peer.props.update({(1, 5): b'\1', (2, 5): b'\1', (3, 5): b'\1'})
    # 0705 reads object types, max APDU and both table pointers as properties
    peer.props.update({(0, 56): b'\0\x0f', (1, 1): b'\0\1', (2, 1): b'\0\2', (3, 1): b'\0\3', (1, 7): b'\x40\0'})
    app = product(mask, M112_SEGMENTS, extra_static=M112_PROCEDURE,
                  attributes='LoadProcedureStyle="ProductProcedure"', com_objects=com_objects)
    return app, peer


def ets_written(app, peer):
    """The synthetic peer holds arbitrary object descriptors. ETS writes the object table as the rebuild without
    changes does, so the peer gets those bytes (the real scope check requires that rebuild to equal the reading)."""
    sha256 = hashlib.sha256(product_bytes(app)).hexdigest()
    snapshot = asyncio.run(read_configuration(Management(WirePeer(app.mask_version, peer)), '1.1.1', app, sha256))
    image = build_image(app, snapshot, {}, address='1.1.1', product_sha256=sha256,
                        table_configuration={'links': snapshot['tables']['links'], 'flags': {}})
    address, _ = M112_SEGMENTS['OT']
    peer.data[address] = bytes.fromhex(next(s for s in image['segments'] if s['address'] == address)['data_hex'])
    return app, peer


def property_system_b(mask, procedure=SYSTEM_B_PROCEDURE):
    _, peer = system_b()
    attributes = 'LoadProcedureStyle="ProductProcedure"' if procedure else ''
    app = product(mask, {}, tables=False, property_parameter=True, extra_static=procedure, attributes=attributes)
    return app, peer


def product_bytes(app):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, 'w') as archive:
        archive.writestr(f'M-0001/{app.program.get("Id")}.xml', E.tostring(app.program))
    return buffer.getvalue()


def archive(app, peer, table_configuration=None):
    """Capture the peer, build the image (unchanged, or with the table configuration) and package it as offline
    programming archive."""
    raw = product_bytes(app)
    sha256 = hashlib.sha256(raw).hexdigest()
    snapshot = asyncio.run(read_configuration(Management(WirePeer(app.mask_version, peer)), '1.1.1', app, sha256))
    image = build_image(app, snapshot, {}, address='1.1.1', product_sha256=sha256,
                        table_configuration=table_configuration)
    return package_image(image, raw, json.dumps(snapshot).encode())


def offline_run(raw):
    """Reading before, execution and reading after through the job dispatch and the offline backend; returns the
    context, the report and the fresh snapshot after the run."""
    from knxplain.programming.job import check_snapshot, context_for
    from knxplain.programming.offline import OfflineProgrammingBackend
    context = context_for(raw, {}, '', simulated=True)
    backend = OfflineProgrammingBackend(context)
    check_snapshot(context, asyncio.run(backend.acquire(context)), desired=False)
    report = asyncio.run(backend.execute(context, lambda audit: None))
    assert report['success'], report.get('error')
    fresh = asyncio.run(backend.acquire(context))
    check_snapshot(context, fresh, desired=True)
    return context, report, fresh


def offline_job(raw):
    return offline_run(raw)[:2]
