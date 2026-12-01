"""Viatom/Wellue "Oxy" BLE protocol: framing, CRC and command codes.

Request:  AA | cmd | cmd^FF | block u16 | len u16 | payload | crc8
Response: 55 | status | status^FF | block u16 | len u16 | payload | crc8   (status 0 = OK)
All integers little-endian. CRC-8: poly 0x07, init 0, no reflection, no final xor.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from enum import IntEnum

SERVICE_UUID = "14839ac4-7d7e-415c-9a42-167340cf2339"
WRITE_UUID = "8b00ace7-eb0b-49b0-bbe9-9aee0a26e1a3"
NOTIFY_UUID = "0734594a-a8e7-4b1a-a6b1-cd5243059a57"

REQUEST_HEADER = 0xAA
RESPONSE_HEADER = 0x55
FRAME_OVERHEAD = 8  # header(7) + crc(1)


class Cmd(IntEnum):
    READ_START = 0x03
    READ_CONTENT = 0x04
    READ_END = 0x05
    INFO = 0x14
    PING = 0x15
    CONFIG = 0x16
    READ_SENSORS = 0x17
    RT_DATA = 0x1B
    # 0x18 is FACTORY RESET. Deliberately not exposed.


def _make_table() -> list[int]:
    table = []
    for i in range(256):
        c = i
        for _ in range(8):
            c = ((c << 1) ^ 0x07) & 0xFF if c & 0x80 else (c << 1) & 0xFF
        table.append(c)
    return table


_CRC_TABLE = _make_table()


def crc8(data: bytes) -> int:
    c = 0
    for b in data:
        c = _CRC_TABLE[c ^ b]
    return c


def build_frame(cmd: int, block: int = 0, payload: bytes = b"", header: int = REQUEST_HEADER) -> bytes:
    body = struct.pack("<BBBHH", header, cmd, cmd ^ 0xFF, block, len(payload)) + payload
    return body + bytes([crc8(body)])


@dataclass(frozen=True)
class Response:
    status: int
    block: int
    payload: bytes

    @property
    def ok(self) -> bool:
        return self.status == 0


class Reassembler:
    """Turns a stream of BLE notification fragments into complete response frames."""

    def __init__(self) -> None:
        self._buf = bytearray()
        self.dropped_bytes = 0

    def reset(self) -> None:
        self._buf.clear()

    def feed(self, data: bytes) -> list[Response]:
        self._buf += data
        out: list[Response] = []
        buf = self._buf
        while True:
            # Find a plausible header: 0x55 followed by status and its complement.
            # Positions before i are known not to start a frame; i onwards may (or may be incomplete).
            i = 0
            while i + 2 < len(buf) and not (buf[i] == RESPONSE_HEADER and buf[i + 1] ^ buf[i + 2] == 0xFF):
                i += 1
            if i:
                self.dropped_bytes += i
                del buf[:i]
            if len(buf) < 7:
                return out
            length = buf[5] | (buf[6] << 8)
            total = length + FRAME_OVERHEAD
            if len(buf) < total:
                return out
            frame = bytes(buf[:total])
            if crc8(frame[:-1]) != frame[-1]:
                # false header match or corruption: skip one byte and resync
                self.dropped_bytes += 1
                del buf[:1]
                continue
            del buf[:total]
            out.append(Response(status=frame[1], block=frame[3] | (frame[4] << 8), payload=frame[7:-1]))
