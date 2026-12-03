"""Independent byte scripts plus synthetic end-to-end transport regressions."""
from fixture_data import current_archive_path
import asyncio
from pathlib import Path

import pytest

from knxplain.transport import cemi as c
from knxplain.transport.apdu import APDUCapacity, APDUError
from knxplain.simulation.transport import Envelope, ScriptedCemiLink, SimulatedCemiLink, TransportFault
from knxplain.simulation.adapter.management import ConnectedManagementAdapter, simulate_transport_archive
from knxplain.simulation.download import SimulatedSystemBDevice
from knxplain.downloads.candidate import archive_input
from knxplain.downloads.engine import DownloadWorkflow

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE=current_archive_path('1.1.7')
CONNECT=bytes.fromhex('1100b06000f011070080')
CONNECT_CON=bytes.fromhex('2e00b06000f011070080')
DESCRIPTION=bytes.fromhex('1100b06000f011070443d8000e00')
DESCRIPTION_CON=bytes.fromhex('2e00b06000f011070443d8000e00')
PEER_ACK=bytes.fromhex('2900b060110700f000c2')
DESCRIPTION_REPLY=bytes.fromhex('2900b060110700f00843d9000e01b30001ff')
CLIENT_ACK=bytes.fromhex('1100b06000f0110700c2')
CLIENT_ACK_CON=bytes.fromhex('2e00b06000f0110700c2')
DISCONNECT=bytes.fromhex('1100b06000f011070081')
DISCONNECT_CON=bytes.fromhex('2e00b06000f011070081')


def run(**kwargs):
    return asyncio.run(simulate_transport_archive(ARCHIVE.read_bytes(),**kwargs))


def script(replies=None, ack_con=None):
    return ScriptedCemiLink([
        (CONNECT,[CONNECT_CON]),
        (DESCRIPTION,replies if replies is not None else [DESCRIPTION_CON,PEER_ACK,DESCRIPTION_REPLY]),
        (CLIENT_ACK,[CLIENT_ACK_CON] if ack_con is None else ack_con),
        (DISCONNECT,[DISCONNECT_CON]),
    ])


def test_fixed_cemi_control_and_property_vectors():
    assert c.Frame(c.REQ,0xf0,0x1107,b'\x80').encode()==CONNECT
    assert c.Frame(c.REQ,0xf0,0x1107,c.connected(bytes.fromhex('03d8000e00'),0)).encode()==DESCRIPTION
    for raw in (CONNECT,CONNECT_CON,DESCRIPTION,DESCRIPTION_CON,PEER_ACK,DESCRIPTION_REPLY,CLIENT_ACK,DISCONNECT):
        assert c.Frame.decode(raw).encode()==raw
    assert c.data(c.Frame.decode(DESCRIPTION_REPLY).tpdu)==(0,bytes.fromhex('03d9000e01b30001ff'))


def test_cemi_vectors_match_independent_xknx_parser_and_serializer():
    from xknx.cemi import CEMIFrame
    for raw in (CONNECT,CONNECT_CON,DESCRIPTION,PEER_ACK,DESCRIPTION_REPLY,CLIENT_ACK,DISCONNECT):
        assert CEMIFrame.from_knx(raw).to_knx()==raw
    from xknx.telegram import IndividualAddress, apci, Telegram
    from xknx.telegram.tpci import TDataConnected
    from xknx.cemi import CEMILData, CEMIMessageCode
    telegram=Telegram(source_address=IndividualAddress('0.0.240'),destination_address=IndividualAddress('1.1.7'),
        tpci=TDataConnected(sequence_number=15),payload=apci.MemoryWrite(address=0x1234,data=b'x'*20))
    expected=CEMIFrame(code=CEMIMessageCode.L_DATA_REQ,data=CEMILData.init_from_telegram(telegram)).to_knx()
    own=c.Frame(c.REQ,0xf0,0x1107,c.connected(bytes.fromhex('02941234')+b'x'*20,15)).encode()
    assert own==expected and own[2]&0x80==0


