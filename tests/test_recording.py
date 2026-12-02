import datetime as dt

import pytest

from fakes import make_v5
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
