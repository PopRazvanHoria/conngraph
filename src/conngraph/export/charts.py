"""Static SVG charts for the Obsidian vault (no dependencies).

Follows the dataviz method: thin marks (bars <= 20px, 4px rounded data-end, square at the
baseline), a 2px surface gap between touching segments, hairline solid grid, text in text
inks (never the series color), a legend for >= 2 series, selective labels (one number per
bar end). Charts are static images, so every one sits next to a table with the same numbers.

Colors come from the validated reference palette:
- identity (Government vs MPs): slots 1-2, blue / orange
- emphasis (became law vs the rest): blue + context gray
- vote scale (for ... against): diverging blue <-> red, neutral grays in between
"""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from typing import Sequence

SURFACE = "#ffffff"
INK = "#191919"
INK_2 = "#666666"
GRID = "#e7e7e7"
BASELINE = "#c2c2c2"
BORDER = "rgba(11,11,11,0.10)"
FONT = 'system-ui, -apple-system, "Segoe UI", sans-serif'

BLUE = "#257de0"     # slot 1
ORANGE = "#f47230"   # slot 2
RED = "#ec4647"      # slot 8, diverging pole
CONTEXT = "#c8c8c8"  # de-emphasis gray
MID = "#9c9c9c"      # neutral midpoint (abstain)
MID_LIGHT = "#d4d4d4"  # second neutral step (not voting)

VOTE_SEGMENTS = (("for", "for", BLUE), ("abstain", "abstain", MID),
                 ("not_voting", "not voting", MID_LIGHT), ("against", "against", RED))

BAR = 16      # bar thickness (<= 24)
GAP = 2       # surface gap between touching segments
RADIUS = 4    # rounded data-end


@dataclass
class Segment:
    key: str
    label: str
    color: str


def _text(x: float, y: float, text: str, size: int = 12, color: str = INK, anchor: str = "start",
          weight: int = 400) -> str:
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{color}" text-anchor="{anchor}" '
            f'font-weight="{weight}" font-family=\'{FONT}\'>{escape(str(text))}</text>')


def _bar(x: float, y: float, w: float, h: float, color: str, round_end: bool) -> str:
    """A bar from a square baseline; only the data end (right) is rounded."""
    if w <= 0:
        return ""
    r = min(RADIUS, w / 2, h / 2) if round_end else 0
    if r <= 0:
        return f'<rect x="{x:.1f}" y="{y:.1f}" width="{w:.1f}" height="{h:.1f}" fill="{color}"/>'
    return (f'<path d="M{x:.1f},{y:.1f} H{x + w - r:.1f} Q{x + w:.1f},{y:.1f} {x + w:.1f},{y + r:.1f} '
            f'V{y + h - r:.1f} Q{x + w:.1f},{y + h:.1f} {x + w - r:.1f},{y + h:.1f} H{x:.1f} Z" fill="{color}"/>')


def _column(x: float, y_base: float, w: float, h: float, color: str, round_end: bool) -> str:
    """A column from a square baseline; only the cap (top) is rounded."""
    if h <= 0:
        return ""
    r = min(RADIUS, w / 2, h / 2) if round_end else 0
    top = y_base - h
    if r <= 0:
        return f'<rect x="{x:.1f}" y="{top:.1f}" width="{w:.1f}" height="{h:.1f}" fill="{color}"/>'
    return (f'<path d="M{x:.1f},{y_base:.1f} V{top + r:.1f} Q{x:.1f},{top:.1f} {x + r:.1f},{top:.1f} '
            f'H{x + w - r:.1f} Q{x + w:.1f},{top:.1f} {x + w:.1f},{top + r:.1f} V{y_base:.1f} Z" fill="{color}"/>')


