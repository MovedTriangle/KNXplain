"""Request bodies of the web API."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictBool, StrictStr


class LinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sender: str
    receiver: str
    name: str | None = None
    custom_address: str | None = None
    dpt: str | None = None
    preview_token: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    confirmed_reservations: list[str] = Field(default_factory=list)


class FunctionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    template_id: str
    name: str
    room_id: str | None = None
    area_id: str | None = None
    trade: int | None = None
    scope: Literal["area", "central"] | None = None
    bindings: dict[str, list[str]] = Field(default_factory=dict)
    addresses: dict[str, str] = Field(default_factory=dict)
    dpts: dict[str, str] = Field(default_factory=dict)


class FunctionCommitRequest(FunctionRequest):
    preview_token: str = Field(pattern=r"^[0-9a-f]{64}$")
    confirmed_reservations: list[str] = Field(default_factory=list)


class ConnectionEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["connection"]
    request: LinkRequest


class ConsumerEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    kind: Literal["consumer"]
    request: FunctionRequest


class ConnectionsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    entries: list[ConnectionEntry | ConsumerEntry] = Field(min_length=1, max_length=30)


class ConnectionsCommitRequest(ConnectionsRequest):
    preview_token: str = Field(pattern=r"^[0-9a-f]{64}$")
    confirmed_reservations: list[str] = Field(default_factory=list)


class FunctionEditRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str
    addresses: dict[str, str] = Field(default_factory=dict)
    dpts: dict[str, str] = Field(default_factory=dict)
    bindings: dict[str, list[str]] | None = None  # None: the objects stay as they are
    room_id: str | None = None  # None: the room stays as it is


class AdoptionPick(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    key: str = Field(pattern=r"^[0-9a-f]{16}$")
    name: str = Field(max_length=200)
    room_id: str | None = None


class AdoptionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    accepted: list[AdoptionPick] = Field(min_length=1, max_length=500)


class FunctionEditCommitRequest(FunctionEditRequest):
    preview_token: str = Field(pattern=r"^[0-9a-f]{64}$")
    confirmed_reservations: list[str] = Field(default_factory=list)
    confirmed_address_move: bool = False  # required when the preview moves the function into another address area


class FunctionGroupEntryRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str | None = None
    name: str
    dpt: str


class FunctionGroupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str
    main_group: int
    entries: list[FunctionGroupEntryRequest] = Field(default_factory=list)


class FunctionGroupUpdateRequest(FunctionGroupRequest):
    expected: str = Field(pattern=r"^[0-9a-f]{64}$")


class FunctionGroupDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    expected: str = Field(pattern=r"^[0-9a-f]{64}$")


class RoomTemplateFunctionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    id: str | None = Field(default=None, pattern=r"^[0-9a-f]{32}$")
    template_id: str
    name: str
    trade: int | None = None
    dpts: dict[str, str] = Field(default_factory=dict)


class RoomTemplateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str
    functions: list[RoomTemplateFunctionRequest] = Field(default_factory=list)


class RoomTemplateUpdateRequest(RoomTemplateRequest):
    version: int


class LogicStimulusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sender_object_id: str
    value: str


class LogicExpectationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    object_id: str
    value: str


class LogicCaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str
    stimulus: LogicStimulusRequest
    expect: list[LogicExpectationRequest]


class RoomTemplateDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: int


class RoomTemplateApplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    room_ids: list[str]
    bindings: dict[str, dict[str, dict[str, list[str]]]] = Field(default_factory=dict)  # room -> function -> role


class RoomTemplateCommitRequest(RoomTemplateApplyRequest):
    template_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    preview_token: str = Field(pattern=r"^[0-9a-f]{64}$")


class FunctionDuplicateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    room_ids: list[str]
    bindings: dict[str, dict[str, list[str]]] = Field(default_factory=dict)  # room -> role -> objects


class FunctionDuplicateCommitRequest(FunctionDuplicateRequest):
    function_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    preview_token: str = Field(pattern=r"^[0-9a-f]{64}$")


class SwitchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: StrictBool


class BusTestSendRequest(BaseModel):
    """One group value test telegram: the gateway, the target, the value and the target typed again as confirmation."""
    model_config = ConfigDict(extra="forbid", strict=True)
    gateway: StrictStr
    group_address: StrictStr
    value: StrictStr
    confirmed_address: StrictStr


class ObjectFlagsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    object_id: StrictStr
    flags: dict[str, StrictBool]
    expected: dict[str, StrictBool]


class ConfigurationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fingerprint: str
    parameters: dict[str, StrictStr]
    download_options: dict[str, StrictStr] = Field(default_factory=dict)


class ChannelIntentRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    channel: list[StrictStr]
    parameter_id: StrictStr
    value: StrictStr


class ChannelCopyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: list[StrictStr]
    targets: list[list[StrictStr]]
    include_delays: StrictBool = False


class ConfigurationReadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    fingerprint: StrictStr


class ProgrammingPreviewRequest(ConfigurationRequest):
    mode: Literal['simulation', 'real'] = 'simulation'
    download_mode: Literal['full', 'par', 'grp', 'par,grp', 'auto'] = 'full'
    first_hardware_trial: StrictBool = False


class BatchDevice(BaseModel):
    model_config = ConfigDict(extra='forbid')
    device_id: StrictStr
    fingerprint: StrictStr
    parameters: dict[StrictStr, StrictStr] = Field(default_factory=dict)
    download_options: dict[StrictStr, StrictStr] | None = None
    download_mode: Literal['full', 'par', 'grp', 'par,grp', 'auto'] = 'full'


class BatchPreviewRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    mode: Literal['simulation', 'real'] = 'simulation'
    devices: list[BatchDevice]


class BatchExecuteRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    batch_token: StrictStr
    batch_digest: StrictStr
    confirmed: StrictBool


class AddressPreviewRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    target_address: StrictStr
    mode: Literal['simulation', 'real'] = 'simulation'
    tunnel_strategy: Literal['keep', 'move'] = 'keep'
    path: Literal['auto', 'serial', 'device_management'] = 'auto'


class AddressExecuteRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    review_token: StrictStr
    approval_digest: StrictStr
    confirmed: StrictBool
    accept: list[StrictStr] = []


class NewDevicePreviewRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    method: Literal['serial', 'button']
    target_address: StrictStr | None = None  # None: the server takes the first free address
    mode: Literal['simulation', 'real'] = 'simulation'
    serial_number: StrictStr | None = None
    detected_address: StrictStr | None = None


class AddressRollbackRequest(BaseModel):
    model_config = ConfigDict(extra='forbid')
    mode: Literal['simulation', 'real'] = 'simulation'


class ScanRequest(BaseModel):
    devices: list[str] | None = None


class RefreshRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_ids: list[StrictStr] | None = None


class DiscoveryRequest(BaseModel):
    line: str = "1.1"
    first: int = 1
    last: int = 254


class DevicePatch(BaseModel):
    name: str | None = None
    space_id: str | None = None  # null means: no room, only used if the field is present


class NamePatch(BaseModel):
    name: str


class ProductChoice(BaseModel):
    """The product the user chose for a factory-new device: one candidate of GET /api/discovery/{id}/products."""
    model_config = ConfigDict(extra="forbid")
    file: StrictStr
    application_id: StrictStr
    order_number: StrictStr


class AdoptRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    observation_id: str
    product: ProductChoice | None = None  # only for a device without a loaded application


class SpaceCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    parent_id: str | None = None
    name: str
    type: str


class SpacePatch(BaseModel):
    """Rename a space (name), move it below another one (parent_id), or both."""
    model_config = ConfigDict(extra="forbid")
    name: str | None = None
    parent_id: StrictStr | None = None


class DummyCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: StrictStr
    space_id: StrictStr | None = None


class DummyPatch(BaseModel):
    """Rename a dummy device (name), move it (space_id; null means no room), or both. A missing field stays as it is."""
    model_config = ConfigDict(extra="forbid")
    name: StrictStr | None = None
    space_id: StrictStr | None = None


class DummyObjectCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: StrictStr
    value_type: StrictStr
    directions: list[StrictStr]


class DummyObjectPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: StrictStr | None = None
    value_type: StrictStr | None = None
    directions: list[StrictStr] | None = None


class AddressBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    street: str = ""
    postal_code: str = ""
    city: str = ""
    country: str = ""


class CommunicationBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: str
    host: str


class SetupRequest(BaseModel):
    """A new state of the guided setup: running (with a step), declined or done."""
    model_config = ConfigDict(extra="forbid")
    state: Literal["running", "declined", "done"]
    step: StrictStr | None = None


class StartModeRequest(BaseModel):
    """The start mode of the guided setup. relink and fresh drop every link of the project and need confirmed true."""
    model_config = ConfigDict(extra="forbid")
    mode: Literal["adopt", "fresh", "relink"]
    digest: StrictStr
    confirmed: StrictBool = False


class DetailsRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str
    address: AddressBody = Field(default_factory=AddressBody)
    communication: CommunicationBody | None = None
    advanced_view: bool | None = None  # None keeps the setting


class ManualFileRequest(BaseModel):
    """A technical manual (PDF) as Base64 text, for the manuals folder of the project."""
    model_config = ConfigDict(extra="forbid", strict=True)
    filename: str = Field(min_length=1, max_length=255)
    content_base64: str = Field(max_length=70_000_000)  # Base64 of at most 50 MB


class ManualAssignment(BaseModel):
    """The products (application ids) the user confirmed for a manual."""
    model_config = ConfigDict(extra="forbid", strict=True)
    application_ids: list[str] = Field(max_length=200)


class ProductFileRequest(BaseModel):
    """A product database (.knxprod) as Base64 text, for the product folder of the project."""
    model_config = ConfigDict(extra="forbid", strict=True)
    filename: str = Field(min_length=1, max_length=255)
    content_base64: str = Field(max_length=140_000_000)  # Base64 of at most 100 MB
