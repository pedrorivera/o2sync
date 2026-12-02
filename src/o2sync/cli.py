"""Command line interface: ``o2sync scan | info | config | sync | plot | csv | raw | gatt``."""
from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
from pathlib import Path

from . import __version__
from .client import SETTINGS, O2Client, O2Error
from .plot import plot_matplotlib, save_html_report
from .protocol import Cmd
from .recording import Recording, UnsupportedFormat
from .sync import DeviceNotFound, async_sync, find_device, is_oxy_name
from .transport import BackendUnavailable, make_transport


def _load_recordings(paths: list[str]) -> list[Recording]:
    files: list[Path] = []
    for p in map(Path, paths):
        files.extend(sorted(f for f in p.iterdir() if f.is_file()) if p.is_dir() else [p])
    recs = []
    for f in files:
        if f.suffix.lower() in (".csv", ".html", ".png", ".part", ".md", ".json"):
            continue
        try:
            recs.append(Recording.from_file(f))
        except UnsupportedFormat as e:
            print(f"skipping {f}: {e}", file=sys.stderr)
    return recs


async def _resolve(transport, args) -> str:
    if args.address:
        return args.address
    ad = await find_device(transport, args.scan_timeout)
    print(f"found {ad.name} at {ad.address}")
    return ad.address


async def _cmd_scan(args) -> int:
    t = make_transport()
    try:
        for ad in await t.scan(args.scan_timeout):
            if args.all or is_oxy_name(ad.name):
                print(f"{ad.address}  rssi={ad.rssi:>4}  {ad.name}")
    finally:
        await t.close()
    return 0


async def _with_client(args, fn) -> int:
    t = make_transport()
    try:
        address = await _resolve(t, args)
        c = O2Client(t)
        await c.connect(address)
        try:
            await fn(c)
        finally:
            await c.disconnect()
    finally:
        await t.close()
    return 0


async def _cmd_info(args) -> int:
    async def go(c: O2Client):
        print(json.dumps(await c.info(), indent=2))
    return await _with_client(args, go)


def _print_settings(s: dict) -> None:
    onoff = {"1": "on", "0": "off"}
    print(f"SpO2 alert:  {onoff.get(s['spo2_alert'], s['spo2_alert'])}, below {s['spo2_threshold']}%")
    print(f"pulse alert: {onoff.get(s['hr_alert'], s['hr_alert'])}, outside {s['hr_low']}-{s['hr_high']} bpm")
    print(f"vibration:   {s['vibration']}")


async def _cmd_config(args) -> int:
    changes = {k: getattr(args, k) for k in SETTINGS if getattr(args, k, None) is not None}

    async def go(c: O2Client):
        if changes:
            _print_settings(await c.update_settings(**changes))
            print("applied: " + ", ".join(f"{k}={v}" for k, v in changes.items()))
        else:
            _print_settings(await c.settings())
    try:
        return await _with_client(args, go)
    except O2Error as e:
        print(e, file=sys.stderr)
        return 1


def _onoff(s: str) -> bool:
    if s.lower() in ("on", "1", "yes", "true"):
        return True
    if s.lower() in ("off", "0", "no", "false"):
        return False
    raise argparse.ArgumentTypeError("expected on or off")


def _int_range(lo: int, hi: int):
    def parse(s: str) -> int:
        v = int(s)
        if not lo <= v <= hi:
            raise argparse.ArgumentTypeError(f"must be between {lo} and {hi}")
        return v
    return parse


async def _cmd_raw(args) -> int:
    async def go(c: O2Client):
        payload = bytes.fromhex(args.payload) if args.payload else b""
        resp = await c.request(int(args.cmd, 16), args.block, payload)
        print(resp.hex())
        try:
            print(resp.rstrip(b"\0").decode("ascii"))
        except UnicodeDecodeError:
            pass
    if int(args.cmd, 16) == 0x18:
        print("refusing to send 0x18 (factory reset)", file=sys.stderr)
        return 2
    return await _with_client(args, go)


async def _cmd_gatt(args) -> int:
    t = make_transport()
    try:
        print(await t.gatt_dump(await _resolve(t, args)))
    finally:
        await t.close()
    return 0


