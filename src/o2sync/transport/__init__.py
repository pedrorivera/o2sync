"""BLE transport. The client only needs this small async interface (see :class:`Transport`), which keeps it
testable against a simulated device; the real implementation is bleak (Linux/BlueZ, Windows/WinRT, macOS)."""
from __future__ import annotations

import sys
from dataclasses import dataclass
from typing import Callable, Protocol

NotifyCallback = Callable[[bytes], None]


@dataclass(frozen=True)
class Advertisement:
    address: str
    name: str
    rssi: int


class Transport(Protocol):
    async def scan(self, timeout: float) -> list[Advertisement]: ...
    async def connect(self, address: str) -> None: ...
    async def start_notify(self, char_uuid: str, callback: NotifyCallback) -> None: ...
    async def write(self, char_uuid: str, data: bytes) -> None: ...
    async def disconnect(self) -> None: ...
    async def close(self) -> None: ...


class BackendUnavailable(RuntimeError):
    pass


_WINDOWS_BLOCKED_HINT = (
    "bleak's Windows backend could not load its native 'winrt' module ({err}). If the message mentions an "
    "Application Control policy, Windows Smart App Control or WDAC blocked the unsigned file. Smart App Control "
    "usually allows it after its cloud reputation check, so retry later, or install the versions known to work "
    "with: pip install -c constraints.txt -e ."
)


def check_backend() -> None:
    """Raise :class:`BackendUnavailable` with an actionable message if bleak cannot load here."""
    try:
        import bleak  # noqa: F401
        if sys.platform == "win32":
            # bleak loads its WinRT backend lazily; import it now so failures surface with a clear message.
            import bleak.backends.winrt.scanner  # noqa: F401
    except ImportError as e:
        if sys.platform == "win32" and "bleak" in sys.modules:
            raise BackendUnavailable(_WINDOWS_BLOCKED_HINT.format(err=e)) from e
        raise BackendUnavailable(f"bleak is not installed or cannot load: {e}. Install it with: pip install bleak") from e


def make_transport() -> Transport:
    check_backend()
    from .bleak_transport import BleakTransport
    return BleakTransport()
