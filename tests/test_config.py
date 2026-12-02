import asyncio

import pytest

from fakes import FakeOximeter
from o2sync import O2Client
from o2sync.client import O2Error


async def _client(dev):
    c = O2Client(dev, timeout=1)
    await c.connect(dev.address)
    return c


def test_read_settings():
    dev = FakeOximeter({})

    async def go():
        return await (await _client(dev)).settings()

    s = asyncio.run(go())
    assert s["spo2_alert"] == "1" and s["spo2_threshold"] == "90" and s["vibration"] == "60"


def test_update_settings_sends_one_config_each_and_verifies():
    dev = FakeOximeter({})

    async def go():
        return await (await _client(dev)).update_settings(spo2_alert=False, spo2_threshold=88)

    s = asyncio.run(go())
    assert dev.config_log == [{"SetOxiSwitch": "0"}, {"SetOxiThr": "88"}]
    assert s["spo2_alert"] == "0" and s["spo2_threshold"] == "88"


def test_update_settings_detects_ignored_value():
    dev = FakeOximeter({})
    dev.ignored_keys.add("SetOxiThr")

    async def go():
        await (await _client(dev)).update_settings(spo2_threshold=85)

    with pytest.raises(O2Error, match="spo2_threshold"):
        asyncio.run(go())


def test_update_settings_rejects_unknown_name():
    async def go():
        await (await _client(FakeOximeter({}))).update_settings(buzzer=10)

    with pytest.raises(ValueError):
        asyncio.run(go())
