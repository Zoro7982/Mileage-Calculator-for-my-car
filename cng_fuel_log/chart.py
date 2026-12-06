"""Custom Flet Canvas area/line graph widget for fuel logs and mileage stats."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import flet as ft
import flet.canvas as cv


@dataclass(frozen=True)
class ChartSeries:
    """One named data series plotted on the area/line chart."""

    name: str
    color: str
    values: list[Optional[float]]
    unit: str = ""
    fill_area: bool = True


def build_line_chart(
    labels: list[str],
    series_list: list[ChartSeries],
    empty_text: str = "Log fuel to see your trend graph.",
    width: float = 356,
    height: float = 195,
    y_prefix: str = "",
) -> ft.Control:
    """Render a multi-series area/line graph using flet.canvas.Canvas."""
    valid_points = [
        v for series in series_list for v in series.values if v is not None
    ]
    if not labels or not valid_points:
        return ft.Container(
            height=135,
            alignment=ft.Alignment.CENTER,
            content=ft.Text(empty_text, size=12, color="#64748B", text_align=ft.TextAlign.CENTER),
        )

    pad_left = 44.0
    pad_right = 16.0
    pad_top = 18.0
    pad_bottom = 30.0
    plot_w = max(width - pad_left - pad_right, 80.0)
    plot_h = max(height - pad_top - pad_bottom, 60.0)

    raw_min = min(valid_points)
    raw_max = max(valid_points)
    if raw_max == raw_min:
        y_min = 0.0 if raw_min > 0 and y_prefix else max(0.0, raw_min - 5.0)
        y_max = raw_max + max(5.0, raw_max * 0.25)
    else:
        margin = (raw_max - raw_min) * 0.18
        y_min = 0.0 if (y_prefix and raw_min >= 0) else max(0.0, raw_min - margin)
        y_max = raw_max + margin
    y_span = max(y_max - y_min, 1e-6)
    base_y = pad_top + plot_h

    n = len(labels)

    def x_pos(idx: int) -> float:
        if n == 1:
            return pad_left + plot_w / 2.0
        return pad_left + (idx / (n - 1)) * plot_w

    def y_pos(val: float) -> float:
        return pad_top + plot_h - ((val - y_min) / y_span) * plot_h

    def fmt_tick(val: float) -> str:
        if y_prefix == "₹" and val >= 1000:
            return f"₹{val / 1000:.1f}k" if (val % 1000) else f"₹{int(val // 1000)}k"
        txt = f"{val:.0f}" if y_span >= 6 else f"{val:.1f}"
        return f"{y_prefix}{txt}"

    shapes: list[cv.Shape] = []
    grid_paint = ft.Paint(color="#E2E8F0", stroke_width=1, style=ft.PaintingStyle.STROKE)
    axis_label_style = ft.TextStyle(size=10, color="#64748B")

    # Horizontal gridlines & Y ticks (4 levels)
    for step in range(4):
        frac = step / 3.0
        y_val = y_min + frac * y_span
        yy = y_pos(y_val)
        shapes.append(cv.Line(pad_left, yy, pad_left + plot_w, yy, paint=grid_paint))
        shapes.append(
            cv.Text(
                x=pad_left - 6,
                y=yy,
                value=fmt_tick(y_val),
                style=axis_label_style,
                alignment=ft.Alignment.CENTER_RIGHT,
            )
        )

    # X-axis labels (up to 4-5 evenly spaced labels like 1, 9, 17, 25)
    if n <= 5:
        label_indices = list(range(n))
    else:
        label_indices = sorted({0, n // 4, n // 2, (3 * n) // 4, n - 1})

    for idx in label_indices:
        xx = x_pos(idx)
        shapes.append(cv.Line(xx, pad_top, xx, base_y, paint=grid_paint))
        shapes.append(
            cv.Text(
                x=xx,
                y=base_y + 14,
                value=labels[idx],
                style=axis_label_style,
                alignment=ft.Alignment.CENTER,
            )
        )

    # Plot each series
    for series in series_list:
        pts: list[tuple[int, float, float, float]] = [
            (idx, x_pos(idx), y_pos(val), val)
            for idx, val in enumerate(series.values)
            if val is not None
        ]
        if not pts:
            continue

        if series.fill_area and len(pts) >= 2:
            area_elements: list[cv.Path.PathElement] = [
                cv.Path.MoveTo(pts[0][1], base_y),
                cv.Path.LineTo(pts[0][1], pts[0][2]),
            ]
            for _, px, py, _ in pts[1:]:
                area_elements.append(cv.Path.LineTo(px, py))
            area_elements.append(cv.Path.LineTo(pts[-1][1], base_y))
            area_elements.append(cv.Path.Close())
            shapes.append(
                cv.Path(
                    elements=area_elements,
                    paint=ft.Paint(
                        color=ft.Colors.with_opacity(0.14, series.color),
                        style=ft.PaintingStyle.FILL,
                    ),
                )
            )

        line_paint = ft.Paint(
            color=series.color,
            stroke_width=2.5,
            style=ft.PaintingStyle.STROKE,
            stroke_cap=ft.StrokeCap.ROUND,
        )
        dot_fill = ft.Paint(color=series.color, style=ft.PaintingStyle.FILL)
        dot_halo = ft.Paint(color="#FFFFFF", style=ft.PaintingStyle.FILL)

        if len(pts) >= 2:
            elements: list[cv.Path.PathElement] = [cv.Path.MoveTo(pts[0][1], pts[0][2])]
            for _, px, py, _ in pts[1:]:
                elements.append(cv.Path.LineTo(px, py))
            shapes.append(cv.Path(elements=elements, paint=line_paint))

        show_values = len(pts) <= 6
        for i, (_, px, py, val) in enumerate(pts):
            shapes.append(cv.Circle(px, py, radius=4.8, paint=dot_halo))
            shapes.append(cv.Circle(px, py, radius=3.4, paint=dot_fill))
            if show_values or i == len(pts) - 1:
                val_txt = f"₹{val:,.0f}" if y_prefix == "₹" else f"{val:.1f}"
                shapes.append(
                    cv.Text(
                        x=px,
                        y=max(8.0, py - 11.0),
                        value=val_txt,
                        style=ft.TextStyle(
                            size=9.5,
                            color=series.color,
                            weight=ft.FontWeight.W_700,
                        ),
                        alignment=ft.Alignment.CENTER,
                    )
                )

    legend_items = [
        ft.Row(
            [
                ft.Container(width=10, height=10, border_radius=3, bgcolor=s.color),
                ft.Text(s.name, size=11, color="#334155", weight=ft.FontWeight.W_600),
            ],
            spacing=5,
        )
        for s in series_list
        if any(v is not None for v in s.values)
    ]

    return ft.Column(
        spacing=6,
        horizontal_alignment=ft.CrossAxisAlignment.CENTER,
        controls=[
            ft.Row(legend_items, spacing=14, alignment=ft.MainAxisAlignment.CENTER),
            cv.Canvas(shapes=shapes, width=width, height=height),
        ],
    )
