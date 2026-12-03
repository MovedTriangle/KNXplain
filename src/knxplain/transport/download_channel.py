"""Gated KNXnet/IP UDP tunnel. Construction opens no socket.

Only a freshly re-derived real execution proof can open/send. No discovery,
fallback endpoint, mutation retry, IP Secure or routing mode is implemented.
Tests substitute the gate and use a loopback UDP peer, never a KNX gateway.
"""
import asyncio
import ipaddress
import socket

from knxplain.transport.apdu import APDUError
from knxplain.transport.cemi import Frame, REQ, address
from knxplain.simulation.transport import Envelope
from knxplain.programming.release_gate import require_release
from knxplain.i18n import t

HPAI=bytes.fromhex('0801000000000000')


def packet(service,body):
    return b'\x06\x10'+service.to_bytes(2,'big')+(6+len(body)).to_bytes(2,'big')+body


class _Receiver(asyncio.DatagramProtocol):
    def __init__(self,channel):self.channel=channel
    def datagram_received(self,data,peer):self.channel.receive_datagram(data,peer)
    def error_received(self,error):self.channel.fail(error)

    def connection_lost(self,error):
        if error:self.channel.fail(error)


class KnxIpDownloadChannel:
    def __init__(self,archive,*,timeout=3,heartbeat_interval=30):
        if type(timeout) not in {int,float} or not 0<timeout<60:
            raise ValueError(t("Invalid tunnel timeout"))
        if type(heartbeat_interval) not in {int,float} or not 0<heartbeat_interval<=60:
            raise ValueError(t("Invalid heartbeat interval"))
        self.archive,self.timeout,self.heartbeat_interval=archive,timeout,heartbeat_interval
        self.transport=None
        self.inbound=asyncio.Queue()
        self.pending={}
        self.channel_id=None
        self.tx,self.rx,self.epoch=0,0,0
        self.closed=False
        self.failed=None
        self.heartbeat=None
        self.control_peer=self.data_peer=None
        self.trace=[]
        self.ignored_frames=0
        self.lock=asyncio.Lock()

    def proof(self):
        proof=require_release(self.archive)
        binding=proof.get('transport_binding',{})
        endpoint=binding.get('gateway_endpoint')
        if not isinstance(endpoint,dict) or type(endpoint.get('port')) is not int or not 0<endpoint['port']<=65535:
            raise APDUError('Explicit gateway endpoint required')  # i18n-ok: technical
        ipaddress.IPv4Address(endpoint.get('host'))
        self.source=address(binding['local_address'])
        self.target=address(proof['address'])
        if self.source==self.target:raise APDUError('Tunnel source equals target')  # i18n-ok: technical
        return proof,endpoint

    def fail(self,error):
        if self.failed is None:self.failed=error
        for future in self.pending.values():
            if not future.done():future.set_exception(error)
        self.inbound.put_nowait(error)
        self.close()

    def _management_frame(self,raw):
        if len(raw)<2:raise APDUError('Truncated cEMI header')  # i18n-ok: technical
        offset=2+raw[1]
        if len(raw)<offset+8 or raw[0] not in {0x29,0x2e} or len(raw)!=offset+8+raw[offset+6]:
            raise APDUError('Invalid cEMI tunnel payload')  # i18n-ok: technical
        # Link indications from other devices and group traffic can share a
        # tunnel. Acknowledge their outer IP sequence, never deliver them to
        # this point-to-point transaction. Keep source bytes in the trace.
        source=int.from_bytes(raw[offset+2:offset+4],'big')
        destination=int.from_bytes(raw[offset+4:offset+6],'big')
        expected=(self.target,self.source) if raw[0]==0x29 else (self.source,self.target)
        if raw[offset+1]&0x80 or (source,destination)!=expected:
            self.ignored_frames+=1
            return None
        normalized=bytes([raw[0],0])+raw[offset:]
        Frame.decode(normalized)
        return normalized

    async def _request(self,service,expected,body,peer,key=None):
        key=expected if key is None else key
        if key in self.pending:raise APDUError('Concurrent tunnel exchange')  # i18n-ok: technical
        future=asyncio.get_running_loop().create_future()
        self.pending[key]=future
        self.transport.sendto(packet(service,body),peer)
        try:return await asyncio.wait_for(future,self.timeout)
        finally:self.pending.pop(key,None)

    async def open(self):
        if self.closed:raise ConnectionError('Tunnel channel closed')  # i18n-ok: technical
        if self.failed:raise self.failed
        if self.transport is not None:return
        _,endpoint=self.proof()  # Must precede even socket creation.
        self.control_peer=(endpoint['host'],endpoint['port'])
        loop=asyncio.get_running_loop()
        self.transport,_=await loop.create_datagram_endpoint(lambda:_Receiver(self),
            local_addr=('0.0.0.0',0),family=socket.AF_INET)
        try:
            response=await self._request(0x0205,0x0206,HPAI+HPAI+bytes.fromhex('04040200'),self.control_peer)
            if len(response)!=14 or response[1] or response[2:4]!=b'\x08\x01' or response[10:12]!=b'\x04\x04':
                raise APDUError('Invalid or rejected tunnel connection')  # i18n-ok: technical
            self.channel_id=response[0]
            host=str(ipaddress.IPv4Address(response[4:8]))
            port=int.from_bytes(response[8:10],'big')
            if host=='0.0.0.0' and port==0:self.data_peer=self.control_peer
            elif host==self.control_peer[0] and port>0:self.data_peer=(host,port)
            else:raise APDUError('Unproven tunnel data endpoint')  # i18n-ok: technical
            if int.from_bytes(response[12:14],'big')!=self.source:
                raise APDUError('Assigned tunnel address differs from bound source')  # i18n-ok: technical
            self.heartbeat=asyncio.create_task(self._keepalive())
        except BaseException:
            self.close()
            raise

    def receive_datagram(self,data,peer):
        if self.closed:return
        if peer not in {self.control_peer,self.data_peer}:return
        try:
            if len(data)<6 or data[:2]!=b'\x06\x10' or int.from_bytes(data[4:6],'big')!=len(data):
                raise APDUError('Invalid KNXnet/IP header')  # i18n-ok: technical
            service,body=int.from_bytes(data[2:4],'big'),data[6:]
            if service==0x0420:
                if peer!=self.data_peer or len(body)<5 or body[0]!=4 or body[1]!=self.channel_id or body[3]!=0:
                    raise APDUError('Invalid tunnel request attribution')  # i18n-ok: technical
                sequence=body[2]
                if sequence not in {self.rx, (self.rx - 1) & 255}:
                    raise APDUError('Invalid tunnel receive sequence')  # i18n-ok: technical
                self.transport.sendto(packet(0x0421,bytes([4,self.channel_id,sequence,0])),peer)
                if sequence==self.rx:
                    frame=self._management_frame(body[4:])
                    self.rx=(self.rx+1)&255
                    self.trace.append({'direction':'wire_in','cemi_hex':body[4:].hex(),'ignored':frame is None})
                    if frame is not None:self.inbound.put_nowait(Envelope(self.epoch,frame))
            elif service==0x0421:
                if peer!=self.data_peer or len(body)!=4 or body[:2]!=bytes([4,self.channel_id]) or body[3]:
                    raise APDUError('Invalid tunnel ACK')  # i18n-ok: technical
                key=(service,body[2])
                if key in self.pending and not self.pending[key].done():self.pending[key].set_result(body)
            elif service in {0x0206,0x0208}:
                if peer!=self.control_peer:raise APDUError('Control endpoint mismatch')  # i18n-ok: technical
                if service == 0x0208 and body != bytes([self.channel_id, 0]):
                    raise APDUError('Connection-state failure')  # i18n-ok: technical
                if service in self.pending and not self.pending[service].done():self.pending[service].set_result(body)
            elif service==0x0209:
                if len(body) < 2 or body[:2] != bytes([self.channel_id, 0]):
                    raise APDUError('Invalid disconnect request')  # i18n-ok: technical
                self.transport.sendto(packet(0x020a,body[:2]),peer)
                self.fail(ConnectionError('Gateway disconnected tunnel'))
            else:raise APDUError('Unexpected KNXnet/IP service')  # i18n-ok: technical
        except Exception as error:self.fail(error)

    async def _keepalive(self):
        try:
            while True:
                await asyncio.sleep(self.heartbeat_interval)
                self.proof()
                await self._request(0x0207,0x0208,bytes([self.channel_id,0])+HPAI,self.control_peer)
        except asyncio.CancelledError:raise
        except Exception as error:self.fail(error)

    async def send(self,raw,epoch):
        async with self.lock:
            self.proof()
            frame=Frame.decode(raw)
            if frame.code!=REQ or (frame.source,frame.destination)!=(self.source,self.target):
                raise APDUError('Unbound cEMI send')  # i18n-ok: technical
            await self.open()
            self.epoch=epoch
            self.trace.append({'direction':'out','epoch':epoch,'cemi_hex':raw.hex()})
            try:
                await self._request(0x0420,0x0421,bytes([4,self.channel_id,self.tx,0])+raw,
                    self.data_peer,key=(0x0421,self.tx))
                self.tx=(self.tx+1)&255
            except BaseException as error:
                self.fail(error)
                raise  # No replay after unknown delivery.

    async def receive(self):
        if self.failed:raise self.failed
        if self.closed:raise ConnectionError('Tunnel channel closed')  # i18n-ok: technical
        item=await self.inbound.get()
        if isinstance(item,BaseException):raise item
        self.trace.append({'direction':'in','epoch':item.epoch,'cemi_hex':item.raw.hex()})
        return item

    def close(self):
        if self.closed:return
        self.closed=True
        if self.heartbeat:self.heartbeat.cancel()
        if self.transport:
            if self.channel_id is not None and self.control_peer:
                self.transport.sendto(packet(0x0209,bytes([self.channel_id,0])+HPAI),self.control_peer)
            self.transport.close()
        for future in self.pending.values():
            if not future.done():future.cancel()
