# Checkme O2 Max — BLE protocol notes

Status: **verified** = tested on a real Checkme O2 Max · **unverified** = from other sources, not yet tested.

## Device (verified)
- Advertises as `O2M <last 6 of SN>`, e.g. `O2M 804332` @ `ED:6C:6C:1A:D7:15`. No pairing/bonding needed.
- INFO: Model `1642`, SW `1.7.1`, HW `AA`, bootloader `0.1.0.0`, **FileVer `5`**, SPCPVer `1.10`.
- Only one central at a time — close ViHealth on the phone. Advertises briefly after waking.

## GATT (verified)
| Service | Characteristic | Props | Use |
|---|---|---|---|
| `14839ac4-7d7e-415c-9a42-167340cf2339` | `8b00ace7-eb0b-49b0-bbe9-9aee0a26e1a3` | WriteWithoutResponse | **Oxy command write** |
| | `0734594a-a8e7-4b1a-a6b1-cd5243059a57` | Notify | **Oxy responses** |
| `e8fb0001-a14b-98f9-831b-4e2941d01248` | `e8fb0002…` / `e8fb0003…` | WriteNoResp / Notify | "OxyII" protocol (other models); unexplored |
| `0000fe59` (Nordic DFU) | `8ec90003-…` | Write, Indicate | **Firmware update — never write** |
| `180d` Heart Rate, `180f` Battery, `180a` Device Info, `1800`/`1801` | standard | | |

## Framing (verified, request and response)
Request, little-endian: `AA | cmd | cmd^FF | block u16 | len u16 | payload | crc8`
Response: `55 | status | status^FF | block u16 | len u16 | payload | crc8` (status 0 = OK).
Responses span multiple notifications (INFO = 2 notifications, 468 bytes total); reassemble until `len + 8` bytes.
CRC-8: poly 0x07, init 0, no reflection, no xorout, over all preceding bytes. See `src/o2sync/protocol.py`.

## Commands
| Op | Name | Status |
|---|---|---|
| 0x14 | INFO → JSON (incl. `FileList`, comma-separated) | verified |
| 0x16 | CONFIG, JSON payload e.g. `{"SetTIME":"YYYY-MM-DD,HH:MM:SS"}` (local time) — frame is 41 bytes, sent in 20-byte writes | verified |
| 0x16 | CONFIG `{"SetOxiSwitch":"0"}` turns the low-SpO2 alert off; INFO `OxiSwitch` reads back `"0"` | verified |
| 0x16 | CONFIG `{"SetOxiThr":"90"}` (SpO2 alert threshold, as a string) — accepted; INFO `CurOxiThr` reads it | verified (same value only) |
| 0x16 | CONFIG `SetHRSwitch` / `SetHRLowThr` / `SetHRHighThr` / `SetMotor` ↔ INFO `HRSwitch` / `HRLowThr` / `HRHighThr` / `CurMotor` | unverified |
| 0x03 | READ_START, payload = filename + `\0` → u32 file size | verified |
| 0x04 | READ_CONTENT, header `block` = chunk index 0,1,2… → 512-byte chunks (last one shorter) | verified |
| 0x05 | READ_END | verified |
| 0x17 / 0x1B | live sensors / live data + waveform | unverified |
| 0x15 | PING | unverified |
| 0x18 | FACTORY RESET — **do not send** | unverified |

## Recording file format — FileVer 5 (verified on a 30-min and a 56-min recording; parser: `src/o2sync/recording.py`)
- Filenames in `FileList` are `yyyyMMddHHmmss` (start time in **device clock**), no prefix, no extension.
- 40-byte little-endian header:

| Off | Field | Example |
|---|---|---|
| 0 | version u8 (=5) | `05` |
| 1 | mode u8 (0 = sleep) | `00` |
| 2 | year u16, then month, day, hour, min, sec u8 | 2026-12-02 05:37:00 |
| 9 | file size u32 — equals the real size in v5 | 4600 |
| 13 | duration s u16 | 1824 |
| 17/18 | SpO2 avg / min | 97 / 95 (matches samples) |
| 19/20 | 3 % / 4 % drop events | 0 / 0 |
| 21 | % of time < 90 % (rounded down) | 1 (1.5 %) |
| 22 | seconds < 90 % u16 | 50 (= 25 samples × 2 s) |
| 24 | events (separate dips) < 90 % | 5 |
| 25 | "O2 score" ×10 — `0xFF` here, likely "not computed" for a short recording | — |
| 26 | steps u32 | 0 |
| 30 | average pulse (matches the samples' mean in two recordings) | 0x47 = 71, 0x23 = 35 |

- Records: 5 bytes from offset 40: `spo2 u8, pulse u16, motion u8, vibration u8`. Invalid = spo2 `0xFF`, pulse `0xFFFF`
  (the last 5 records, after the finger came off). Interval = duration / records = **2.0 s**, no duplicate pairs.

## Windows note
Smart App Control initially blocked bleak's unsigned `winrt` extension on this PC and allowed it later, presumably
after a reputation lookup. Working versions are pinned in `constraints.txt`. (An earlier in-memory-compiled C# WinRT
fallback was removed in favour of bleak only.)

## Open items
- Device clock was ~7 h ahead; set to PC local time on 2026-12-01 23:08. Recording `20261202053700` was made
  before that, so its real start is ≈ 2026-12-01 22:38 local (device was +6:59 ahead). Future files should be correct.
- Files remain on the device after download (verified: downloaded the same file 3×, byte-identical, via bleak and the former C# bridge).
- Storage is a rolling buffer: the device drops the oldest recordings itself (per the user). No delete command
  is known or needed, but recordings must be synced before they roll out.
- Unverified: 4 s interval mode,
  live data (0x1B), behaviour with many/long files, OxyII service `e8fb0001`.
