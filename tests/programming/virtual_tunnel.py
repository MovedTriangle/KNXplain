"""Test double of the bus: a socket-free property-LSM peer for the real System 7 programming path.

The application does not use it. A simulated job runs on `programming.offline`.
"""
from contextlib import asynccontextmanager
from types import SimpleNamespace
from xknx.telegram import IndividualAddress, apci
from knxplain.transport import apdu as wire
from knxplain.configuration.reader import read_configuration
from knxplain.simulation.system7 import System7Device, memory_control
from knxplain.programming.backend import ProgrammingBackend


class VirtualProgrammingTunnel:
    def __init__(self, context):
        context.validate_scope(context.candidate())
        self.device = System7Device(context)
        self.task_identity = None
        self.current_address = IndividualAddress('1.1.255')
        self.connection_manager = SimpleNamespace(connected_since='local-programming-model')
        self.management = self
        self.serial = bytes.fromhex(context.serial_number)
        self.sent = []

    @asynccontextmanager
    async def connection(self, address):
        if str(address) != self.device.original['address']:
            raise ValueError("The address of the local model is wrong.")
        self.device.execute({'service': 'Connect'})
        try:
            yield self
        finally:
            self.device.execute({'service': 'Disconnect'})

    async def request(self, payload):
        self.sent.append(payload)
        if type(payload) is apci.AuthorizeRequest:
            # The free key grants the highest level, as on the Gira 1.1.4 (ETS capture 2026-12-09).
            reply = apci.AuthorizeResponse(level=0 if payload.key == 0xFFFFFFFF else 15)
        elif type(payload) is apci.DeviceDescriptorRead:
            reply = apci.DeviceDescriptorResponse(descriptor=0, value=0x705)
        elif type(payload) is apci.PropertyValueRead and payload.property_id == 11:
            reply = apci.PropertyValueResponse(object_index=0, property_id=11, start_index=1, count=1, data=self.serial)
        elif type(payload) is apci.PropertyValueRead and payload.property_id == 56:
            reply = apci.PropertyValueResponse(object_index=0, property_id=56, start_index=1, count=1, data=b'\0\x37')
        else:
            request = wire.decode_request(bytes(payload.to_knx()), limit=16)
            if type(payload) is apci.PropertyValueWrite:
                if payload.property_id != 5 or len(payload.data) != 10:
                    raise ValueError("The local load control is not supported.")
                # MDT's observed behavior: accept a task descriptor while Loading,
                # reject an incompatible identity when LoadCompleted is requested.
                p = self.device.original['source_snapshot']['program']
                expected = p['manufacturer'].to_bytes(2, 'big') + p['number'].to_bytes(2, 'big') + bytes([p['version']])
                if payload.object_index == 3 and payload.data[0] == 4:
                    self.task_identity = None
                if payload.object_index == 3 and payload.data[:2] == b'\x03\x02':
                    self.task_identity = payload.data[5:]
                if payload.object_index == 3 and payload.data[0] == 2 and self.task_identity != expected:
                    self.device.states[3] = 3
                    response = b'\3'
                else:
                    self.device.execute({'service': 'MemoryWrite', 'address': 260, 'count': 11,
                        'data': memory_control(payload.data, payload.object_index)})
                    response = bytes([self.device.states[payload.object_index]])
            else:
                response = self.device.execute(request)
            if request['service'] == 'Description' and request['property_id'] == 5:
                response = response[:3] + b'\x80' + response[4:]
            reply = apci.APCI.from_knx(wire.encode_response(request, response, limit=16))
        return SimpleNamespace(source_address=IndividualAddress(self.device.original['address']), payload=reply)

    async def send_data(self, payload, wait_for_ack=True):
        self.sent.append(payload)
        if type(payload) is apci.Restart:
            self.device.execute({'service': 'Restart'})
        elif type(payload) is apci.MemoryWrite:
            self.device.execute(wire.decode_request(bytes(payload.to_knx()), limit=16))
        else:
            raise ValueError("The local write is not supported.")


class VirtualProgrammingBackend(ProgrammingBackend):
    simulated = True

    def __init__(self, context):
        super().__init__(VirtualProgrammingTunnel(context), '127.0.0.1')

    async def execute(self, context, journal):
        outcome = await super().execute(context, journal)
        outcome.update(simulation_only=True, hardware_verified=False, written=False,
            model_assumptions=['Socket-free property-LSM model; no hardware timing or physical operation verified'])
        return outcome

    async def identity(self, context):
        if self.xknx.serial.hex() != context.serial_number:
            raise ValueError("The serial number of the local model does not match.")
        return {
            'simulated': True,
            'address': self.xknx.device.original['address'],
            'serial_number': context.serial_number,
        }

    async def acquire(self, context):
        app, image = context.source()
        return await read_configuration(self.xknx.device, image['address'], app, image['product_sha256'])