async def _cmd_sync(args) -> int:
    res = await async_sync(
        args.out, address=args.address, set_time=not args.no_set_time, skip_existing=not args.force,
        scan_timeout=args.scan_timeout, report=print)
    print(f"{len(res.downloaded)} new, {len(res.skipped)} already present -> {Path(args.out).resolve()}")
    if args.csv:
        for rec, path in zip(res.downloaded, res.paths):
            rec.to_csv(path.with_suffix(".csv"))
    if args.report:
        recs = _load_recordings([args.out])
        out = Path(args.out) / "report.html"
        save_html_report(recs, out)
        print(f"report: {out.resolve()}")
    return 0


def _cmd_plot(args) -> int:
    recs = _load_recordings(args.files)
    if not recs:
        print("no recordings found", file=sys.stderr)
        return 1
    if args.png:
        for rec in recs:
            out = Path(args.png) / f"{rec.start:%Y%m%d_%H%M%S}.png"
            out.parent.mkdir(parents=True, exist_ok=True)
            plot_matplotlib(rec, out)
            print(out)
    else:
        save_html_report(recs, args.output)
        print(Path(args.output).resolve())
    return 0


def _cmd_csv(args) -> int:
    for rec in _load_recordings(args.files):
        out = Path(args.outdir or ".") / f"{rec.name or rec.start.strftime('%Y%m%d%H%M%S')}.csv"
        rec.to_csv(out)
        print(f"{out}  ({rec.summary()})")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="o2sync", description="Sync and plot Wellue/Viatom O2 oximeter recordings over BLE")
    ap.add_argument("--version", action="version", version=__version__)
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def ble(p):
        p.add_argument("--address", "-a", help="device BLE address (default: scan for an O2 device)")
        p.add_argument("--scan-timeout", type=float, default=15.0)
        return p

    p = ble(sub.add_parser("scan", help="list nearby oximeters"))
    p.add_argument("--all", action="store_true", help="show every BLE device")
    ble(sub.add_parser("info", help="print device info JSON"))
    ble(sub.add_parser("gatt", help="dump the GATT table"))
    p = ble(sub.add_parser("config", help="show or change alert settings (no options = show)"))
    p.add_argument("--spo2-alert", dest="spo2_alert", type=_onoff, metavar="on|off", help="low-SpO2 alert")
    p.add_argument("--spo2-threshold", dest="spo2_threshold", type=_int_range(70, 99), metavar="PCT",
                   help="alert when SpO2 drops below this")
    p.add_argument("--hr-alert", dest="hr_alert", type=_onoff, metavar="on|off", help="pulse-rate alert")
    p.add_argument("--hr-low", dest="hr_low", type=_int_range(30, 250), metavar="BPM")
    p.add_argument("--hr-high", dest="hr_high", type=_int_range(30, 250), metavar="BPM")
    p.add_argument("--vibration", type=_int_range(0, 100), metavar="LEVEL", help="vibration strength (device default 60)")
    p = ble(sub.add_parser("raw", help="send a raw protocol command (exploration)"))
    p.add_argument("cmd", help="command byte in hex, e.g. 14")
    p.add_argument("--block", type=int, default=0)
    p.add_argument("--payload", help="payload hex")
    p = ble(sub.add_parser("sync", help="download new recordings"))
    p.add_argument("--out", "-o", default="recordings")
    p.add_argument("--no-set-time", action="store_true", help="do not correct the device clock")
    p.add_argument("--force", action="store_true", help="re-download files that already exist")
    p.add_argument("--csv", action="store_true", help="also write a .csv next to each new file")
    p.add_argument("--report", action="store_true", help="write recordings/report.html afterwards")
    p = sub.add_parser("plot", help="HTML report (default) or PNGs of recordings")
    p.add_argument("files", nargs="+", help="recording files or directories")
    p.add_argument("--output", "-o", default="report.html")
    p.add_argument("--png", metavar="DIR", help="write one PNG per recording with matplotlib instead")
    p = sub.add_parser("csv", help="convert recordings to CSV")
    p.add_argument("files", nargs="+")
    p.add_argument("--outdir")

    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    try:
        if args.cmd == "plot":
            return _cmd_plot(args)
        if args.cmd == "csv":
            return _cmd_csv(args)
        return asyncio.run({"scan": _cmd_scan, "info": _cmd_info, "gatt": _cmd_gatt,
                            "raw": _cmd_raw, "sync": _cmd_sync, "config": _cmd_config}[args.cmd](args))
    except (DeviceNotFound, BackendUnavailable) as e:
        print(e, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