@pytest.mark.parametrize('order', ['normal','response_first','duplicate'])
def test_scripted_response_and_transport_ack_are_correlated_separately(order):
    replies=[DESCRIPTION_CON,PEER_ACK,DESCRIPTION_REPLY]
    ack_script=[(CLIENT_ACK,[CLIENT_ACK_CON])]
    if order=='response_first': replies=[DESCRIPTION_CON,DESCRIPTION_REPLY,PEER_ACK]
    if order=='duplicate':
        replies += [DESCRIPTION_REPLY]
        ack_script *= 2
    link=ScriptedCemiLink([(CONNECT,[CONNECT_CON]),(DESCRIPTION,replies),*ack_script,(DISCONNECT,[DISCONNECT_CON])])
    adapter=ConnectedManagementAdapter(link)
    async def scenario():
        await adapter.exchange({'service':'Connect'})
        result=await adapter.exchange({'service':'Description','object_index':0,'property_id':14})
        assert result['data']==bytes.fromhex('000e01b30001ff')
        assert adapter.tx_sequence==1 and adapter.rx_sequence==1
        await adapter.exchange({'service':'Disconnect'})
        adapter.close()
    asyncio.run(scenario())
    assert not link.steps and link.inbound.empty() and link.closed


@pytest.mark.parametrize('replies', [
    pytest.param([DESCRIPTION_CON,DESCRIPTION_REPLY], id='missing_ack'),
    pytest.param([DESCRIPTION_CON,PEER_ACK[:-1]+b'\xc6',DESCRIPTION_REPLY], id='wrong_ack'),
    pytest.param([DESCRIPTION_CON,PEER_ACK[:-1]+b'\xc3',DESCRIPTION_REPLY], id='negative_ack'),
    pytest.param([DESCRIPTION_CON,PEER_ACK,DESCRIPTION_REPLY[:5]+b'\x08'+DESCRIPTION_REPLY[6:]], id='wrong_source'),
    pytest.param([DESCRIPTION_CON,PEER_ACK,DESCRIPTION_REPLY[:7]+b'\xf1'+DESCRIPTION_REPLY[8:]], id='wrong_target'),
    pytest.param([DESCRIPTION_CON,PEER_ACK,DESCRIPTION_REPLY[:9]+b'\x47'+DESCRIPTION_REPLY[10:]], id='wrong_sequence'),
    pytest.param([DESCRIPTION_CON,PEER_ACK,DESCRIPTION_REPLY[:9]+b'\x40\x00'+DESCRIPTION_REPLY[11:]], id='wrong_apci'),
    pytest.param([DESCRIPTION_CON,PEER_ACK,Envelope(0,DESCRIPTION_REPLY)], id='wrong_epoch'),
    pytest.param([DESCRIPTION_CON[:2]+b'\xb1'+DESCRIPTION_CON[3:],PEER_ACK,DESCRIPTION_REPLY], id='negative_confirmation'),
    pytest.param([DESCRIPTION_CON,PEER_ACK,DESCRIPTION_REPLY[:-1]], id='truncated'),
    pytest.param([DESCRIPTION_CON,PEER_ACK,DESCRIPTION_REPLY+b'\x00'], id='trailing'),
    pytest.param([DESCRIPTION_CON,PEER_ACK,DESCRIPTION_REPLY[:3]+b'\xe0'+DESCRIPTION_REPLY[4:]], id='group'),
    pytest.param([DESCRIPTION_CON,PEER_ACK,DESCRIPTION_REPLY[:2]+b'\xf0'+DESCRIPTION_REPLY[3:]], id='reserved')])
def test_independent_bad_byte_scripts_never_succeed_or_replay_request(replies):
    link=script(replies)
    adapter=ConnectedManagementAdapter(link,timeout=.01)
    async def scenario():
        await adapter.exchange({'service':'Connect'})
        with pytest.raises((APDUError,TimeoutError)):
            await adapter.exchange({'service':'Description','object_index':0,'property_id':14})
        assert adapter.failed
        with pytest.raises(APDUError,match='cannot continue'):
            await adapter.exchange({'service':'Description','object_index':0,'property_id':14})
        adapter.close()
    asyncio.run(scenario())
    sent=[t['cemi_hex'] for t in link.trace if t['direction']=='out']
    assert sent.count(DESCRIPTION.hex())==1 and link.closed


def test_send_confirmation_and_ack_do_not_replace_application_reply():
    link=script([DESCRIPTION_CON,PEER_ACK])
    adapter=ConnectedManagementAdapter(link,timeout=.005)
    async def scenario():
        await adapter.exchange({'service':'Connect'})
        with pytest.raises(TimeoutError): await adapter.exchange({'service':'Description','object_index':0,'property_id':14})
        adapter.close()
    asyncio.run(scenario())


