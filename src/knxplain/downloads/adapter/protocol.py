"""The boundary between the download workflow and any bus or model adapter."""
from typing import Protocol


class DownloadAdapter(Protocol):
    """Transport boundary; no simulator storage or connection flags are exposed.

    exchange must return the request's correlation fields plus bytes in data.
    Codec services additionally return _apdu with request_hex/response_hex
    (None for an unconfirmed write). Other semantic services are Connect,
    Disconnect, Identity and Restart. Restart denotes the selected
    procedure's completion/reconnect step; this protocol grants no hardware
    restart authority. Failures must raise without retrying mutations.

    close releases local session resources synchronously without issuing device
    writes/restarts. It must be safe after any partially completed connection.
    Exchange cancellation must stop outstanding work before returning control.
    """

    async def exchange(self, request: dict) -> dict: ...

    def close(self) -> None: ...
