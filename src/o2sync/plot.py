"""Plotting: a dependency-free HTML/SVG report, and an optional matplotlib PNG renderer."""
from __future__ import annotations

import datetime as dt
import html
import math
import os
from typing import Iterable, Optional, Sequence

from .recording import Recording, Sample

# ---------------------------------------------------------------- SVG

_W = 960
_LEFT, _RIGHT = 46, 14
_PANELS = (  # (key, title, height)
    ("spo2", "SpO₂ (%)", 200),
    ("pulse", "Pulse (bpm)", 160),
    ("motion", "Motion", 50),
)
_GAP = 30
_TOP = 22
_BOTTOM = 26


def _nice_ticks(lo: float, hi: float, target: int = 5) -> list[float]:
    span = max(hi - lo, 1e-9)
    raw = span / target
    mag = 10 ** math.floor(math.log10(raw))
    step = min((m * mag for m in (1, 2, 5, 10)), key=lambda s: abs(span / s - target))
    first = math.ceil(lo / step) * step
    out, v = [], first
    while v <= hi + 1e-9:
        out.append(round(v, 6))
        v += step
    return out


def _time_ticks(rec: Recording) -> list[float]:
    """Seconds from start for ticks on round clock times."""
    dur = max(rec.duration, 1)
    for step in (60, 120, 300, 600, 900, 1800, 3600, 7200, 10800):
        if dur / step <= 9:
            break
    first = step - (rec.start.minute * 60 + rec.start.second) % step
    if first == step:
        first = 0
    return [t for t in range(int(first), int(dur) + 1, step)]


def _segments(samples: Sequence[Sample], attr: str) -> list[list[tuple[float, int]]]:
    segs: list[list[tuple[float, int]]] = []
    cur: list[tuple[float, int]] = []
    t0 = samples[0].time if samples else None
    for s in samples:
        v = getattr(s, attr)
        if v is None:
            if cur:
                segs.append(cur)
                cur = []
            continue
        cur.append(((s.time - t0).total_seconds(), v))
    if cur:
        segs.append(cur)
    return segs


