"""High-level async client for the Oxy protocol, independent of the BLE backend."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import struct
from typing import Callable, Optional

from .protocol import NOTIFY_UUID, WRITE_UUID, Cmd, Reassembler, Response, build_frame
from .transport import Transport

log = logging.getLogger(__name__)

ProgressFn = Callable[[int, int], None]  # (bytes_done, bytes_total)


class O2Error(Exception):
    pass


class DeviceStatusError(O2Error):
    def __init__(self, cmd: int, status: int):
        super().__init__(f"device returned status 0x{status:02X} for command 0x{cmd:02X}")
        self.cmd, self.status = cmd, status


#: User-facing alert/feedback settings -> (INFO key holding the current value, CONFIG key that changes it).
#: Values are sent and reported as strings, like the device does ("1"/"0" for switches).
SETTINGS: dict[str, tuple[str, str]] = {
    "spo2_alert": ("OxiSwitch", "SetOxiSwitch"),
    "spo2_threshold": ("CurOxiThr", "SetOxiThr"),
    "hr_alert": ("HRSwitch", "SetHRSwitch"),
    "hr_low": ("HRLowThr", "SetHRLowThr"),
    "hr_high": ("HRHighThr", "SetHRHighThr"),
    "vibration": ("CurMotor", "SetMotor"),
}


class O2Client:
    """Talks to one connected oximeter. Use as ``async with O2Client(transport) as c: await c.connect(addr)``."""

    WRITE_CHUNK = 20  # stays within the default ATT MTU of 23

    def __init__(self, transport: Transport, *, timeout: float = 5.0, retries: int = 2):
        self.transport = transport
        self.timeout = timeout
        self.retries = retries
        self._rx = Reassembler()
        self._responses: asyncio.Queue[Response] = asyncio.Queue()
        self._lock = asyncio.Lock()

    async def __aenter__(self) -> "O2Client":
        return self

    async def __aexit__(self, *exc) -> None:
        await self.disconnect()

    # ---- connection ----
    async def connect(self, address: str) -> None:
        await self.transport.connect(address)
        await self.transport.start_notify(NOTIFY_UUID, self._on_notify)
        await asyncio.sleep(0.5)  # the official app waits before the first command

    async def disconnect(self) -> None:
        await self.transport.disconnect()

    def _on_notify(self, data: bytes) -> None:
        for resp in self._rx.feed(data):
            self._responses.put_nowait(resp)

    # ---- raw request ----
    async def request(self, cmd: int, block: int = 0, payload: bytes = b"") -> bytes:
        frame = build_frame(cmd, block, payload)
        async with self._lock:
            last_err: Exception | None = None
            for attempt in range(self.retries + 1):
                self._rx.reset()
                while not self._responses.empty():
                    self._responses.get_nowait()
                for i in range(0, len(frame), self.WRITE_CHUNK):
                    await self.transport.write(WRITE_UUID, frame[i:i + self.WRITE_CHUNK])
                try:
                    resp = await asyncio.wait_for(self._responses.get(), self.timeout)
                except asyncio.TimeoutError:
                    last_err = O2Error(f"timeout waiting for response to command 0x{cmd:02X}")
                    log.debug("%s (attempt %d)", last_err, attempt + 1)
                    continue
                if not resp.ok:
                    raise DeviceStatusError(cmd, resp.status)
                return resp.payload
            raise last_err  # type: ignore[misc]

    # ---- commands ----
    async def info(self) -> dict:
        raw = await self.request(Cmd.INFO)
        return json.loads(raw.rstrip(b"\0").decode("utf-8", "replace"))

    async def configure(self, **settings: str) -> None:
        """Send a CONFIG command, e.g. ``configure(SetOxiThr="90")``."""
        await self.request(Cmd.CONFIG, payload=json.dumps(settings, separators=(",", ":")).encode())

    async def settings(self) -> dict[str, Optional[str]]:
        """Current alert settings, keyed by the names in :data:`SETTINGS`."""
        info = await self.info()
        return {name: info.get(cur) for name, (cur, _) in SETTINGS.items()}

    async def update_settings(self, **changes) -> dict[str, Optional[str]]:
        """Change alert settings, e.g. ``update_settings(spo2_alert=False, spo2_threshold=88)``.

        Each setting is sent as its own CONFIG command, then everything is read back; raises
        :class:`O2Error` if the device did not take a value. Returns the settings read back.
        """
        unknown = set(changes) - set(SETTINGS)
        if unknown:
            raise ValueError(f"unknown setting(s): {', '.join(sorted(unknown))}")
        wanted = {k: ("1" if v else "0") if isinstance(v, bool) else str(v) for k, v in changes.items()}
        for name, value in wanted.items():
            await self.configure(**{SETTINGS[name][1]: value})
        now = await self.settings()
        bad = {k: (v, now[k]) for k, v in wanted.items() if now[k] != v}
        if bad:
            raise O2Error("device did not apply: " + ", ".join(f"{k}={v!r} (reads {got!r})" for k, (v, got) in bad.items()))
        return now

    async def set_time(self, when: Optional[dt.datetime] = None) -> None:
        when = when or dt.datetime.now()
        await self.configure(SetTIME=when.strftime("%Y-%m-%d,%H:%M:%S"))

    async def device_time(self) -> dt.datetime:
        return parse_device_time((await self.info())["CurTIME"])

    async def list_files(self) -> list[str]:
        info = await self.info()
        return [f for f in info.get("FileList", "").split(",") if f]

    async def read_file(self, name: str, progress: Optional[ProgressFn] = None) -> bytes:
        size_raw = await self.request(Cmd.READ_START, payload=name.encode("ascii") + b"\0")
        size = struct.unpack_from("<I", size_raw)[0]
        data = bytearray()
        try:
            block = 0
            while len(data) < size:
                chunk = await self.request(Cmd.READ_CONTENT, block=block)
                if not chunk:
                    raise O2Error(f"empty chunk {block} while reading {name}")
                data += chunk
                block += 1
                if progress:
                    progress(min(len(data), size), size)
        finally:
            try:
                await self.request(Cmd.READ_END)
            except O2Error as e:
                log.warning("READ_END failed: %s", e)
        return bytes(data[:size])


def parse_device_time(s: str) -> dt.datetime:
    return dt.datetime.strptime(s, "%Y-%m-%d,%H:%M:%S")
