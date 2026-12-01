"""Transport on top of bleak (Linux/BlueZ, macOS, Windows when its WinRT module may load)."""
from __future__ import annotations

from . import Advertisement, NotifyCallback


class BleakTransport:
    def __init__(self, connect_timeout: float = 20.0):
        self.connect_timeout = connect_timeout
        self._client = None
        self._devices: dict = {}

    async def scan(self, timeout: float) -> list[Advertisement]:
        from bleak import BleakScanner

        found = await BleakScanner.discover(timeout=timeout, return_adv=True)
        out = []
        for dev, adv in found.values():
            self._devices[dev.address.upper()] = dev
            out.append(Advertisement(dev.address.upper(), adv.local_name or dev.name or "", adv.rssi))
        return sorted(out, key=lambda a: -a.rssi)

    async def connect(self, address: str) -> None:
        from bleak import BleakClient

        # Reuse the BLEDevice from a previous scan when we have it (faster, required on some BlueZ setups).
        target = self._devices.get(address.upper(), address)
        self._client = BleakClient(target, timeout=self.connect_timeout)
        await self._client.connect()

    async def start_notify(self, char_uuid: str, callback: NotifyCallback) -> None:
        await self._require().start_notify(char_uuid, lambda _c, data: callback(bytes(data)))

    async def write(self, char_uuid: str, data: bytes) -> None:
        await self._require().write_gatt_char(char_uuid, data, response=False)

    async def disconnect(self) -> None:
        client, self._client = self._client, None
        if client is not None and client.is_connected:
            await client.disconnect()

    async def close(self) -> None:
        await self.disconnect()

    def _require(self):
        if self._client is None:
            raise RuntimeError("not connected")
        return self._client

    async def gatt_dump(self, address: str) -> str:
        if self._client is None or not self._client.is_connected:
            await self.connect(address)
        client = self._require()
        lines = [f"Address: {client.address}"]
        for svc in client.services:
            lines.append(f"[Service] {svc.uuid}")
            for ch in svc.characteristics:
                line = f"  [Char] {ch.uuid}  ({','.join(ch.properties)})"
                if "read" in ch.properties:
                    try:
                        line += f"  value={(await client.read_gatt_char(ch)).hex()}"
                    except Exception as e:  # noqa: BLE001
                        line += f"  read failed: {e}"
                lines.append(line)
        return "\n".join(lines)
