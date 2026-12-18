import asyncio
import datetime as dt

import pytest

from fakes import FakeOximeter, make_v5, make_v6
from o2sync import DeviceStatusError, O2Client, async_sync
from o2sync.protocol import Cmd

BIG = make_v5(samples=[(96, 60 + i % 30, i % 5, 0) for i in range(1000)])  # 5040 bytes -> 10 chunks


def run(coro):
    return asyncio.run(coro)


def test_sync_downloads_sets_clock_and_skips_existing(tmp_path):
    dev = FakeOximeter({"20261202053700": make_v5(), "20261203010000": BIG})
    res = run(async_sync(tmp_path, transport=dev, report=lambda m: None))
    assert res.address == dev.address
    assert res.clock_set and abs(res.clock_offset - dt.timedelta(hours=7)) < dt.timedelta(seconds=5)
    assert "SetTIME" in dev.config_log[0]
    assert [r.name for r in res.downloaded] == ["20261202053700", "20261203010000"]
    assert (tmp_path / "20261203010000").read_bytes() == BIG
    assert dev.closed and not dev.connected
    assert dev.commands.count(Cmd.READ_CONTENT) == 1 + 10

    # second run: clock already right, files already present
    res2 = run(async_sync(tmp_path, transport=dev, report=lambda m: None))
    assert not res2.clock_set and res2.downloaded == [] and len(res2.skipped) == 2


def test_no_set_time(tmp_path):
    dev = FakeOximeter({})
    res = run(async_sync(tmp_path, transport=dev, set_time=False, report=lambda m: None))
    assert not res.clock_set and dev.config_log == []


def test_retry_after_lost_response():
    dev = FakeOximeter({}, drop_first_response=True)

    async def go():
        c = O2Client(dev, timeout=0.2)
        await c.connect(dev.address)
        return await c.info()

    assert run(go())["Model"] == "1642"
    assert dev.commands == [Cmd.INFO, Cmd.INFO]


def test_device_error_status():
    dev = FakeOximeter({})

    async def go():
        c = O2Client(dev, timeout=1)
        await c.connect(dev.address)
        await c.read_file("nope")

    with pytest.raises(DeviceStatusError):
        run(go())


def test_sync_finds_checkme_o2_ultra_and_parses_v6(tmp_path):
    dev = FakeOximeter({"20261217223022": make_v6()}, name="Band-WU 1234")
    res = run(async_sync(tmp_path, transport=dev, report=lambda m: None))
    assert [r.version for r in res.downloaded] == [6]
    assert (tmp_path / "20261217223022").read_bytes() == make_v6()
