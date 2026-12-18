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

## Checkme O2 Ultra (verified on one device, macOS / bleak)
- Advertises as `Band-WU <last 4 of SN>`, e.g. `Band-WU 1234`. Same GATT table and the same Oxy service as the O2 Max;
  INFO, CONFIG `SetTIME`, READ_START / READ_CONTENT / READ_END work unchanged.
- INFO: Model `1642` (same as the O2 Max), SW `0.0.0`, HW `AA`, bootloader `1.0.2.0`, SPCPVer `1.10`.
  **INFO reports FileVer `5`, but the files it writes start with `06` (1 s mode) or `03` (4 s mode)** — see below.
  Extra keys not seen on the O2 Max INFO above: `CurBuzzer`, `LightingMode`.
- Per the vendor manual: stores 4 recordings (the 5th overwrites the oldest), does not save recordings shorter
  than 1 minute, sampling interval selectable 1 s / 4 s.

## Recording file format — Checkme O2 Ultra (verified on an 8 h 20 min and a 4 min recording at 1 s, and an 11 min recording at 4 s; parser: `src/o2sync/recording.py`)
- **The version byte does not identify the layout.** The Ultra writes `06` in 1 s mode and `03` in 4 s mode, both
  with the 3-byte records below; `03` is otherwise the 5-byte layout. The parser picks the record size (3 or 5) for
  which duration / records is 1, 2 or 4 s — exactly one of the two fits for every file seen so far.
- Same filenames and the same 40-byte header as FileVer 5. Checked against the ViHealth app's summary screen for the
  same recording: file size (9), duration (13), SpO2 avg / min (17/18), 3 % / 4 % drops (19/20), % and seconds
  < 90 % (21, 22), O2 score ×10 (25; `0xFF` on the 4-minute recording) and average pulse (30) all match.
  Byte 30 is the mean pulse **truncated**, not rounded (samples' mean 77.94 → stored and shown as 77).
- Records: **3 bytes** from offset 40: `spo2 u8, pulse u8, flags u8`. Invalid = spo2 `0xFF`, pulse `0xFF`
  (after the sensor came off; also three samples each time it was taken off and put back mid-recording in the
  4 s file). Interval = duration / records = **1.0 s** or **4.0 s**; duration is exactly records × interval.
- `flags` bits 0–6: motion. ViHealth's CSV export shows exactly twice the stored value, so the parser doubles it.
  `flags` bit 7: "O2 Reminder" (low-SpO2 vibration) fired on this sample; reported as `vibration` = 1.
- Compared with ViHealth's CSV exports of all three recordings (29 996, 265 and 163 rows): every row identical in
  time, SpO2, pulse, motion and O2 Reminder. ViHealth, like the parser, stamps row *i* as start + *i* × interval.
- Unverified: where the "PR Reminder" (pulse-rate alert) flag is stored — possibly `flags` bit 6; no recording with
  one has been examined, and if it is bit 6 the motion value would be off for that sample. Whether ViHealth also
  doubles motion for FileVer 5.
- Timing oddity, unexplained: two short recordings made back to back carry overlapping times (10:14:03 + 265 s and
  10:16:41 + 652 s) although the device clock matched the host at both syncs; ViHealth shows the same overlap. In
  the second one the sensor was off the finger for about a minute, twice, but only three invalid samples (12 s)
  were stored each time, so off-finger time may not be recorded in full.
- Seen once: the device buzzed during a short recording whose file has no reminder flag set, so not every
  vibration is necessarily logged.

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
