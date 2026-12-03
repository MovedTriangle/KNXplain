"""The approved MDT programming profile over the existing bus connection."""
from knxplain.configuration.reader import ReadOnlyConnection, read_configuration
from knxplain.i18n import t
from knxplain.devices.identity import read_serial_identity
from knxplain.transport.apdu import APDUCapacity
from knxplain.downloads.engine import DownloadWorkflow
from knxplain.programming.execution_registry import real_adapter_for
from xknx.telegram import IndividualAddress, apci


class ProgrammingBackend:
    simulated = False

    def __init__(self, xknx, gateway):
        self.xknx, self.gateway = xknx, gateway

    async def identity(self, context):
        app, image = context.source()
        result = await read_serial_identity(self.xknx.management, image['address'],
            expected_mask=app.mask_version, expected_program=image['source_snapshot']['program'])
        if (result['serial_number'] != context.serial_number or
                result['serial_address_read']['status'] != 'confirmed_at_expected_address'):
            raise ValueError(t("The serial number or device address does not match the job."))
        return result

    async def acquire(self, context):
        app, image = context.source()
        return await read_configuration(self.xknx.management, image['address'], app, image['product_sha256'])

    async def execute(self, context, journal):
        adapter = real_adapter_for(context)(self.xknx, context, gateway=self.gateway,
                                            journal=journal, allow_mutations=True)
        # A partial mode runs the plan of its selection; the real execution validates both (DownloadWorkflow.preflight)
        partial = context.partial() if getattr(context, 'download_mode', 'full') != 'full' else None
        workflow = DownloadWorkflow(context.candidate(), adapter, 15, contract=context.contract(),
                                    archive_context=context, partial_context=partial, capacity=APDUCapacity(16, 16))
        return await workflow.run()

    async def diagnose(self, context):
        """Keep the reported PID13 and error states even if normal capture refuses them."""
        image = context.candidate()
        result = {'read_only': True, 'address': image['address'], 'properties': []}
        async with self.xknx.management.connection(IndividualAddress(image['address'])) as conn:
            reader = ReadOnlyConnection(conn)
            for obj, pid in [(0, 11), (3, 13), (1, 5), (2, 5), (3, 5), (3, 28)]:
                response = await reader.request(apci.PropertyValueRead(
                    object_index=obj, property_id=pid, start_index=1, count=1))
                if str(response.source_address) != image['address']:
                    raise ValueError(t("The diagnosis reply comes from another device."))
                if pid == 11 and (response.payload.count != 1 or response.payload.data.hex() != context.serial_number):
                    raise ValueError(t("Diagnosis: the serial number does not match."))
                result['properties'].append({'object_index': obj, 'property_id': pid,
                    'count': response.payload.count, 'data_hex': response.payload.data.hex()})
        return result