def recording_svg(rec: Recording) -> str:
    plot_w = _W - _LEFT - _RIGHT
    height = _TOP + sum(h for _, _, h in _PANELS) + _GAP * (len(_PANELS) - 1) + _BOTTOM
    dur = max(rec.duration, 1)

    def x(t: float) -> float:
        return _LEFT + t / dur * plot_w

    valid = rec.valid_samples
    spo2_vals = [s.spo2 for s in valid] or [95]
    pulse_vals = [s.pulse for s in valid] or [60]
    ranges = {
        "spo2": (min(85, 5 * math.floor((min(spo2_vals) - 1) / 5)), 100),
        "pulse": (10 * math.floor((min(pulse_vals) - 5) / 10), 10 * math.ceil((max(pulse_vals) + 5) / 10)),
        "motion": (0, max(10, max((s.motion for s in rec.samples), default=0))),
    }

    parts = [f'<svg class="o2plot" viewBox="0 0 {_W} {height}" xmlns="http://www.w3.org/2000/svg" '
             f'role="img" aria-label="SpO2 and pulse for recording starting {rec.start:%Y-%m-%d %H:%M}">']
    ticks_t = _time_ticks(rec)
    y0 = _TOP
    for key, title, h in _PANELS:
        lo, hi = ranges[key]

        def y(v: float, lo=lo, hi=hi, y0=y0, h=h) -> float:
            return y0 + h - (v - lo) / (hi - lo) * h

        parts.append(f'<text class="title" x="{_LEFT}" y="{y0 - 7}">{html.escape(title)}</text>')
        parts.append(f'<rect class="frame" x="{_LEFT}" y="{y0}" width="{plot_w}" height="{h}"/>')
        for t in ticks_t:
            parts.append(f'<line class="grid" x1="{x(t):.1f}" x2="{x(t):.1f}" y1="{y0}" y2="{y0 + h}"/>')
        if key != "motion":
            for v in _nice_ticks(lo, hi, 4 if key == "pulse" else 5):
                if lo <= v <= hi:
                    parts.append(f'<line class="grid" x1="{_LEFT}" x2="{_LEFT + plot_w}" y1="{y(v):.1f}" y2="{y(v):.1f}"/>')
                    parts.append(f'<text class="axis" x="{_LEFT - 6}" y="{y(v) + 4:.1f}" text-anchor="end">{v:g}</text>')
        if key == "spo2" and lo < 90:
            parts.append(f'<line class="thr" x1="{_LEFT}" x2="{_LEFT + plot_w}" y1="{y(90):.1f}" y2="{y(90):.1f}"/>')
        if key == "motion":
            t0 = rec.samples[0].time if rec.samples else rec.start
            bars = "".join(
                f"M{x((s.time - t0).total_seconds()):.1f},{y0 + h}V{y(min(s.motion, hi)):.1f}"
                for s in rec.samples if s.motion)
            if bars:
                parts.append(f'<path class="motion" d="{bars}"/>')
        else:
            for seg in _segments(rec.samples, key):
                if len(seg) == 1:
                    t, v = seg[0]
                    parts.append(f'<circle class="{key}" cx="{x(t):.1f}" cy="{y(v):.1f}" r="1.5"/>')
                    continue
                pts = " ".join(f"{x(t):.1f},{y(v):.1f}" for t, v in seg)
                parts.append(f'<polyline class="{key}" points="{pts}"/>')
        y0 += h + _GAP
    axis_y = y0 - _GAP + 16
    for t in ticks_t:
        label = (rec.start + dt.timedelta(seconds=t)).strftime("%H:%M")
        parts.append(f'<text class="axis" x="{x(t):.1f}" y="{axis_y}" text-anchor="middle">{label}</text>')
    parts.append("</svg>")
    return "".join(parts)


_CSS = """
:root { --bg:#ffffff; --fg:#1d2330; --muted:#667085; --grid:#e6e8ec; --frame:#c9ced6;
        --spo2:#2563eb; --pulse:#d9480f; --motion:#94a3b8; --thr:#dc2626; --card:#f6f7f9; }
@media (prefers-color-scheme: dark) { :root { --bg:#14171c; --fg:#e6e9ee; --muted:#9aa3b2; --grid:#262b33;
        --frame:#3a414c; --spo2:#6ea2ff; --pulse:#ff8a50; --motion:#64748b; --thr:#f87171; --card:#1c2027; } }
body { background:var(--bg); color:var(--fg); font:15px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;
       margin:0 auto; max-width:1000px; padding:24px 16px 48px; }
h1 { font-size:22px; margin:0 0 4px; } .sub { color:var(--muted); margin:0 0 24px; }
section { margin:0 0 36px; } h2 { font-size:17px; margin:0 0 8px; }
.stats { display:flex; flex-wrap:wrap; gap:8px; margin:0 0 12px; padding:0; list-style:none; }
.stats li { background:var(--card); border-radius:8px; padding:6px 10px; }
.stats b { font-variant-numeric:tabular-nums; } .stats span { color:var(--muted); font-size:13px; margin-right:6px; }
svg.o2plot { width:100%; height:auto; display:block; }
svg.o2plot text { font:12px system-ui,sans-serif; fill:var(--muted); font-variant-numeric:tabular-nums; }
svg.o2plot text.title { fill:var(--fg); font-weight:600; }
svg.o2plot .frame { fill:none; stroke:var(--frame); } svg.o2plot .grid { stroke:var(--grid); }
svg.o2plot .thr { stroke:var(--thr); stroke-dasharray:4 4; }
svg.o2plot polyline { fill:none; stroke-width:1.4; stroke-linejoin:round; }
svg.o2plot .spo2 { stroke:var(--spo2); fill:var(--spo2); } svg.o2plot polyline.spo2 { fill:none; }
svg.o2plot .pulse { stroke:var(--pulse); fill:var(--pulse); } svg.o2plot polyline.pulse { fill:none; }
svg.o2plot .motion { stroke:var(--motion); stroke-width:1.5; }
"""


