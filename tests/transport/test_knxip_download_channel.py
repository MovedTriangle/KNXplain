from fixture_data import current_archive
import asyncio
from pathlib import Path

import pytest
from knxplain.transport.download_channel import KnxIpDownloadChannel, packet
from knxplain.transport.cemi import Frame, IND, CON, ACK, control, data
from knxplain.simulation.download import SimulatedSystemBDevice
from knxplain.simulation.transport import SimulatedCemiLink
from knxplain.transport.adapter.management import PreparedRealManagementAdapter
from knxplain.programming.release_gate import ReleaseBlocked

RAW=current_archive('1.1.7')

pytestmark = pytest.mark.integration



class Gateway(asyncio.DatagramProtocol):
    def __init__(self,*,drop_ack=False,assigned=240,duplicate=False,unrelated=False,additional=False,drop_ack_after_apply=False):
        self.link=SimulatedCemiLink(SimulatedSystemBDevice())
        self.sequence=0
        self.requests=[]
        self.drop_ack,self.assigned,self.duplicate=drop_ack,assigned,duplicate
        self.unrelated,self.additional=unrelated,additional
        self.drop_ack_after_apply=drop_ack_after_apply
        self.tasks=set()
        self.done={service:asyncio.Event() for service in (0x0205,0x0207,0x0209,0x0420)}
    def connection_made(self,transport):self.transport=transport
    def datagram_received(self,raw,peer):
        task=asyncio.create_task(self.handle(raw,peer))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
    async def handle(self,raw,peer):
        service=int.from_bytes(raw[2:4],'big')
        try:await self.respond(raw,peer)
        finally:self.done[service].set()
    async def respond(self,raw,peer):
        service=int.from_bytes(raw[2:4],'big');body=raw[6:]
        self.requests.append((service,body))
        if service==0x0205:
            self.transport.sendto(packet(0x0206,bytes([7,0])+bytes.fromhex('08010000000000000404')+self.assigned.to_bytes(2,'big')),peer)
        elif service==0x0207:self.transport.sendto(packet(0x0208,b'\x07\0'),peer)
        elif service==0x0209:self.transport.sendto(packet(0x020a,b'\x07\0'),peer)
        elif service==0x0420:
            if self.drop_ack:return
            if not self.drop_ack_after_apply:self.transport.sendto(packet(0x0421,body[:3]+b'\0'),peer)
            if self.unrelated:
                group=bytearray(Frame(IND,0x1102,0x901,b'\0\x80').encode())
                group[3]|=0x80
                self.transport.sendto(packet(0x0420,bytes([4,7,self.sequence,0])+bytes(group)),peer)
                self.sequence=(self.sequence+1)&255
            frame=Frame.decode(body[4:])
            if len(frame.tpdu)>1 and data(frame.tpdu)[1]==bytes.fromhex('0380'):
                sequence,_=data(frame.tpdu)
                responses=[Frame(CON,frame.source,frame.destination,frame.tpdu).encode(),
                    Frame(IND,frame.destination,frame.source,control(ACK,sequence)).encode()]
                self.link.device.close_connection()
                for raw in responses:
                    self.transport.sendto(packet(0x0420,bytes([4,7,self.sequence,0])+raw),peer)
                    self.sequence=(self.sequence+1)&255
                return
            await self.link.send(body[4:],1)
            while not self.link.inbound.empty():
                envelope=self.link.inbound.get_nowait()
                cemi=envelope.raw
                if self.additional:cemi=bytes([cemi[0],2,1,0])+cemi[2:]
                response=packet(0x0420,bytes([4,7,self.sequence,0])+cemi)
                self.transport.sendto(response,peer)
                if self.duplicate:self.transport.sendto(response,peer)
                self.sequence=(self.sequence+1)&255


async def local_gateway(**kw):
    loop=asyncio.get_running_loop()
    transport,gateway=await loop.create_datagram_endpoint(lambda:Gateway(**kw),local_addr=('127.0.0.1',0))
    return transport,gateway


async def handled(gateway,service):
    await asyncio.wait_for(gateway.done[service].wait(),5)


async def until(predicate):
    for _ in range(5000):
        if predicate():return
        await asyncio.sleep(.001)
    raise TimeoutError('Bedingung nicht erreicht')


def grant(monkeypatch,port):
    proof={'address':'1.1.7','transport_binding':{'local_address':'0.0.240','capacity_units':'apci_data_bytes',
        'request_limit':16,'response_limit':16,'gateway_endpoint':{'host':'127.0.0.1','port':port}}}
    monkeypatch.setattr('knxplain.transport.download_channel.require_release',lambda raw:proof)
    monkeypatch.setattr('knxplain.transport.adapter.management.require_release',lambda raw:proof)
    return proof


def test_real_gate_denies_even_socket_creation(monkeypatch):
    async def forbidden(*args,**kw):raise AssertionError('Socket creation forbidden')
    async def scenario():
        monkeypatch.setattr(asyncio.get_running_loop(),'create_datagram_endpoint',forbidden)
        channel=KnxIpDownloadChannel(RAW)
        with pytest.raises(ReleaseBlocked):await channel.open()
        assert channel.transport is None
        channel.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('duplicate',[False,True])
def test_udp_tunnel_and_connected_property_reads_against_loopback_only(monkeypatch,duplicate):
    async def scenario():
        socket,gateway=await local_gateway(duplicate=duplicate)
        grant(monkeypatch,socket.get_extra_info('sockname')[1])
        adapter=PreparedRealManagementAdapter(RAW)
        try:
            assert (await adapter.exchange({'service':'Connect'}))['data']==b''
            identity=await adapter.exchange({'service':'Identity'})
            assert identity['data']==bytes.fromhex('07b00064184110')
            await adapter.exchange({'service':'Disconnect'})
            channel=adapter._adapter.channel
            assert channel.tx>0 and channel.rx>0
            assert sum(service==0x0205 for service,_ in gateway.requests)==1
        finally:
            adapter.close()
            await handled(gateway,0x0209)
            socket.close()
        assert channel.closed and channel.heartbeat.cancelled()
    asyncio.run(scenario())


