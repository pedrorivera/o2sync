"""One-call download of new recordings from a Wellue/Viatom O2 oximeter."""
from __future__ import annotations

import asyncio
import datetime as dt
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from .client import O2Client, parse_device_time
from .recording import Recording, UnsupportedFormat
from .transport import Advertisement, Transport, make_transport

log = logging.getLogger(__name__)

# Device-name prefixes of oximeters that speak the "Oxy" protocol. "O2M" = Checkme O2 Max,
# "Band-WU" = Checkme O2 Ultra.
OXY_NAME_PREFIXES = ("O2M", "Band-WU", "O2Ring", "O2 ", "Checkme_O2", "CheckO2", "SleepU", "SleepO2", "WearO2",
                     "KidsO2", "BabyO2", "Oxylink")

Reporter = Callable[[str], None]


class DeviceNotFound(RuntimeError):
    pass


@dataclass
class SyncResult:
    address: str
    device_info: dict
    clock_offset: Optional[dt.timedelta]  # device clock minus host clock, before any correction
    clock_set: bool
    downloaded: list[Recording] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)  # already present locally
    paths: list[Path] = field(default_factory=list)

    @property
    def recordings(self) -> list[Recording]:
        return self.downloaded


def is_oxy_name(name: str) -> bool:
    return any(name.startswith(p) for p in OXY_NAME_PREFIXES)


async def find_device(transport: Transport, timeout: float = 15.0, name: Optional[str] = None) -> Advertisement:
    ads = await transport.scan(timeout)
    for ad in ads:
        if (name and ad.name == name) or (not name and is_oxy_name(ad.name)):
            return ad
    want = f"named {name!r}" if name else "with an O2 oximeter name"
    raise DeviceNotFound(f"no BLE device {want} found in {timeout:g}s. Wake the oximeter (press its button), "
                         "keep it close, and close the ViHealth app on your phone (only one connection is allowed).")


async def async_sync(
    out_dir: str | os.PathLike = "recordings",
    *,
    address: Optional[str] = None,
    set_time: bool = True,
    skip_existing: bool = True,
    scan_timeout: float = 15.0,
    transport: Optional[Transport] = None,
    report: Optional[Reporter] = None,
) -> SyncResult:
    """Connect to the oximeter, optionally set its clock, and download recordings not yet in ``out_dir``.

    Files are saved under their device name (``yyyyMMddHHmmss``, no extension), the raw format that tools such
    as OSCAR import. Nothing is ever deleted from the device.
    """
    say = report or (lambda msg: log.info("%s", msg))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    transport = transport or make_transport()
    try:
        if address is None:
            say(f"scanning for {scan_timeout:g}s ...")
            ad = await find_device(transport, scan_timeout)
            address = ad.address
            say(f"found {ad.name} at {ad.address} (rssi {ad.rssi})")
        client = O2Client(transport)
        await client.connect(address)
        try:
            info = await client.info()
            offset = None
            if "CurTIME" in info:
                offset = parse_device_time(info["CurTIME"]) - dt.datetime.now().replace(microsecond=0)
            say(f"connected: model {info.get('Model')} fw {info.get('SoftwareVer')} battery {info.get('CurBAT')}")
            clock_set = False
            if set_time and offset is not None and abs(offset) > dt.timedelta(seconds=2):
                await client.set_time()
                clock_set = True
                say(f"device clock was off by {_fmt_offset(offset)}; set to host time")
            result = SyncResult(address, info, offset, clock_set)

            names = [f for f in info.get("FileList", "").split(",") if f]
            say(f"{len(names)} file(s) on device")
            for name in names:
                path = out / _safe_name(name)
                if skip_existing and path.exists():
                    result.skipped.append(name)
                    continue
                data = await client.read_file(name)
                tmp = path.with_suffix(path.suffix + ".part")
                tmp.write_bytes(data)
                tmp.replace(path)
                result.paths.append(path)
                try:
                    rec = Recording.from_bytes(data, name=name)
                    result.downloaded.append(rec)
                    say(f"downloaded {name}: {rec.summary()}")
                except UnsupportedFormat as e:
                    say(f"downloaded {name} ({len(data)} bytes) but could not parse it: {e}")
            return result
        finally:
            await client.disconnect()
    finally:
        await transport.close()


def sync(out_dir: str | os.PathLike = "recordings", **kwargs) -> SyncResult:
    """Blocking wrapper around :func:`async_sync`."""
    return asyncio.run(async_sync(out_dir, **kwargs))


def _safe_name(name: str) -> str:
    return "".join(c if c.isalnum() or c in "._-" else "_" for c in name) or "unnamed"


def _fmt_offset(td: dt.timedelta) -> str:
    s = int(td.total_seconds())
    sign = "+" if s >= 0 else "-"
    s = abs(s)
    return f"{sign}{s // 3600}h{s % 3600 // 60:02d}m{s % 60:02d}s"