def _frame(width: int, height: int, title: str, subtitle: str | None, body: list[str], desc: str) -> str:
    head = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img">',
        f"<title>{escape(title)}</title><desc>{escape(desc)}</desc>",
        f'<rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="8" fill="{SURFACE}" stroke="{BORDER}"/>',
        _text(20, 30, title, 15, INK, weight=600),
    ]
    if subtitle:
        head.append(_text(20, 50, subtitle, 12, INK_2))
    return "\n".join(head + body + ["</svg>"]) + "\n"


def _legend(x: float, y: float, segments: Sequence[Segment]) -> tuple[list[str], float]:
    parts, cursor = [], x
    for seg in segments:
        parts.append(f'<rect x="{cursor:.1f}" y="{y - 9:.1f}" width="10" height="10" rx="2" fill="{seg.color}"/>')
        parts.append(_text(cursor + 15, y, seg.label, 12, INK_2))
        cursor += 15 + 7.2 * len(seg.label) + 18
    return parts, cursor


def _label_width(labels: Sequence[str], size: int = 12) -> float:
    return max((len(str(l)) for l in labels), default=0) * size * 0.56


def stacked_bars(rows: Sequence[tuple[str, dict[str, float]]], segments: Sequence[Segment], title: str,
                 subtitle: str | None = None, tip: str = "total", percent: bool = False,
                 width: int = 720) -> str:
    """Horizontal stacked bars, one per row (several wholes on one shared axis).

    tip: what the single number at each bar end shows: "total", or a segment key whose share
    (percent=True) or count is printed. percent=True scales every bar to 100%.
    """
    label_w = min(_label_width([r[0] for r in rows]) + 12, width * 0.4)
    left, right = 20 + label_w, 70
    plot_w = width - left - right
    top = 92 if subtitle else 74
    row_h = BAR + 14
    height = int(top + row_h * len(rows) + 16)
    maximum = max((sum(v.values()) for _, v in rows), default=1) or 1

    body, _ = _legend(20, top - 20, segments)
    body.append(f'<line x1="{left:.1f}" y1="{top - 6:.1f}" x2="{left:.1f}" y2="{top + row_h * len(rows) - 6:.1f}" '
                f'stroke="{BASELINE}" stroke-width="1"/>')
    desc = []
    for i, (name, values) in enumerate(rows):
        y = top + i * row_h
        total = sum(values.values())
        scale = plot_w / (total if percent and total else maximum)
        present = [s for s in segments if values.get(s.key, 0) > 0]
        x = left
        for j, seg in enumerate(present):
            w = values[seg.key] * scale
            last = j == len(present) - 1
            body.append(_bar(x, y, max(w - (0 if last else GAP), 0.5), BAR, seg.color, last))
            x += w
        body.append(_text(left - 8, y + BAR - 3, name, 12, INK, "end"))
        if tip == "total":
            shown = f"{total:,.0f}"
        else:
            part = values.get(tip, 0)
            shown = f"{part / total:.0%}" if percent and total else f"{part:,.0f}"
        body.append(_text(x + 6, y + BAR - 3, shown, 12, INK_2))
        desc.append(f"{name}: " + ", ".join(f"{s.label} {values.get(s.key, 0):,.0f}" for s in segments))
    return _frame(width, height, title, subtitle, body, "; ".join(desc))