def test_wrong_assigned_source_closes_before_any_cemi(monkeypatch):
    async def scenario():
        sock,gateway=await local_gateway(assigned=241)
        grant(monkeypatch,sock.get_extra_info('sockname')[1])
        channel=KnxIpDownloadChannel(RAW)
        try:
            with pytest.raises(ValueError,match='Assigned'):await channel.open()
            assert channel.closed and not any(s==0x0420 for s,_ in gateway.requests)
        finally:channel.close();sock.close()
    asyncio.run(scenario())


def test_lost_tunnel_ack_fails_once_without_replay(monkeypatch):
    async def scenario():
        sock,gateway=await local_gateway(drop_ack=True)
        grant(monkeypatch,sock.get_extra_info('sockname')[1])
        channel=KnxIpDownloadChannel(RAW,timeout=.03)
        try:
            with pytest.raises(TimeoutError):await channel.send(Frame(0x11,240,0x1107,b'\x80').encode(),1)
            await handled(gateway,0x0420)
            assert sum(s==0x0420 for s,_ in gateway.requests)==1
            assert channel.failed
        finally:channel.close();sock.close()
    asyncio.run(scenario())


def test_heartbeat_and_expired_gate_fail_closed(monkeypatch):
    async def scenario():
        sock,gateway=await local_gateway()
        grant(monkeypatch,sock.get_extra_info('sockname')[1])
        channel=KnxIpDownloadChannel(RAW,heartbeat_interval=.01)
        try:
            await channel.open()
            await handled(gateway,0x0207)
            assert any(s==0x0207 for s,_ in gateway.requests)
            def revoked(raw):raise PermissionError('Proof revoked')
            monkeypatch.setattr('knxplain.transport.download_channel.require_release',revoked)
            await until(lambda:channel.failed is not None)
            assert isinstance(channel.failed,PermissionError)
            with pytest.raises(PermissionError):await channel.receive()
        finally:channel.close();sock.close()
    asyncio.run(scenario())


def test_basic_restart_requires_separate_concrete_permission(monkeypatch):
    async def scenario():
        sock,_=await local_gateway()
        grant(monkeypatch,sock.get_extra_info('sockname')[1])
        adapter=PreparedRealManagementAdapter(RAW)
        try:
            await adapter.exchange({'service':'Connect'})
            with pytest.raises(ValueError,match='Freigabe'):await adapter.exchange({'service':'Restart'})
        finally:adapter.close();sock.close()
    asyncio.run(scenario())


def test_authorized_restart_encodes_only_basic_restart_and_requires_reconnect(monkeypatch):
    async def scenario():
        sock,gateway=await local_gateway()
        proof=grant(monkeypatch,sock.get_extra_info('sockname')[1])
        proof['approved_operations']=['basic_restart']
        adapter=PreparedRealManagementAdapter(RAW)
        try:
            await adapter.exchange({'service':'Connect'})
            assert (await adapter.exchange({'service':'Restart'}))['data']==b''
            assert not adapter._adapter.connected
            await adapter.exchange({'service':'Connect'})
            assert (await adapter.exchange({'service':'Identity'}))['data']==bytes.fromhex('07b00064184110')
            apdus=[data(Frame.decode(body[4:]).tpdu)[1] for service,body in gateway.requests
                   if service==0x0420 and len(Frame.decode(body[4:]).tpdu)>1]
            assert apdus.count(bytes.fromhex('0380'))==1
        finally:adapter.close();sock.close()
    asyncio.run(scenario())


def test_unrelated_group_traffic_and_additional_info_do_not_pollute_management(monkeypatch):
    async def scenario():
        sock,_=await local_gateway(unrelated=True,additional=True)
        grant(monkeypatch,sock.get_extra_info('sockname')[1])
        adapter=PreparedRealManagementAdapter(RAW)
        try:
            await adapter.exchange({'service':'Connect'})
            identity=await adapter.exchange({'service':'Identity'})
            assert identity['data']==bytes.fromhex('07b00064184110')
            assert adapter._adapter.channel.ignored_frames>0
        finally:adapter.close();sock.close()
    asyncio.run(scenario())


def test_lost_ip_ack_after_applied_property_write_has_no_replay(monkeypatch):
    async def scenario():
        from knxplain.transport.apdu import encode_request
        from knxplain.transport.cemi import connected
        sock,gateway=await local_gateway(drop_ack_after_apply=True)
        grant(monkeypatch,sock.get_extra_info('sockname')[1])
        gateway.link.device.connected=True
        gateway.link.device.states[4]=2
        gateway.link.connection_addresses=(240,0x1107)
        channel=KnxIpDownloadChannel(RAW,timeout=.03)
        value=bytes.fromhex('0064184111')
        request=encode_request({'service':'WriteProperty','object_index':4,'property_id':13,
            'start_index':1,'count':1,'data':value},limit=16)
        try:
            with pytest.raises(TimeoutError):await channel.send(Frame(0x11,240,0x1107,connected(request,0)).encode(),1)
            await handled(gateway,0x0420)
            assert gateway.link.device.properties[4,13,1]==value
            assert sum(s==0x0420 for s,_ in gateway.requests)==1
            assert channel.closed and channel.failed
        finally:channel.close();sock.close()
    asyncio.run(scenario())