def _stats_html(rec: Recording) -> str:
    avg, lo, hi = rec.pulse_stats()
    h, m = divmod(rec.duration // 60, 60)
    items = [
        ("Duration", f"{h}h {m:02d}m"),
        ("SpO₂ avg", f"{rec.spo2_avg}%"),
        ("SpO₂ min", f"{rec.spo2_min}%"),
        ("Time <90%", f"{rec.seconds_below_90 // 60}m {rec.seconds_below_90 % 60:02d}s"),
        ("Drops ≥4%", str(rec.drops_4pct)),
        ("Drops ≥3%", str(rec.drops_3pct)),
        ("Pulse", f"{avg:.0f} bpm ({lo}–{hi})" if avg is not None else "—"),
        ("Interval", f"{rec.interval:g}s"),
    ]
    if rec.o2_score is not None:
        items.append(("O₂ score", f"{rec.o2_score:g}"))
    return '<ul class="stats">' + "".join(f"<li><span>{k}</span><b>{v}</b></li>" for k, v in items) + "</ul>"


def html_report(recordings: Iterable[Recording], title: str = "Oximetry report") -> str:
    recs = sorted(recordings, key=lambda r: r.start, reverse=True)
    body = []
    for rec in recs:
        body.append(f"<section><h2>{rec.start:%A %d %B %Y, %H:%M} – {rec.end:%H:%M}</h2>"
                    f"{_stats_html(rec)}{recording_svg(rec)}</section>")
    gen = dt.datetime.now().strftime("%Y-%m-%d %H:%M")
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{html.escape(title)}</title>'
            f"<style>{_CSS}</style></head><body><h1>{html.escape(title)}</h1>"
            f'<p class="sub">{len(recs)} recording(s) · generated {gen}</p>{"".join(body)}</body></html>')


def save_html_report(recordings: Iterable[Recording], path: str | os.PathLike, title: str = "Oximetry report") -> None:
    with open(path, "w", encoding="utf-8") as f:
        f.write(html_report(recordings, title))


# ---------------------------------------------------------------- matplotlib (optional)

def plot_matplotlib(rec: Recording, path: Optional[str | os.PathLike] = None, show: bool = False):
    """Render a recording with matplotlib (``pip install o2sync[plot]``). Returns the Figure."""
    import matplotlib.pyplot as plt
    import matplotlib.dates as mdates

    t = [s.time for s in rec.samples]
    spo2 = [s.spo2 if s.spo2 is not None else float("nan") for s in rec.samples]
    pulse = [s.pulse if s.pulse is not None else float("nan") for s in rec.samples]
    motion = [s.motion for s in rec.samples]
    fig, (a1, a2, a3) = plt.subplots(3, 1, sharex=True, figsize=(12, 6.5),
                                     gridspec_kw={"height_ratios": [4, 3, 1]})
    a1.plot(t, spo2, color="#2563eb", lw=1)
    a1.axhline(90, color="#dc2626", ls="--", lw=0.8)
    a1.set_ylabel("SpO₂ %")
    a1.set_ylim(min(85, min((v for v in spo2 if v == v), default=90) - 1), 100.5)
    a2.plot(t, pulse, color="#d9480f", lw=1)
    a2.set_ylabel("Pulse bpm")
    a3.bar(t, motion, width=rec.interval / 86400, color="#94a3b8")
    a3.set_ylabel("Motion")
    a3.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M"))
    for a in (a1, a2, a3):
        a.grid(alpha=0.3)
    fig.suptitle(rec.summary(), fontsize=10)
    fig.tight_layout()
    if path:
        fig.savefig(path, dpi=130)
    if show:
        plt.show()
    return fig