def test_client_response_ack_confirmation_is_required():
    link=script(ack_con=[])
    adapter=ConnectedManagementAdapter(link,timeout=.005)
    async def scenario():
        await adapter.exchange({'service':'Connect'})
        with pytest.raises(TimeoutError): await adapter.exchange({'service':'Description','object_index':0,'property_id':14})
        adapter.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('verify', [False,True])
@pytest.mark.parametrize('capacity', [APDUCapacity(),APDUCapacity(255,255)])
def test_complete_download_uses_shared_workflow_and_raw_cemi(verify,capacity):
    report=run(memory_verify_mode=verify,capacity=capacity)
    assert report['success'],report['error']
    assert report['completed_operations']==list(range(39)) and report['bytes_verified']==295
    assert report['channel_closed'] and report['simulation_only']
    assert not report['written'] and not report['download_ready'] and not report['restore_ready'] and not report['spec_conformant']
    assert report['synthetic_actions']==['RestartModel (out of band; no restart APDU)']
    assert {t['epoch'] for t in report['transport_trace']}=={1,2}
    assert all(c.Frame.decode(bytes.fromhex(t['cemi_hex'])).code in {c.REQ,c.IND,c.CON} for t in report['transport_trace'])
    assert all(t['service'] not in {'Restart','Identity','Connect'} or 'apdu' not in t for t in report['trace'])


def test_runtime_permutation_is_used_for_transport_identity_and_allocation():
    mapping={1:5,2:4,3:3,4:2,5:1}
    report=run(object_indices=mapping)
    assert report['success'],report['error']
    assert all(r['mapping']==mapping for r in report['runtime_objects'])


def test_default_transport_run_uses_device_generated_mcb_stamps():
    report = run()
    assert report['success'], report['error']
    assert len(report['device_mcb_stamps']) == 4
    assert all(len(bytes.fromhex(r['wire_data_hex'])) == 8 for r in report['mcb_recipe_preparations'])
    assert report['channel_closed'] and not report['written']


@pytest.mark.parametrize('kind', ['drop_ack','drop_response','wrong_ack','nak','wrong_source','wrong_destination',
    'wrong_sequence','wrong_apci','wrong_epoch','negative_confirmation','disconnect','truncated'])
def test_transport_failure_after_apply_stops_without_repeating_write(kind):
    # RCoV has a response, so both ACK and APDU fault phases are exercised.
    report=run(memory_verify_mode=True,faults=[TransportFault('UserMemoryWrite',kind)],timeout=.01)
    assert not report['success'] and report['error'],report
    assert report['mutation_attempted'] and report['state_uncertain'] and report['channel_closed']
    assert sum(t['service']=='UserMemoryWrite' for t in report['trace'])==1
    assert not report['synthetic_actions']
    error=next(i for i,t in enumerate(report['trace']) if 'error' in t)
    assert all(t['service']=='Disconnect' for t in report['trace'][error+1:])


@pytest.mark.parametrize('kind', ['duplicate','response_before_ack'])
def test_benign_transport_reordering_and_duplicate_never_repeat_model_write(kind):
    baseline=run(memory_verify_mode=True)
    report=run(memory_verify_mode=True,faults=[TransportFault('UserMemoryWrite',kind)])
    assert report['success'],report['error']
    assert report['bytes_verified']==295
    assert [t['data'] for t in report['trace'] if t['service']=='UserMemoryWrite']==[t['data'] for t in baseline['trace'] if t['service']=='UserMemoryWrite']


def test_cancellation_cleans_session_and_propagates():
    async def scenario():
        image,contract=archive_input(ARCHIVE.read_bytes())
        device=SimulatedSystemBDevice(memory_verify_mode=True)
        link=SimulatedCemiLink(device,faults=[TransportFault('UserMemoryWrite','drop_ack')])
        adapter=ConnectedManagementAdapter(link,memory_verify_mode=True,timeout=1)
        engine=DownloadWorkflow(image,adapter,1,contract=contract,memory_verify_mode=True)
        task=asyncio.create_task(engine.run())
        async with asyncio.timeout(2):
            while not link.counts.get('UserMemoryWrite'): await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError): await task
        assert link.closed and not device.connected and engine.report['state_uncertain']
        assert link.counts['UserMemoryWrite']==1
    asyncio.run(scenario())


def test_nonlocal_adapter_gate_remains_strict():
    with pytest.raises(APDUError,match='offline'): ConnectedManagementAdapter(object())


