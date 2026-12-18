import datetime as dt

import pytest

from fakes import make_v5, make_v6
from o2sync import Recording, UnsupportedFormat, html_report


def test_parse_v5():
    rec = Recording.from_bytes(make_v5(), name="20261202053700")
    assert rec.version == 5 and rec.interval == 2.0 and rec.duration == 24
    assert rec.start == dt.datetime(2026, 12, 2, 5, 37)
    assert len(rec.samples) == 12 and len(rec.valid_samples) == 10
    assert rec.samples[1].time == rec.start + dt.timedelta(seconds=2)
    assert rec.samples[-1].spo2 is None and rec.samples[-1].pulse is None
    assert rec.spo2_avg == 97 and rec.o2_score is None
    assert rec.pulse_stats() == (72, 72, 72)


def test_parse_v6():
    rec = Recording.from_bytes(make_v6(), name="20261217223022")
    assert rec.version == 6 and rec.interval == 1.0 and rec.duration == 11
    assert rec.start == dt.datetime(2026, 12, 17, 22, 30, 22)
    assert len(rec.samples) == 11 and len(rec.valid_samples) == 9
    assert rec.samples[1].time == rec.start + dt.timedelta(seconds=1)
    first, reminder, last = rec.samples[0], rec.samples[8], rec.samples[-1]
    assert (first.spo2, first.pulse, first.motion, first.vibration) == (94, 85, 4, 0)  # motion stored in half units
    assert (reminder.spo2, reminder.pulse, reminder.motion, reminder.vibration) == (89, 89, 0, 1)
    assert last.spo2 is None and last.pulse is None
    assert rec.spo2_min == 89 and rec.o2_score is None


def test_parse_ultra_4s_mode_has_version_3_and_3_byte_records():
    # as on a real Checkme O2 Ultra: 163 records, 652 s, version byte 3, sensor off for three samples
    samples = [(95, 80, 0)] * 109 + [(0xFF, 0xFF, 1)] * 3 + [(83, 91, 1)] + [(96, 78, 4)] * 50
    raw = make_v6(samples=samples, interval=4)
    assert raw[0] == 3 and len(raw) == 529
    rec = Recording.from_bytes(raw)
    assert rec.version == 3 and rec.interval == 4.0 and rec.duration == 652 and len(rec.samples) == 163
    assert rec.samples[-1].time == rec.start + dt.timedelta(seconds=648)
    assert [s.spo2 for s in rec.samples[108:113]] == [95, None, None, None, 83]
    assert rec.samples[110].motion == 2 and rec.samples[-1].motion == 8 and rec.samples[-1].pulse == 78


def test_version_3_with_5_byte_records_still_parses():
    rec = Recording.from_bytes(bytes([3]) + make_v5(interval=4)[1:])
    assert rec.version == 3 and rec.interval == 4.0 and len(rec.samples) == 12
    assert rec.samples[0].pulse == 72 and rec.samples[-1].spo2 is None


def test_v6_csv(tmp_path):
    p = tmp_path / "r.csv"
    Recording.from_bytes(make_v6()).to_csv(p)
    lines = p.read_text().splitlines()
    assert lines[1] == "2026-12-17T22:30:22,94,85,4,0"
    assert lines[9] == "2026-12-17T22:30:30,89,89,0,1"
    assert lines[-1].endswith(",,,0,0")


def test_below_90_header_fields():
    # bytes 19..25 copied from a real Checkme O2 Max recording: 8 3%-drops, 5 4%-drops, 1 %, 50 s, 5 events
    raw = bytearray(make_v5())
    raw[19:26] = bytes([8, 5, 1, 50, 0, 5, 0xFF])
    rec = Recording.from_bytes(bytes(raw))
    assert (rec.drops_3pct, rec.drops_4pct) == (8, 5)
    assert (rec.percent_below_90, rec.seconds_below_90, rec.events_below_90) == (1, 50, 5)


def test_rejects_garbage():
    with pytest.raises(UnsupportedFormat):
        Recording.from_bytes(b"\x07" + bytes(60))
    with pytest.raises(UnsupportedFormat):
        Recording.from_bytes(b"\x04" + bytes(60))
    with pytest.raises(UnsupportedFormat):
        Recording.from_bytes(b"short")


def test_csv_roundtrip(tmp_path):
    rec = Recording.from_bytes(make_v5())
    p = tmp_path / "r.csv"
    rec.to_csv(p)
    lines = p.read_text().splitlines()
    assert lines[0] == "time,spo2,pulse,motion,vibration"
    assert lines[1].startswith("2026-12-02T05:37:00,97,72")
    assert lines[-1].endswith(",,,0,0")


def test_html_report_has_gaps_for_invalid():
    samples = [(96, 70, 1, 0)] * 5 + [(0xFF, 0xFFFF, 0, 0)] * 3 + [(95, 75, 0, 0)] * 5
    rec = Recording.from_bytes(make_v5(samples=samples))
    page = html_report([rec])
    assert page.count('<polyline class="spo2"') == 2  # split by the invalid stretch
    assert "SpO₂ min" in page and "prefers-color-scheme: dark" in page
