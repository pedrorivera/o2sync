"""Parser for O2 recording files as stored on the device (file format versions 3, 5 and 6).

Layout (little-endian), verified on a Checkme O2 Max (FileVer 5):
  0  version u8         1  mode u8 (0 = sleep)
  2  year u16, month, day, hour, minute, second (u8 each)
  9  file size u32      13 duration in seconds u16
  17 SpO2 average       18 SpO2 minimum
  19 3% drops           20 4% drops
  21 percent of time < 90%   22 seconds < 90% u16   24 events (dips) < 90%
  25 O2 score x10 (0xFF = not computed)       26 steps u32
  40.. records of 5 bytes: spo2 u8, pulse u16, motion u8, vibration u8
Invalid samples have spo2 0xFF / pulse 0xFFFF.

Checkme O2 Ultra, verified against the ViHealth CSV export of the same recording:
same 40-byte header, then records of 3 bytes: spo2 u8, pulse u8, flags u8.
  flags bits 0-6  motion in half units (ViHealth shows twice the stored value)
  flags bit 7     O2 reminder (vibration) fired on this sample
Invalid samples have spo2 0xFF / pulse 0xFF.

The version byte does not identify the record layout: the Ultra writes 6 in 1 s mode and 3 in 4 s mode,
both with 3-byte records, while 3 and 5 otherwise mean 5-byte records. The record size is therefore the
one that makes duration / records a known sampling interval (1, 2 or 4 s).
"""
from __future__ import annotations

import csv
import datetime as dt
import os
import struct
from dataclasses import dataclass, field
from typing import Optional

HEADER_SIZE = 40
RECORD_SIZE = 5
RECORD_SIZE_COMPACT = 3  # Checkme O2 Ultra
SUPPORTED_VERSIONS = (3, 5, 6)
INTERVALS = (1, 2, 4)  # seconds


def _record_size(version: int, body_len: int, duration: int) -> int:
    """Record size whose sample count gives a known interval; the usual size for the version if neither does."""
    usual = RECORD_SIZE_COMPACT if version == 6 else RECORD_SIZE
    for size in (usual, RECORD_SIZE + RECORD_SIZE_COMPACT - usual):
        n, rest = divmod(body_len, size)
        if n and not rest and any(abs(duration / n - step) < 0.05 for step in INTERVALS):
            return size
    return usual


class UnsupportedFormat(ValueError):
    pass


@dataclass(frozen=True)
class Sample:
    time: dt.datetime
    spo2: Optional[int]  # None = invalid / no finger
    pulse: Optional[int]
    motion: int
    vibration: int

    @property
    def valid(self) -> bool:
        return self.spo2 is not None and self.pulse is not None


@dataclass
class Recording:
    name: str
    version: int
    mode: int
    start: dt.datetime
    duration: int  # seconds
    interval: float  # seconds between samples
    spo2_avg: int
    spo2_min: int
    drops_3pct: int
    drops_4pct: int
    seconds_below_90: int
    events_below_90: int
    percent_below_90: int
    o2_score: Optional[float]
    steps: int
    samples: list[Sample] = field(repr=False)
    raw: bytes = field(repr=False)

    # ---- construction ----
    @classmethod
    def from_bytes(cls, raw: bytes, name: str = "") -> "Recording":
        if len(raw) < HEADER_SIZE:
            raise UnsupportedFormat(f"{name or 'file'}: too short for an O2 recording ({len(raw)} bytes)")
        version = raw[0]
        if version not in SUPPORTED_VERSIONS:
            raise UnsupportedFormat(f"{name or 'file'}: unsupported file version {version}")
        year, mon, day, hh, mi, ss = struct.unpack_from("<HBBBBB", raw, 2)
        try:
            start = dt.datetime(year, mon, day, hh, mi, ss)
        except ValueError as e:
            raise UnsupportedFormat(f"{name or 'file'}: bad start time in header ({e})") from None
        duration = struct.unpack_from("<H", raw, 13)[0]
        body = raw[HEADER_SIZE:]
        record_size = _record_size(version, len(body), duration)
        n = len(body) // record_size
        interval = duration / n if n else 0.0
        if interval and abs(interval - round(interval)) < 0.05:
            interval = float(round(interval))
        samples = []
        for i in range(n):
            if record_size == RECORD_SIZE_COMPACT:
                spo2, pulse, flags = struct.unpack_from("<BBB", body, i * record_size)
                motion, vib = (flags & 0x7F) * 2, flags >> 7
            else:
                spo2, pulse, motion, vib = struct.unpack_from("<BHBB", body, i * record_size)
            samples.append(Sample(
                time=start + dt.timedelta(seconds=i * interval),
                spo2=None if spo2 == 0xFF else spo2,
                pulse=None if pulse >= 0xFF else pulse,
                motion=motion,
                vibration=vib,
            ))
        return cls(
            name=name, version=version, mode=raw[1], start=start, duration=duration, interval=interval,
            spo2_avg=raw[17], spo2_min=raw[18], drops_3pct=raw[19], drops_4pct=raw[20],
            seconds_below_90=struct.unpack_from("<H", raw, 22)[0], events_below_90=raw[24],
            percent_below_90=raw[21], o2_score=None if raw[25] == 0xFF else raw[25] / 10,
            steps=struct.unpack_from("<I", raw, 26)[0], samples=samples, raw=bytes(raw),
        )

    @classmethod
    def from_file(cls, path: str | os.PathLike) -> "Recording":
        with open(path, "rb") as f:
            return cls.from_bytes(f.read(), name=os.path.basename(path))

    # ---- derived ----
    @property
    def end(self) -> dt.datetime:
        return self.start + dt.timedelta(seconds=self.duration)

    @property
    def valid_samples(self) -> list[Sample]:
        return [s for s in self.samples if s.valid]

    def pulse_stats(self) -> tuple[Optional[float], Optional[int], Optional[int]]:
        p = [s.pulse for s in self.valid_samples]
        if not p:
            return None, None, None
        return sum(p) / len(p), min(p), max(p)

    def summary(self) -> str:
        avg, lo, hi = self.pulse_stats()
        h, m = divmod(self.duration // 60, 60)
        pulse = f"pulse {avg:.0f} bpm ({lo}-{hi})" if avg is not None else "no valid pulse"
        return (f"{self.start:%Y-%m-%d %H:%M} {h}h{m:02d}m  SpO2 avg {self.spo2_avg}% min {self.spo2_min}%  "
                f"<90%: {self.seconds_below_90}s  drops(4%): {self.drops_4pct}  {pulse}")

    # ---- export ----
    def to_csv(self, path: str | os.PathLike) -> None:
        with open(path, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["time", "spo2", "pulse", "motion", "vibration"])
            for s in self.samples:
                w.writerow([s.time.isoformat(), "" if s.spo2 is None else s.spo2,
                            "" if s.pulse is None else s.pulse, s.motion, s.vibration])