def test_unused_or_inapplicable_fault_cannot_claim_success():
    report=run(faults=[TransportFault('UserMemoryWrite','drop_ack',999)])
    assert not report['success'] and 'not exercised' in report['error']['message']
    report=run(faults=[TransportFault('UserMemoryWrite','wrong_apci')])
    assert not report['success'] and 'requires an application response' in report['error']['message']


def test_original_request_confirmation_cannot_be_replaced_by_remote_ack_and_response():
    link=script([PEER_ACK,DESCRIPTION_REPLY])
    adapter=ConnectedManagementAdapter(link,timeout=.005)
    async def scenario():
        await adapter.exchange({'service':'Connect'})
        with pytest.raises(TimeoutError): await adapter.exchange({'service':'Description','object_index':0,'property_id':14})
        adapter.close()
    asyncio.run(scenario())


def test_unexpected_response_to_unconfirmed_memory_write_is_rejected_before_readback():
    request=bytes.fromhex('1100b06000f011070442811234ab')
    confirmation=bytes.fromhex('2e00b06000f011070442811234ab')
    unexpected=bytes.fromhex('2900b060110700f00442411234ab')
    link=ScriptedCemiLink([(CONNECT,[CONNECT_CON]),(request,[confirmation,PEER_ACK,unexpected])])
    adapter=ConnectedManagementAdapter(link,timeout=.01)
    async def scenario():
        await adapter.exchange({'service':'Connect'})
        with pytest.raises(APDUError,match='Unexpected application response'):
            await adapter.exchange({'service':'MemoryWrite','address':0x1234,'count':1,'data':b'\xab'})
        adapter.close()
    asyncio.run(scenario())


def test_sequence_wrap_and_reconnect_reset_are_visible_in_raw_frames():
    report=run()
    sequences={1:[],2:[]}
    for event in report['transport_trace']:
        frame=c.Frame.decode(bytes.fromhex(event['cemi_hex']))
        if event['direction']=='out' and len(frame.tpdu)>1:
            sequences[event['epoch']].append(c.data(frame.tpdu)[0])
    for values in sequences.values():
        assert len(values)>16 and values==[i%16 for i in range(len(values))]


def test_frame_budget_prevents_unbounded_processing():
    link=script()
    adapter=ConnectedManagementAdapter(link,max_frames=2)
    async def scenario():
        await adapter.exchange({'service':'Connect'})
        with pytest.raises(APDUError,match='frame budget'):
            await adapter.exchange({'service':'Description','object_index':0,'property_id':14})
        adapter.close()
    asyncio.run(scenario())


def test_disconnect_after_final_loadcompleted_is_not_success():
    report=run(faults=[TransportFault('LoadEvent','disconnect',19)])
    assert not report['success'] and report['state_uncertain'] and report['channel_closed']
    assert not report['synthetic_actions'] and not report['restore_ready']


def test_lost_cleanup_confirmation_prevents_success():
    # First Disconnect belongs to the synthetic model completion. The second
    # is final cleanup; even a fully read-back image cannot hide its failure.
    report=run(faults=[TransportFault('Disconnect','negative_confirmation',2)])
    assert not report['success'] and report['cleanup_error'] and report['state_uncertain']
    assert report['channel_closed']


def connected_cli_command():
    import sys
    return [sys.executable,str(ROOT / 'scripts/simulation/simulate_connected_download.py'),str(ARCHIVE)]


def test_connected_cli_prints_a_successful_report_by_default():
    import json
    import subprocess
    default=subprocess.run(connected_cli_command(),capture_output=True,text=True)
    assert default.returncode == 0 and json.loads(default.stdout)['success']


def test_connected_cli_writes_the_report_to_the_output_file(tmp_path):
    import json
    import subprocess
    command=connected_cli_command()
    output=tmp_path/'connected.json'
    enabled=subprocess.run(command+['--output',str(output)],capture_output=True,text=True)
    assert enabled.returncode==0,enabled.stderr
    report=json.loads(output.read_text())
    assert report['success'] and report['transport_trace'] and not report['written']


def test_connected_cli_rejects_obsolete_exception_flag():
    import subprocess
    import sys
    result = subprocess.run([sys.executable, str(ROOT / 'scripts/simulation/simulate_connected_download.py'), str(ARCHIVE),
                             '--allow-model-exceptions'], capture_output=True, text=True)
    assert result.returncode == 2 and 'unrecognized arguments' in result.stderr