def stacked_columns(categories: Sequence[str], series: Sequence[tuple[Segment, Sequence[float]]], title: str,
                    subtitle: str | None = None, width: int = 720, height: int = 300) -> str:
    """Stacked columns over time (e.g. bills per year), total on each cap."""
    top = 92 if subtitle else 74
    left, right, bottom = 52, 20, 34
    plot_h = height - top - bottom
    plot_w = width - left - right
    totals = [sum(s[1][i] for s in series) for i in range(len(categories))]
    step = _nice_step(max(totals, default=1))
    y_max = step * max(1, -(-max(totals, default=1) // step))
    band = plot_w / max(len(categories), 1)
    col_w = min(24, band * 0.6)
    body, _ = _legend(20, top - 20, [s[0] for s in series])
    for k in range(int(y_max / step) + 1):
        value = k * step
        y = top + plot_h - plot_h * value / y_max
        body.append(f'<line x1="{left}" y1="{y:.1f}" x2="{width - right}" y2="{y:.1f}" '
                    f'stroke="{BASELINE if k == 0 else GRID}" stroke-width="1"/>')
        body.append(_text(left - 8, y + 4, f"{value:,.0f}", 11, INK_2, "end"))
    desc = []
    for i, cat in enumerate(categories):
        x = left + band * i + (band - col_w) / 2
        base = top + plot_h
        present = [(seg, vals[i]) for seg, vals in series if vals[i] > 0]
        for j, (seg, value) in enumerate(present):
            h = plot_h * value / y_max
            last = j == len(present) - 1
            body.append(_column(x, base, col_w, max(h - (0 if last else GAP), 0.5), seg.color, last))
            base -= h
        body.append(_text(x + col_w / 2, base - 6, f"{totals[i]:,.0f}", 11, INK_2, "middle"))
        body.append(_text(x + col_w / 2, top + plot_h + 18, cat, 11, INK_2, "middle"))
        desc.append(f"{cat}: " + ", ".join(f"{seg.label} {vals[i]:,.0f}" for seg, vals in series))
    return _frame(width, height, title, subtitle, body, "; ".join(desc))


def line_chart(points: Sequence[tuple[str, float]], title: str, subtitle: str | None = None,
               color: str = BLUE, width: int = 720, height: int = 260, label_every: int = 12,
               year_ticks: bool = False) -> str:
    """One series over time: 2px line, 10% area wash, end dot with its value."""
    top = 70 if subtitle else 52
    left, right, bottom = 44, 56, 34
    plot_h = height - top - bottom
    plot_w = width - left - right
    values = [v for _, v in points] or [0]
    step = _nice_step(max(values))
    y_max = step * max(1, -(-max(values) // step))
    n = max(len(points) - 1, 1)

    def xy(i: int, v: float) -> tuple[float, float]:
        return left + plot_w * i / n, top + plot_h - plot_h * v / y_max

    body = []
    for k in range(int(y_max / step) + 1):
        value = k * step
        _, y = xy(0, value)
        body.append(f'<line x1="{left}" y1="{y:.1f}" x2="{width - right}" y2="{y:.1f}" '
                    f'stroke="{BASELINE if k == 0 else GRID}" stroke-width="1"/>')
        body.append(_text(left - 8, y + 4, f"{value:,.0f}", 11, INK_2, "end"))
    coords = [xy(i, v) for i, (_, v) in enumerate(points)]
    if coords:
        line = " ".join(f"{x:.1f},{y:.1f}" for x, y in coords)
        base_y = top + plot_h
        body.append(f'<polygon points="{coords[0][0]:.1f},{base_y:.1f} {line} {coords[-1][0]:.1f},{base_y:.1f}" '
                    f'fill="{color}" fill-opacity="0.1"/>')
        body.append(f'<polyline points="{line}" fill="none" stroke="{color}" stroke-width="2" '
                    f'stroke-linejoin="round" stroke-linecap="round"/>')
        x_end, y_end = coords[-1]
        body.append(f'<circle cx="{x_end:.1f}" cy="{y_end:.1f}" r="4" fill="{color}" stroke="{SURFACE}" stroke-width="2"/>')
        body.append(_text(x_end + 8, y_end + 4, f"{points[-1][1]:,.0f}", 12, INK_2))
        if year_ticks and sum(1 for label, _ in points if label.endswith("-01")) < 2:
            year_ticks = False  # too short for year ticks: label the first and last month instead
            for i in (0, len(points) - 1):
                anchor = "start" if i == 0 else "end"
                body.append(_text(coords[i][0], top + plot_h + 18, points[i][0], 11, INK_2, anchor))
            label_every = 0  # first and last are labelled; no other labels
        for i, (label, _) in enumerate(points):
            if year_ticks:
                if label.endswith("-01"):
                    body.append(f'<line x1="{coords[i][0]:.1f}" y1="{top + plot_h:.1f}" x2="{coords[i][0]:.1f}" '
                                f'y2="{top + plot_h + 4:.1f}" stroke="{BASELINE}" stroke-width="1"/>')
                    body.append(_text(coords[i][0], top + plot_h + 18, label[:4], 11, INK_2, "middle"))
            elif label_every and i % label_every == 0:
                body.append(_text(coords[i][0], top + plot_h + 18, label, 11, INK_2, "middle"))
    desc = ", ".join(f"{label} {value:,.0f}" for label, value in points[::max(1, label_every // 3)])
    return _frame(width, height, title, subtitle, body, desc)


def thin_bar(values: dict[str, float], segments: Sequence[Segment], width: int = 360) -> str:
    """Thin segmented bar (8px, rounded ends, no text): sits beside the figures it splits."""
    total = sum(values.values()) or 1
    body, x = [], 0.0
    present = [s for s in segments if values.get(s.key, 0) > 0]
    clip = f'<clipPath id="c"><rect x="0" y="0" width="{width}" height="8" rx="4"/></clipPath>'
    for j, seg in enumerate(present):
        w = width * values[seg.key] / total
        last = j == len(present) - 1
        body.append(f'<rect x="{x:.1f}" y="0" width="{max(w - (0 if last else GAP), 0.5):.1f}" height="8" fill="{seg.color}"/>')
        x += w
    desc = ", ".join(f"{s.label} {values.get(s.key, 0):,.0f}" for s in segments)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="8" viewBox="0 0 {width} 8" role="img">'
            f"<title>{escape(desc)}</title><defs>{clip}</defs><g clip-path=\"url(#c)\">{''.join(body)}</g></svg>\n")


def _nice_step(maximum: float, ticks: int = 4) -> float:
    if maximum <= 0:
        return 1
    raw = maximum / ticks
    magnitude = 10 ** len(str(int(raw))) / 10 if raw >= 1 else 1
    for m in (1, 2, 2.5, 5, 10):
        if raw <= m * magnitude:
            return max(1, m * magnitude)
    return 10 * magnitude


def vote_segments() -> list[Segment]:
    return [Segment(k, label, color) for k, label, color in VOTE_SEGMENTS]


def split_bar(values: dict[str, float], segments: Sequence[Segment], title: str, width: int = 520) -> str:
    """One whole split into parts, read beside its figures: thin bar + a legend carrying the counts."""
    total = sum(values.values()) or 1
    present = [s for s in segments if values.get(s.key, 0) > 0]
    body = []
    x, left, bar_w = 20.0, 20.0, width - 40
    for j, seg in enumerate(present):
        w = bar_w * values[seg.key] / total
        last = j == len(present) - 1
        body.append(f'<rect x="{x:.1f}" y="44" width="{max(w - (0 if last else GAP), 0.5):.1f}" height="8" fill="{seg.color}"/>')
        x += w
    clip = (f'<defs><clipPath id="split"><rect x="{left}" y="44" width="{bar_w}" height="8" rx="4"/></clipPath></defs>')
    legend, _ = _legend(20, 76, [Segment(s.key, f"{s.label} {values.get(s.key, 0):,.0f}", s.color) for s in present])
    desc = ", ".join(f"{s.label} {values.get(s.key, 0):,.0f}" for s in segments)
    head = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="92" viewBox="0 0 {width} 92" role="img">'
            f"<title>{escape(title)}</title><desc>{escape(desc)}</desc>"
            f'<rect x="0.5" y="0.5" width="{width - 1}" height="91" rx="8" fill="{SURFACE}" stroke="{BORDER}"/>'
            + _text(20, 28, title, 13, INK, weight=600) + clip)
    return head + f'<g clip-path="url(#split)">{"".join(body)}</g>' + "".join(legend) + "</svg>\n"
