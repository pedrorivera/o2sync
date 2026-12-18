"""A simulated Oxy-protocol oximeter for tests (no Bluetooth needed)."""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import struct

from o2sync.protocol import NOTIFY_UUID, WRITE_UUID, Cmd, build_frame, crc8
from o2sync.transport import Advertisement


def make_v5(start=dt.datetime(2026, 12, 2, 5, 37), samples=None, interval=2) -> bytes:
    samples = samples if samples is not None else [(97, 72, 0, 0)] * 10 + [(0xFF, 0xFFFF, 0, 0)] * 2
    body = b"".join(struct.pack("<BHBB", *s) for s in samples)
    valid = [s[0] for s in samples if s[0] != 0xFF] or [0]
    hdr = bytearray(40)
    hdr[0], hdr[1] = 5, 0
    struct.pack_into("<HBBBBB", hdr, 2, start.year, start.month, start.day, start.hour, start.minute, start.second)
    struct.pack_into("<I", hdr, 9, 40 + len(body))
    struct.pack_into("<H", hdr, 13, len(samples) * interval)
    hdr[17], hdr[18] = round(sum(valid) / len(valid)), min(valid)
    hdr[25] = 0xFF
    return bytes(hdr) + body


def make_v6(start=dt.datetime(2026, 12, 17, 22, 30, 22), samples=None, interval=1) -> bytes:
    """Checkme O2 Ultra file: 3-byte records (spo2, pulse, flags); flags = motion/2 | 0x80 if the O2 reminder fired.
    Like the device, the version byte is 6 in 1 s mode and 3 in 4 s mode."""
    samples = samples if samples is not None else [(94, 85, 2)] * 8 + [(89, 89, 0x80)] + [(0xFF, 0xFF, 0)] * 2
    body = b"".join(struct.pack("<BBB", *s) for s in samples)
    valid = [s[0] for s in samples if s[0] != 0xFF] or [0]
    hdr = bytearray(40)
    hdr[0], hdr[1] = (3 if interval == 4 else 6), 0
    struct.pack_into("<HBBBBB", hdr, 2, start.year, start.month, start.day, start.hour, start.minute, start.second)
    struct.pack_into("<I", hdr, 9, 40 + len(body))
    struct.pack_into("<H", hdr, 13, len(samples) * interval)
    hdr[17], hdr[18] = round(sum(valid) / len(valid)), min(valid)
    hdr[25] = 0xFF
    return bytes(hdr) + body


class FakeOximeter:
    """Implements the Transport interface by emulating the device's responses."""

    CHUNK = 512

    def __init__(self, files: dict[str, bytes], name="O2M 804332", address="ED:6C:6C:1A:D7:15",
                 clock_offset=dt.timedelta(hours=7), notify_size=20, drop_first_response=False):
        self.files = files
        self.name, self.address = name, address
        self.clock_offset = clock_offset
        self.notify_size = notify_size
        self.drop_first_response = drop_first_response
        self.connected = False
        self.closed = False
        self.reading: str | None = None
        self.config_log: list[dict] = []
        self.settings = {"OxiSwitch": "1", "CurOxiThr": "90", "HRSwitch": "0", "HRLowThr": "50",
                         "HRHighThr": "120", "CurMotor": "60", "CurBuzzer": "60"}
        self.ignored_keys: set[str] = set()  # CONFIG keys accepted but not applied
        self.commands: list[int] = []
        self._cb = None
        self._inbuf = bytearray()

    # Transport interface
    async def scan(self, timeout):
        return [Advertisement("11:22:33:44:55:66", "Some TV", -60), Advertisement(self.address, self.name, -70)]

    async def connect(self, address):
        assert address == self.address
        self.connected = True

    async def start_notify(self, uuid, cb):
        assert uuid == NOTIFY_UUID
        self._cb = cb

    async def write(self, uuid, data):
        assert uuid == WRITE_UUID and self.connected
        assert len(data) <= 20, "writes must fit the default MTU"
        self._inbuf += data
        if len(self._inbuf) < 7:
            return
        length = self._inbuf[5] | self._inbuf[6] << 8
        if len(self._inbuf) < length + 8:
            return
        frame, self._inbuf = bytes(self._inbuf[:length + 8]), bytearray(self._inbuf[length + 8:])
        assert frame[0] == 0xAA and frame[1] ^ frame[2] == 0xFF and crc8(frame[:-1]) == frame[-1]
        cmd, block, payload = frame[1], frame[3] | frame[4] << 8, frame[7:-1]
        self.commands.append(cmd)
        if self.drop_first_response:
            self.drop_first_response = False
            return
        status, resp = self._handle(cmd, block, payload)
        out = build_frame(status, block, resp, header=0x55)
        # emulate fragmented notifications delivered asynchronously
        loop = asyncio.get_running_loop()
        for i in range(0, len(out), self.notify_size):
            loop.call_soon(self._cb, out[i:i + self.notify_size])

    async def disconnect(self):
        self.connected = False

    async def close(self):
        self.closed = True

    # device logic
    def _now(self):
        return dt.datetime.now() + self.clock_offset

    def _handle(self, cmd, block, payload):
        if cmd == Cmd.INFO:
            info = {"Model": "1642", "SoftwareVer": "1.7.1", "CurBAT": "92%", "FileVer": "5",
                    "CurTIME": self._now().strftime("%Y-%m-%d,%H:%M:%S"), "FileList": ",".join(self.files), **self.settings}
            return 0, json.dumps(info).encode() + b"\0" * 8
        if cmd == Cmd.CONFIG:
            cfg = json.loads(payload)
            self.config_log.append(cfg)
            if "SetTIME" in cfg:
                self.clock_offset = dt.datetime.strptime(cfg["SetTIME"], "%Y-%m-%d,%H:%M:%S") - dt.datetime.now()
            setters = {"SetOxiSwitch": "OxiSwitch", "SetOxiThr": "CurOxiThr", "SetHRSwitch": "HRSwitch",
                       "SetHRLowThr": "HRLowThr", "SetHRHighThr": "HRHighThr", "SetMotor": "CurMotor"}
            for key, value in cfg.items():
                if key in setters and key not in self.ignored_keys:
                    self.settings[setters[key]] = value
            return 0, b""
        if cmd == Cmd.READ_START:
            if not payload.endswith(b"\0"):
                return 9, b""
            name = payload[:-1].decode()
            if name not in self.files:
                return 1, b""
            self.reading = name
            return 0, struct.pack("<I", len(self.files[name]))
        if cmd == Cmd.READ_CONTENT:
            data = self.files[self.reading]
            return 0, data[block * self.CHUNK:(block + 1) * self.CHUNK]
        if cmd == Cmd.READ_END:
            self.reading = None
            return 0, b""
        return 1, b""
