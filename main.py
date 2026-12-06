"""Tata Punch iCNG Fuel Log & Mix Mileage mobile app (Flet).

Run locally:
    python main.py
    flet run main.py
    flet run --android main.py   # Preview on phone with the Flet app
"""

from __future__ import annotations

from calendar import monthrange
from datetime import datetime
from typing import Optional

import flet as ft

from punch_mileage.calculator import ValidationError, calculate_mix
from punch_mileage.chart import ChartSeries, build_line_chart
from punch_mileage.storage import (
    AppSettings,
    TripRecord,
    TripStore,
    build_fuel_log_payload,
    format_month_label,
)

CNG_COLOR = "#0F766E"
CNG_BG = "#CCFBF1"
PETROL_COLOR = "#D97706"
PETROL_BG = "#FEF3C7"
CHART_BLUE = "#2563EB"
DARK_HEADER = "#111827"
MIX_COLOR = "#1E293B"
SURFACE_BG = "#F4F6F9"
CARD_BG = "#FFFFFF"
BORDER_COLOR = "#E2E8F0"
MUTED_TEXT = "#64748B"


def _parse_optional_float(raw: str) -> Optional[float]:
    text = raw.strip()
    if not text:
        return None
    try:
        return float(text)
    except ValueError as exc:
        raise ValidationError(f"Invalid number: '{text}'") from exc


def _parse_required_float(raw: str, label: str) -> float:
    val = _parse_optional_float(raw)
    if val is None:
        raise ValidationError(f"Please enter {label}.")
    return val


def _num_field(
    label: str,
    value: str = "",
    suffix: str = "",
    hint: str = "",
    expand: bool | int = False,
    on_change=None,
) -> ft.TextField:
    return ft.TextField(
        label=label,
        value=value,
        hint_text=hint,
        suffix=ft.Text(suffix, size=12, color=MUTED_TEXT) if suffix else None,
        keyboard_type=ft.KeyboardType.NUMBER,
        border_radius=12,
        dense=True,
        bgcolor=CARD_BG,
        expand=expand,
        on_change=on_change,
    )


def _card(content: ft.Control, border_color: str = BORDER_COLOR, bgcolor: str = CARD_BG) -> ft.Container:
    return ft.Container(
        content=content,
        padding=14,
        border_radius=16,
        bgcolor=bgcolor,
        border=ft.Border.all(1, border_color),
    )


def _metric_tile(label: str, value: str, sub: str = "", accent: str = MIX_COLOR) -> ft.Container:
    controls: list[ft.Control] = [
        ft.Text(label, size=11, color=MUTED_TEXT, weight=ft.FontWeight.W_500),
        ft.Text(value, size=17, color=accent, weight=ft.FontWeight.BOLD),
    ]
    if sub:
        controls.append(ft.Text(sub, size=11, color=MUTED_TEXT))
    return ft.Container(
        content=ft.Column(controls, spacing=2),
        padding=10,
        border_radius=12,
        bgcolor="#F8FAFC",
        border=ft.Border.all(1, BORDER_COLOR),
        expand=True,
    )


def _section_header(title: str, icon: ft.IconData, color: str) -> ft.Row:
    return ft.Row(
        [
            ft.Icon(icon, color=color, size=18),
            ft.Text(title, size=14, weight=ft.FontWeight.W_700, color=color),
        ],
        spacing=6,
    )


class PunchMileageApp:
    """Controller for the Tata Punch iCNG Fuel Log & Mix Mileage mobile UI."""

    def __init__(self, page: ft.Page, store: Optional[TripStore] = None) -> None:
        self.page = page
        self.store = store or TripStore()
        self.current_tab = 0  # 0: Fuel Logs, 1: Mix Calc, 2: Setup

        # Dashboard state (Monthly default with All/Lifetime & Weekly options)
        self.stats_scope = "monthly"  # "monthly", "weekly", "all"
        self.chart_metric = "spent"  # "spent" or "mileage"
        self.selected_month = datetime.now().strftime("%Y-%m")

        # Log Fuel wizard state
        self.wizard_active = False
        self.wizard_step = 1  # 1: Amount, 2: Price/Qty, 3: Odo (+Mix), 4: Review
        self.editing_trip_id: Optional[str] = None
        self.log_fuel_mode = "cng"  # "cng", "petrol", "mix"
        self.log_enter_qty_mode = False
        self.log_payment = "UPI"
        self.log_full_tank = True

        self._configure_page()
        self._build_dashboard_controls()
        self._build_wizard_controls()
        self._build_mix_calc_controls()
        self._build_settings_controls()
        self._mount_shell()
        self._refresh_dashboard()

    def _configure_page(self) -> None:
        self.page.title = "Punch iCNG Fuel Log"
        self.page.bgcolor = SURFACE_BG
        self.page.theme_mode = ft.ThemeMode.LIGHT
        self.page.theme = ft.Theme(color_scheme_seed=CNG_COLOR, use_material3=True)
        self.page.padding = 0
        self.page.window.width = 430
        self.page.window.height = 860
        self.page.window.min_width = 360

    def _notify(self, message: str, error: bool = False) -> None:
        snack = ft.SnackBar(
            content=ft.Text(message, color=ft.Colors.WHITE),
            bgcolor="#B91C1C" if error else CNG_COLOR,
        )
        self.page.show_dialog(snack)

    # ==================================================================
    # 1. FUEL LOGS DASHBOARD (HOME)
    # ==================================================================
    def _build_dashboard_controls(self) -> None:
        self.header_reg = ft.Text(
            self.store.settings.vehicle_reg, size=16, weight=ft.FontWeight.BOLD, color=ft.Colors.WHITE
        )
        self.header_sub = ft.Text(
            f"{self.store.settings.vehicle_name} • CNG, PETROL",
            size=11,
            color="#94A3B8",
        )
        self.dark_header = ft.Container(
            bgcolor=DARK_HEADER,
            padding=ft.Padding.symmetric(horizontal=16, vertical=12),
            content=ft.Row(
                [
                    ft.Row(
                        [
                            ft.Container(
                                content=ft.Icon(ft.Icons.DIRECTIONS_CAR, color=ft.Colors.WHITE, size=22),
                                bgcolor="#1F2937",
                                padding=8,
                                border_radius=10,
                            ),
                            ft.Column([self.header_reg, self.header_sub], spacing=1),
                        ],
                        spacing=10,
                    ),
                    ft.IconButton(
                        icon=ft.Icons.TUNE,
                        icon_color="#94A3B8",
                        tooltip="Vehicle Setup",
                        on_click=lambda _e: self._switch_tab(2),
                    ),
                ],
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            ),
        )

        self.kpi_spent_label = ft.Text("Spent", size=12, color=MUTED_TEXT)
        self.kpi_spent_value = ft.Text("₹0", size=24, weight=ft.FontWeight.BOLD, color=MIX_COLOR)
        self.kpi_mileage_label = ft.Text("Average Mileage", size=12, color=MUTED_TEXT)
        self.kpi_mileage_value = ft.Text("—", size=24, weight=ft.FontWeight.BOLD, color=MIX_COLOR)
        self.kpi_sub_row = ft.Text("", size=11, color=MUTED_TEXT)

        self.scope_toggle = ft.SegmentedButton(
            selected=["monthly"],
            segments=[
                ft.Segment(value="monthly", label=ft.Text("Monthly")),
                ft.Segment(value="weekly", label=ft.Text("Weekly")),
                ft.Segment(value="all", label=ft.Text("All")),
            ],
            on_change=self._on_scope_change,
        )
        self.chart_metric_toggle = ft.SegmentedButton(
            selected=["spent"],
            segments=[
                ft.Segment(value="spent", label=ft.Text("Spent ₹")),
                ft.Segment(value="mileage", label=ft.Text("Mileage")),
            ],
            on_change=self._on_chart_metric_change,
        )

        self.month_label = ft.Text(
            format_month_label(self.selected_month),
            size=13,
            weight=ft.FontWeight.W_700,
            color=MIX_COLOR,
        )
        self.prev_month_btn = ft.IconButton(
            icon=ft.Icons.CHEVRON_LEFT, icon_size=18, on_click=lambda _e: self._step_month(-1)
        )
        self.next_month_btn = ft.IconButton(
            icon=ft.Icons.CHEVRON_RIGHT, icon_size=18, on_click=lambda _e: self._step_month(1)
        )
        self.month_picker_row = ft.Row(
            [self.prev_month_btn, self.month_label, self.next_month_btn],
            alignment=ft.MainAxisAlignment.CENTER,
            spacing=6,
        )

        self.chart_holder = ft.Column(spacing=8)
        self.stations_holder = ft.Column(spacing=8)
        self.transactions_heading = ft.Text(
            "Recent Transactions", size=15, weight=ft.FontWeight.BOLD, color=MIX_COLOR
        )
        self.transactions_list = ft.Column(spacing=10)

        self.dashboard_view = ft.Column(
            spacing=12,
            controls=[
                _card(
                    ft.Column(
                        spacing=10,
                        controls=[
                            ft.Row(
                                [
                                    ft.Column(
                                        [self.kpi_spent_label, self.kpi_spent_value],
                                        spacing=2,
                                        expand=True,
                                    ),
                                    ft.Column(
                                        [self.kpi_mileage_label, self.kpi_mileage_value],
                                        spacing=2,
                                        expand=True,
                                    ),
                                ],
                                spacing=12,
                            ),
                            self.kpi_sub_row,
                            self.chart_metric_toggle,
                            self.chart_holder,
                            self.scope_toggle,
                            self.month_picker_row,
                        ],
                    )
                ),
                self.stations_holder,
                ft.Row(
                    [
                        self.transactions_heading,
                        ft.TextButton(
                            content="Clear",
                            icon=ft.Icons.DELETE_SWEEP,
                            on_click=self._confirm_clear_history,
                        ),
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                ),
                self.transactions_list,
                ft.Container(height=64),  # Breathing room for FAB
            ],
        )

    def _on_scope_change(self, e: ft.ControlEvent) -> None:
        self.stats_scope = next(iter(e.control.selected), "monthly")
        self._refresh_dashboard()
        self.page.update()

    def _on_chart_metric_change(self, e: ft.ControlEvent) -> None:
        self.chart_metric = next(iter(e.control.selected), "spent")
        self._refresh_dashboard()
        self.page.update()

    def _step_month(self, delta: int) -> None:
        months = self.store.available_months()
        if self.selected_month not in months:
            self.selected_month = months[-1]
        idx = months.index(self.selected_month)
        new_idx = max(0, min(len(months) - 1, idx + delta))
        self.selected_month = months[new_idx]
        self._refresh_dashboard()
        self.page.update()

    def _build_dashboard_chart(self, visible_trips: list[TripRecord]) -> ft.Control:
        if self.stats_scope == "monthly":
            if self.chart_metric == "spent":
                year_s, mon_s = self.selected_month.split("-")
                days_in_month = monthrange(int(year_s), int(mon_s))[1]
                daily_spend = [0.0] * days_in_month
                for t in visible_trips:
                    daily_spend[t.day_num - 1] += t.total_cost
                # Cumulative monthly spend curve just like screenshot 5
                cumulative: list[Optional[float]] = []
                running = 0.0
                for d_spend in daily_spend:
                    running += d_spend
                    cumulative.append(round(running, 2))
                if not visible_trips:
                    cumulative = []
                labels = [str(d) for d in range(1, days_in_month + 1)]
                return build_line_chart(
                    labels=labels,
                    series_list=[
                        ChartSeries(
                            name=format_month_label(self.selected_month),
                            color=CHART_BLUE,
                            values=cumulative,
                            fill_area=True,
                        )
                    ],
                    empty_text=f"No fuel logs in {format_month_label(self.selected_month)} yet.",
                    y_prefix="₹",
                )

            chronological = list(reversed(visible_trips))
            labels = [t.day_label for t in chronological]
            return build_line_chart(
                labels=labels,
                series_list=[
                    ChartSeries(
                        name="CNG (km/kg)",
                        color=CNG_COLOR,
                        values=[t.cng_mileage_km_per_kg for t in chronological],
                        fill_area=True,
                    ),
                    ChartSeries(
                        name="Petrol (km/L)",
                        color=PETROL_COLOR,
                        values=[
                            t.petrol_mileage_km_per_litre
                            if (t.petrol_km > 0 and not t.petrol_is_estimated)
                            else None
                            for t in chronological
                        ],
                        fill_area=False,
                    ),
                ],
                empty_text=f"No mileage data in {format_month_label(self.selected_month)} yet.",
            )

        if self.stats_scope == "weekly":
            chronological = list(reversed(visible_trips))
            labels = [t.day_label for t in chronological]
            if self.chart_metric == "spent":
                running = 0.0
                cum: list[Optional[float]] = []
                for t in chronological:
                    running += t.total_cost
                    cum.append(round(running, 2))
                return build_line_chart(
                    labels=labels,
                    series_list=[
                        ChartSeries(name="Last 7 Days", color=CHART_BLUE, values=cum, fill_area=True)
                    ],
                    empty_text="No fuel logs in the last 7 days.",
                    y_prefix="₹",
                )
            return build_line_chart(
                labels=labels,
                series_list=[
                    ChartSeries(
                        name="CNG (km/kg)",
                        color=CNG_COLOR,
                        values=[t.cng_mileage_km_per_kg for t in chronological],
                        fill_area=True,
                    ),
                    ChartSeries(
                        name="Petrol (km/L)",
                        color=PETROL_COLOR,
                        values=[
                            t.petrol_mileage_km_per_litre
                            if (t.petrol_km > 0 and not t.petrol_is_estimated)
                            else None
                            for t in chronological
                        ],
                        fill_area=False,
                    ),
                ],
                empty_text="No mileage logs in the last 7 days.",
            )

        # All / Lifetime scope -> month-by-month trend
        months = [m for m in self.store.available_months() if self.store.trips_for_month(m)]
        labels = [format_month_label(m) for m in months]
        month_stats = [self.store.compute_stats(month_key=m) for m in months]
        if self.chart_metric == "spent":
            return build_line_chart(
                labels=labels,
                series_list=[
                    ChartSeries(
                        name="Monthly Spend",
                        color=CHART_BLUE,
                        values=[ms.total_spent for ms in month_stats],
                        fill_area=True,
                    )
                ],
                empty_text="Tap + Log Fuel to start tracking your spend.",
                y_prefix="₹",
            )
        return build_line_chart(
            labels=labels,
            series_list=[
                ChartSeries(
                    name="Avg CNG (km/kg)",
                    color=CNG_COLOR,
                    values=[ms.avg_cng_mileage_km_per_kg for ms in month_stats],
                    fill_area=True,
                ),
                ChartSeries(
                    name="Avg Petrol (km/L)",
                    color=PETROL_COLOR,
                    values=[ms.avg_petrol_mileage_km_per_litre for ms in month_stats],
                    fill_area=False,
                ),
            ],
            empty_text="Tap + Log Fuel to start tracking mileage.",
        )

    def _refresh_dashboard(self) -> None:
        self.header_reg.value = self.store.settings.vehicle_reg
        self.header_sub.value = f"{self.store.settings.vehicle_name} • CNG, PETROL"

        months = self.store.available_months()
        if self.selected_month not in months:
            self.selected_month = months[-1]

        self.month_picker_row.visible = self.stats_scope == "monthly"
        self.month_label.value = format_month_label(self.selected_month)
        month_idx = months.index(self.selected_month)
        self.prev_month_btn.disabled = month_idx == 0
        self.next_month_btn.disabled = month_idx == len(months) - 1

        if self.stats_scope == "monthly":
            visible_trips = self.store.trips_for_month(self.selected_month)
            stats = self.store.compute_stats(month_key=self.selected_month)
            odo_stats = self.store.compute_odometer_stats(month_key=self.selected_month)
            self.kpi_spent_label.value = f"Spent in {format_month_label(self.selected_month)}"
            self.transactions_heading.value = (
                f"{format_month_label(self.selected_month)} Logs ({len(visible_trips)})"
            )
        elif self.stats_scope == "weekly":
            visible_trips = self.store.trips_for_week()
            stats = self.store.compute_stats(subset_override=visible_trips)
            odo_stats = self.store.compute_odometer_stats(month_key=None)
            self.kpi_spent_label.value = "Spent (Last 7 Days)"
            self.transactions_heading.value = f"Last 7 Days ({len(visible_trips)})"
        else:
            visible_trips = self.store.trips
            stats = self.store.compute_stats(month_key=None)
            odo_stats = self.store.compute_odometer_stats(month_key=None)
            self.kpi_spent_label.value = "Total Spent (Lifetime)"
            self.transactions_heading.value = f"All Fuel Logs ({len(visible_trips)})"

        self.kpi_spent_value.value = f"₹{stats.total_spent:,.0f}"
        if stats.avg_cng_mileage_km_per_kg is not None:
            self.kpi_mileage_value.value = f"{stats.avg_cng_mileage_km_per_kg:.1f} km/kg"
        elif stats.avg_petrol_mileage_km_per_litre is not None:
            self.kpi_mileage_value.value = f"{stats.avg_petrol_mileage_km_per_litre:.1f} km/L"
        else:
            self.kpi_mileage_value.value = "—"

        sub_parts: list[str] = []
        if odo_stats.current_odometer_km is not None:
            sub_parts.append(f"Odo: {odo_stats.current_odometer_km:,.0f} km")
        if stats.total_km > 0:
            sub_parts.append(f"Driven: {stats.total_km:,.0f} km")
        if stats.avg_petrol_mileage_km_per_litre is not None and stats.avg_cng_mileage_km_per_kg is not None:
            sub_parts.append(f"Petrol: {stats.avg_petrol_mileage_km_per_litre:.1f} km/L")
        if stats.total_saved > 0:
            sub_parts.append(f"Saved: ₹{stats.total_saved:,.0f}")
        self.kpi_sub_row.value = " • ".join(sub_parts) if sub_parts else "Tap + Log Fuel to record your first fill"

        self.chart_holder.controls = [self._build_dashboard_chart(visible_trips)]

        stations = self.store.recent_stations()
        if stations:
            self.stations_holder.controls = [
                ft.Text("Recently Visited", size=14, weight=ft.FontWeight.BOLD, color=MIX_COLOR),
                ft.Row(
                    [
                        ft.Container(
                            content=ft.Row(
                                [
                                    ft.Icon(ft.Icons.LOCAL_GAS_STATION, size=16, color=CNG_COLOR),
                                    ft.Text(st, size=12, weight=ft.FontWeight.W_600, color=MIX_COLOR),
                                    ft.Text("+ Add", size=11, color=CHART_BLUE, weight=ft.FontWeight.BOLD),
                                ],
                                spacing=6,
                            ),
                            bgcolor=CARD_BG,
                            border=ft.Border.all(1, BORDER_COLOR),
                            border_radius=12,
                            padding=ft.Padding.symmetric(horizontal=10, vertical=8),
                            on_click=lambda _e, station=st: self._open_log_wizard(preset_station=station),
                        )
                        for st in stations
                    ],
                    scroll=ft.ScrollMode.AUTO,
                    spacing=8,
                ),
            ]
        else:
            self.stations_holder.controls = []

        if not visible_trips:
            self.transactions_list.controls = [
                _card(
                    ft.Text(
                        "No fuel logs in this view yet. Tap '+ Log Fuel' below to add a CNG, Petrol, or Mix fill.",
                        size=13,
                        color=MUTED_TEXT,
                    )
                )
            ]
            return

        self.transactions_list.controls = [self._transaction_card(t) for t in visible_trips]

    def _transaction_card(self, trip: TripRecord) -> ft.Container:
        badge_map = {
            "mix": ("MIX", MIX_COLOR, "#E2E8F0"),
            "cng": ("CNG", CNG_COLOR, CNG_BG),
            "petrol": ("PETROL", PETROL_COLOR, PETROL_BG),
        }
        badge_label, fg, bg = badge_map[trip.mode]

        qty_text = (
            f"{trip.cng_kg:.2f} kg"
            if trip.mode in ("cng", "mix")
            else f"{trip.petrol_litres:.2f} L"
        )
        mileage_str = ""
        if trip.cng_mileage_km_per_kg is not None:
            mileage_str = f"{trip.cng_mileage_km_per_kg:.1f} km/kg"
        elif trip.petrol_mileage_km_per_litre is not None and trip.petrol_km > 0:
            mileage_str = f"{trip.petrol_mileage_km_per_litre:.1f} km/L"
        elif not trip.full_tank:
            mileage_str = "Partial fill"

        meta_parts = [qty_text]
        if trip.odometer_km is not None:
            meta_parts.append(f"Odo {trip.odometer_km:,.0f} km")
        if mileage_str:
            meta_parts.append(mileage_str)

        title_text = trip.fuel_station or trip.note or f"{badge_label} Fill"

        return ft.Container(
            content=ft.Column(
                spacing=6,
                controls=[
                    ft.Row(
                        [
                            ft.Row(
                                [
                                    ft.Container(
                                        content=ft.Text(badge_label, size=10, weight=ft.FontWeight.BOLD, color=fg),
                                        bgcolor=bg,
                                        padding=ft.Padding.symmetric(horizontal=8, vertical=3),
                                        border_radius=8,
                                    ),
                                    ft.Text(title_text, size=14, weight=ft.FontWeight.W_600, color=MIX_COLOR),
                                ],
                                spacing=8,
                            ),
                            ft.Text(f"₹{trip.total_cost:,.0f}", size=15, weight=ft.FontWeight.BOLD, color=MIX_COLOR),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    ),
                    ft.Row(
                        [
                            ft.Text(" • ".join(meta_parts), size=12, color=CNG_COLOR, weight=ft.FontWeight.W_600),
                            ft.Text(trip.created_at.split(",")[0], size=11, color=MUTED_TEXT),
                        ],
                        alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                    ),
                ],
            ),
            padding=14,
            border_radius=16,
            bgcolor=CARD_BG,
            border=ft.Border.all(1, BORDER_COLOR),
            on_click=lambda _e, t=trip: self._open_detail_dialog(t),
        )

    def _open_detail_dialog(self, trip: TripRecord) -> None:
        """Transaction detail view matching screenshots 6-8 with Edit & Delete Log."""
        is_petrol = trip.mode == "petrol"
        qty_display = f"{trip.petrol_litres:.2f} L" if is_petrol else f"{trip.cng_kg:.2f} KG"
        unit = "L" if is_petrol else "KG"
        rate_val = (
            (trip.petrol_cost / trip.petrol_litres)
            if (is_petrol and trip.petrol_litres > 0)
            else ((trip.cng_cost / trip.cng_kg) if trip.cng_kg > 0 else 0.0)
        )

        rows: list[ft.Control] = [
            ft.Row(
                [
                    ft.Column(
                        [
                            ft.Text("Quantity", size=11, color=MUTED_TEXT),
                            ft.Text(qty_display, size=20, weight=ft.FontWeight.BOLD, color=MIX_COLOR),
                        ],
                        spacing=2,
                        expand=True,
                    ),
                    ft.Column(
                        [
                            ft.Text("Amount Paid", size=11, color=MUTED_TEXT),
                            ft.Text(f"₹{trip.total_cost:,.2f}", size=20, weight=ft.FontWeight.BOLD, color=MIX_COLOR),
                        ],
                        spacing=2,
                        horizontal_alignment=ft.CrossAxisAlignment.END,
                        expand=True,
                    ),
                ]
            ),
            ft.Divider(height=1, color=BORDER_COLOR),
            ft.Row(
                [
                    ft.Column(
                        [
                            ft.Text("Fuel", size=11, color=MUTED_TEXT),
                            ft.Text(trip.mode.upper(), size=14, weight=ft.FontWeight.W_600),
                        ],
                        spacing=2,
                        expand=True,
                    ),
                    ft.Column(
                        [
                            ft.Text(f"Price/{unit}", size=11, color=MUTED_TEXT),
                            ft.Text(f"₹{rate_val:.2f}/{unit}", size=14, weight=ft.FontWeight.W_600),
                        ],
                        spacing=2,
                        horizontal_alignment=ft.CrossAxisAlignment.END,
                        expand=True,
                    ),
                ]
            ),
            ft.Row(
                [
                    ft.Column(
                        [
                            ft.Text("Odometer Reading", size=11, color=MUTED_TEXT),
                            ft.Text(
                                f"{trip.odometer_km:,.0f} Km" if trip.odometer_km is not None else "Skipped",
                                size=14,
                                weight=ft.FontWeight.W_600,
                            ),
                        ],
                        spacing=2,
                        expand=True,
                    ),
                    ft.Column(
                        [
                            ft.Text("Fill Type", size=11, color=MUTED_TEXT),
                            ft.Text("Full" if trip.full_tank else "Partial", size=14, weight=ft.FontWeight.W_600),
                        ],
                        spacing=2,
                        horizontal_alignment=ft.CrossAxisAlignment.END,
                        expand=True,
                    ),
                ]
            ),
        ]

        if trip.mode == "mix":
            rows.append(
                _card(
                    ft.Column(
                        spacing=3,
                        controls=[
                            ft.Text("Mix Breakdown", size=11, color=CNG_COLOR, weight=ft.FontWeight.W_700),
                            ft.Text(
                                f"CNG: {trip.cng_km:g} km ({trip.cng_mileage_km_per_kg or 0:.2f} km/kg) • Petrol: {trip.petrol_km:g} km",
                                size=12,
                                color=MIX_COLOR,
                            ),
                        ],
                    ),
                    bgcolor="#F0FDFA",
                    border_color="#99F6E4",
                )
            )
        elif trip.cng_mileage_km_per_kg is not None:
            rows.append(
                ft.Text(
                    f"Mileage: {trip.cng_mileage_km_per_kg:.2f} km/kg • Driven: {trip.total_km:g} km",
                    size=12,
                    color=CNG_COLOR,
                    weight=ft.FontWeight.W_600,
                )
            )
        elif trip.petrol_mileage_km_per_litre is not None:
            rows.append(
                ft.Text(
                    f"Mileage: {trip.petrol_mileage_km_per_litre:.2f} km/L • Driven: {trip.total_km:g} km",
                    size=12,
                    color=PETROL_COLOR,
                    weight=ft.FontWeight.W_600,
                )
            )

        rows.append(ft.Text(f"Date & Time: {trip.created_at}", size=12, color=MUTED_TEXT))
        if trip.fuel_station:
            rows.append(ft.Text(f"Station: {trip.fuel_station}", size=12, color=MUTED_TEXT))
        if trip.payment_method:
            rows.append(ft.Text(f"Payment: {trip.payment_method}", size=12, color=MUTED_TEXT))
        rows.append(
            ft.Text(
                f"{self.store.settings.vehicle_reg} • {self.store.settings.vehicle_name}",
                size=12,
                color=MUTED_TEXT,
            )
        )

        def on_delete(_e: ft.ControlEvent) -> None:
            self.page.pop_dialog()
            self.store.delete_trip(trip.id)
            self._refresh_dashboard()
            self._notify("Fuel log deleted.")
            self.page.update()

        def on_edit(_e: ft.ControlEvent) -> None:
            self.page.pop_dialog()
            self._open_log_wizard(edit_trip=trip)

        dialog = ft.AlertDialog(
            title=ft.Text("Fuel Log Details", size=16, weight=ft.FontWeight.BOLD),
            content=ft.Column(rows, spacing=10, tight=True),
            actions=[
                ft.OutlinedButton(
                    content="Delete Log",
                    icon=ft.Icons.DELETE_OUTLINE,
                    on_click=on_delete,
                ),
                ft.FilledButton(
                    content="Edit Log",
                    icon=ft.Icons.EDIT,
                    bgcolor=DARK_HEADER,
                    on_click=on_edit,
                ),
            ],
        )
        self.page.show_dialog(dialog)

    def _confirm_clear_history(self, _e: ft.ControlEvent) -> None:
        if not self.store.trips:
            return

        def close_and_clear(_ev: ft.ControlEvent) -> None:
            self.store.clear_trips()
            self.page.pop_dialog()
            self._refresh_dashboard()
            self._notify("Cleared fuel logs.")
            self.page.update()

        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("Clear all logs?"),
            content=ft.Text("This removes all saved fuel logs from this device."),
            actions=[
                ft.TextButton(content="Cancel", on_click=lambda _ev: self.page.pop_dialog()),
                ft.FilledButton(content="Clear", bgcolor="#B91C1C", on_click=close_and_clear),
            ],
        )
        self.page.show_dialog(dialog)

    # ==================================================================
    # 2. STEP-BY-STEP LOG FUEL WIZARD (SCREENSHOTS 1-4 + MIX)
    # ==================================================================
    def _build_wizard_controls(self) -> None:
        self.wiz_title = ft.Text("Log Fuel", size=16, weight=ft.FontWeight.BOLD, color=MIX_COLOR)
        self.wiz_fuel_toggle = ft.SegmentedButton(
            selected=["cng"],
            segments=[
                ft.Segment(value="cng", label=ft.Text("CNG")),
                ft.Segment(value="petrol", label=ft.Text("PETROL")),
                ft.Segment(value="mix", label=ft.Text("MIX")),
            ],
            on_change=self._on_wiz_fuel_change,
        )
        self.wiz_progress = ft.ProgressBar(value=0.25, color=CHART_BLUE, bgcolor="#E2E8F0", bar_height=4)

        # Step 1: Total Amount + Station + Payment
        self.wiz_station = ft.TextField(
            label="Fuel Station (optional)",
            hint_text="e.g., City CNG Pump",
            border_radius=12,
            dense=True,
            bgcolor=CARD_BG,
        )
        self.wiz_amount = ft.TextField(
            value="",
            hint_text="00",
            prefix=ft.Text("₹ ", size=26, weight=ft.FontWeight.BOLD, color=MIX_COLOR),
            text_align=ft.TextAlign.CENTER,
            text_style=ft.TextStyle(size=32, weight=ft.FontWeight.BOLD, color=MIX_COLOR),
            keyboard_type=ft.KeyboardType.NUMBER,
            border_radius=14,
            bgcolor=CARD_BG,
        )
        self.wiz_pay_toggle = ft.SegmentedButton(
            selected=["UPI"],
            segments=[
                ft.Segment(value="UPI", label=ft.Text("UPI")),
                ft.Segment(value="Cash", label=ft.Text("Cash")),
                ft.Segment(value="Card", label=ft.Text("Card")),
            ],
            on_change=self._on_wiz_pay_change,
        )
        self.wiz_step1 = ft.Column(
            spacing=14,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                self.wiz_station,
                ft.Container(height=6),
                self.wiz_amount,
                ft.Text("ENTER TOTAL AMOUNT", size=11, color=MUTED_TEXT, weight=ft.FontWeight.W_600),
                self.wiz_pay_toggle,
                ft.Row(
                    [
                        ft.FilledButton(
                            content="Next →",
                            bgcolor=DARK_HEADER,
                            on_click=lambda _e: self._wiz_go_step(2),
                            expand=True,
                        )
                    ]
                ),
            ],
        )

        # Step 2: Fuel Price OR Quantity
        self.wiz_computed_pill = ft.Container(
            content=ft.Text("0.00 kg", size=14, weight=ft.FontWeight.BOLD, color=MIX_COLOR),
            bgcolor="#F1F5F9",
            padding=ft.Padding.symmetric(horizontal=14, vertical=6),
            border_radius=12,
        )
        self.wiz_price_or_qty_input = ft.TextField(
            value="95",
            text_align=ft.TextAlign.CENTER,
            text_style=ft.TextStyle(size=30, weight=ft.FontWeight.BOLD, color=MIX_COLOR),
            keyboard_type=ft.KeyboardType.NUMBER,
            border_radius=14,
            bgcolor=CARD_BG,
            on_change=lambda _e: self._update_wiz_step2_preview(),
        )
        self.wiz_step2_caption = ft.Text(
            "ENTER FUEL PRICE (₹/KG)", size=11, color=MUTED_TEXT, weight=ft.FontWeight.W_600
        )
        self.wiz_default_rate_btn = ft.OutlinedButton(
            content="Use ₹95",
            on_click=self._apply_default_rate_chip,
        )
        self.wiz_toggle_qty_btn = ft.TextButton(
            content="Enter quantity instead",
            on_click=self._toggle_wiz_qty_mode,
        )
        self.wiz_step2 = ft.Column(
            spacing=14,
            visible=False,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                ft.Text("COMPUTED QUANTITY", size=11, color=MUTED_TEXT, weight=ft.FontWeight.W_600),
                self.wiz_computed_pill,
                self.wiz_price_or_qty_input,
                self.wiz_step2_caption,
                self.wiz_default_rate_btn,
                self.wiz_toggle_qty_btn,
                ft.Row(
                    [
                        ft.OutlinedButton(
                            content="← Back",
                            on_click=lambda _e: self._wiz_go_step(1),
                            expand=True,
                        ),
                        ft.FilledButton(
                            content="Next →",
                            bgcolor=DARK_HEADER,
                            on_click=lambda _e: self._wiz_go_step(3),
                            expand=True,
                        ),
                    ],
                    spacing=10,
                ),
            ],
        )

        # Step 3: Odometer Reading + Optional Petrol Split (Mix)
        self.wiz_last_odo_pill = ft.Container(
            content=ft.Text("No prior reading", size=13, weight=ft.FontWeight.W_600, color=MIX_COLOR),
            bgcolor="#F1F5F9",
            padding=ft.Padding.symmetric(horizontal=14, vertical=6),
            border_radius=12,
        )
        self.wiz_prev_odo_input = _num_field(
            "Previous Odometer (first fill only)", "", suffix="km"
        )
        self.wiz_odo_input = ft.TextField(
            value="",
            hint_text="16800",
            suffix=ft.Text("kms", size=16, color=MUTED_TEXT),
            text_align=ft.TextAlign.CENTER,
            text_style=ft.TextStyle(size=30, weight=ft.FontWeight.BOLD, color=MIX_COLOR),
            keyboard_type=ft.KeyboardType.NUMBER,
            border_radius=14,
            bgcolor=CARD_BG,
            on_change=lambda _e: self._update_wiz_odo_delta(),
        )
        self.wiz_odo_delta_text = ft.Text(
            "ADD ODOMETER READING", size=11, color=MUTED_TEXT, weight=ft.FontWeight.W_600
        )
        self.wiz_petrol_km_input = _num_field(
            "Petrol Distance in this run (Mix)",
            "0",
            suffix="km",
            hint="e.g., 100 km driven on Petrol",
        )
        self.wiz_petrol_rate_input = _num_field(
            "Petrol Rate", f"{self.store.settings.petrol_rate_per_litre:g}", suffix="₹/L", expand=True
        )
        self.wiz_petrol_est_input = _num_field(
            "Est. Petrol Avg",
            f"{self.store.settings.baseline_petrol_mileage:g}",
            suffix="km/L",
            expand=True,
        )
        self.wiz_mix_box = _card(
            ft.Column(
                spacing=8,
                controls=[
                    _section_header("Mix Split (Exclude Petrol km from CNG)", ft.Icons.COMPARE_ARROWS, PETROL_COLOR),
                    self.wiz_petrol_km_input,
                    ft.Row([self.wiz_petrol_rate_input, self.wiz_petrol_est_input], spacing=8),
                ],
            ),
            border_color="#FDE68A",
            bgcolor="#FFFBEB",
        )
        self.wiz_step3 = ft.Column(
            spacing=12,
            visible=False,
            horizontal_alignment=ft.CrossAxisAlignment.CENTER,
            controls=[
                ft.Text("LAST READING", size=11, color=MUTED_TEXT, weight=ft.FontWeight.W_600),
                self.wiz_last_odo_pill,
                self.wiz_prev_odo_input,
                self.wiz_odo_input,
                self.wiz_odo_delta_text,
                self.wiz_mix_box,
                ft.Row(
                    [
                        ft.OutlinedButton(
                            content="Skip Odo →",
                            on_click=self._wiz_skip_odo,
                            expand=True,
                        ),
                        ft.FilledButton(
                            content="Next →",
                            bgcolor=DARK_HEADER,
                            on_click=lambda _e: self._wiz_go_step(4),
                            expand=True,
                        ),
                    ],
                    spacing=10,
                ),
            ],
        )

        # Step 4: Review & Save Fuel Log (Screenshot 1)
        self.rev_amount_val = ft.Text("₹0", size=15, weight=ft.FontWeight.BOLD, color=MIX_COLOR)
        self.rev_price_val = ft.Text("₹0/KG", size=15, weight=ft.FontWeight.BOLD, color=MIX_COLOR)
        self.rev_qty_val = ft.Text("Quantity: 0.00 kgs", size=13, weight=ft.FontWeight.W_600, color=MIX_COLOR)
        self.rev_odo_val = ft.Text("Skipped", size=15, weight=ft.FontWeight.BOLD, color=MIX_COLOR)
        self.rev_full_tank_switch = ft.Switch(
            value=True,
            on_change=self._on_rev_full_tank_change,
        )
        self.rev_preview_banner = ft.Container(visible=False)
        self.rev_note = ft.TextField(
            label="Note (optional)",
            hint_text="e.g., Highway + City",
            border_radius=12,
            dense=True,
            bgcolor=CARD_BG,
        )
        self.rev_station_label = ft.Text("Not set", size=13, color=CHART_BLUE)
        self.rev_payment_label = ft.Text("UPI", size=13, color=MIX_COLOR, weight=ft.FontWeight.W_600)
        self.rev_save_btn = ft.FilledButton(
            content="Save Fuel Log",
            bgcolor=DARK_HEADER,
            on_click=self._save_wizard_log,
            expand=True,
        )

        self.wiz_step4 = ft.Column(
            spacing=12,
            visible=False,
            controls=[
                _card(
                    ft.Column(
                        spacing=10,
                        controls=[
                            _section_header("Billing Details", ft.Icons.RECEIPT_LONG, MIX_COLOR),
                            ft.Row(
                                [ft.Text("Total Amount", size=13, color=MUTED_TEXT), self.rev_amount_val],
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            ),
                            ft.Row(
                                [ft.Text("Fuel Price", size=13, color=MUTED_TEXT), self.rev_price_val],
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            ),
                            ft.Row(
                                [
                                    self.rev_qty_val,
                                    ft.TextButton(
                                        content="Edit Price/Qty",
                                        on_click=lambda _e: self._wiz_go_step(2, skip_validation=True),
                                    ),
                                ],
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            ),
                            ft.Divider(height=1, color=BORDER_COLOR),
                            ft.Row(
                                [
                                    ft.Text("Odometer Reading", size=13, color=MUTED_TEXT),
                                    ft.Row(
                                        [
                                            self.rev_odo_val,
                                            ft.IconButton(
                                                icon=ft.Icons.EDIT,
                                                icon_size=16,
                                                on_click=lambda _e: self._wiz_go_step(3, skip_validation=True),
                                            ),
                                        ],
                                        spacing=4,
                                    ),
                                ],
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            ),
                            ft.Row(
                                [
                                    ft.Column(
                                        [
                                            ft.Text("Full Tank", size=14, weight=ft.FontWeight.W_600),
                                            ft.Text(
                                                "This helps us calculate mileage.",
                                                size=11,
                                                color=MUTED_TEXT,
                                            ),
                                        ],
                                        spacing=1,
                                        expand=True,
                                    ),
                                    self.rev_full_tank_switch,
                                ],
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            ),
                        ],
                    )
                ),
                self.rev_preview_banner,
                _card(
                    ft.Column(
                        spacing=8,
                        controls=[
                            _section_header("Additional Details", ft.Icons.MORE_HORIZ, MIX_COLOR),
                            ft.Row(
                                [ft.Text("Fuel Station", size=12, color=MUTED_TEXT), self.rev_station_label],
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            ),
                            ft.Row(
                                [ft.Text("Payment Method", size=12, color=MUTED_TEXT), self.rev_payment_label],
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            ),
                            self.rev_note,
                        ],
                    )
                ),
                ft.Row(
                    [
                        ft.OutlinedButton(
                            content="← Back",
                            on_click=lambda _e: self._wiz_go_step(3, skip_validation=True),
                        ),
                        self.rev_save_btn,
                    ],
                    spacing=10,
                ),
            ],
        )

        self.wizard_view = ft.Column(
            spacing=12,
            visible=False,
            controls=[
                ft.Row(
                    [
                        ft.IconButton(
                            icon=ft.Icons.ARROW_BACK,
                            on_click=lambda _e: self._close_log_wizard(),
                        ),
                        self.wiz_title,
                        ft.Container(
                            content=ft.Text(
                                self.store.settings.vehicle_reg,
                                size=11,
                                weight=ft.FontWeight.BOLD,
                                color=MIX_COLOR,
                            ),
                            bgcolor="#E2E8F0",
                            padding=ft.Padding.symmetric(horizontal=8, vertical=4),
                            border_radius=8,
                        ),
                    ],
                    alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                ),
                self.wiz_fuel_toggle,
                self.wiz_progress,
                self.wiz_step1,
                self.wiz_step2,
                self.wiz_step3,
                self.wiz_step4,
            ],
        )

    def _open_log_wizard(
        self,
        preset_station: str = "",
        edit_trip: Optional[TripRecord] = None,
        preset_mode: Optional[str] = None,
    ) -> None:
        self.wizard_active = True
        self.editing_trip_id = edit_trip.id if edit_trip else None
        self.wiz_title.value = "Edit Fuel Log" if edit_trip else "Log Fuel"
        self.rev_save_btn.content = "Update Fuel Log" if edit_trip else "Save Fuel Log"

        s = self.store.settings
        self.log_enter_qty_mode = False
        self.wiz_toggle_qty_btn.content = "Enter quantity instead"

        if edit_trip is not None:
            self.log_fuel_mode = edit_trip.mode
            self.wiz_fuel_toggle.selected = [edit_trip.mode]
            amount = edit_trip.petrol_cost if edit_trip.mode == "petrol" else edit_trip.cng_cost
            qty = edit_trip.petrol_litres if edit_trip.mode == "petrol" else edit_trip.cng_kg
            rate = (amount / qty) if qty > 0 else s.cng_rate_per_kg
            self.wiz_amount.value = f"{amount:g}"
            self.wiz_price_or_qty_input.value = f"{rate:.2f}"
            self.wiz_station.value = edit_trip.fuel_station
            self.log_payment = edit_trip.payment_method or "UPI"
            self.wiz_pay_toggle.selected = [self.log_payment]
            self.wiz_odo_input.value = f"{edit_trip.odometer_km:g}" if edit_trip.odometer_km else ""
            self.wiz_petrol_km_input.value = f"{edit_trip.petrol_km:g}" if edit_trip.mode == "mix" else "0"
            self.rev_full_tank_switch.value = edit_trip.full_tank
            self.log_full_tank = edit_trip.full_tank
            self.rev_note.value = edit_trip.note
            self._wiz_go_step(4, skip_validation=True)
        else:
            mode = preset_mode or "cng"
            self.log_fuel_mode = mode
            self.wiz_fuel_toggle.selected = [mode]
            default_rate = s.petrol_rate_per_litre if mode == "petrol" else s.cng_rate_per_kg
            self.wiz_amount.value = ""
            self.wiz_price_or_qty_input.value = f"{default_rate:g}"
            self.wiz_station.value = preset_station
            self.log_payment = "UPI"
            self.wiz_pay_toggle.selected = ["UPI"]
            self.wiz_odo_input.value = ""
            self.wiz_prev_odo_input.value = ""
            self.wiz_petrol_km_input.value = "0"
            self.wiz_petrol_rate_input.value = f"{s.petrol_rate_per_litre:g}"
            self.wiz_petrol_est_input.value = f"{s.baseline_petrol_mileage:g}"
            self.rev_full_tank_switch.value = True
            self.log_full_tank = True
            self.rev_note.value = ""
            self._wiz_go_step(1, skip_validation=True)

        self._refresh_wizard_visibility()
        self.page.update()

    def _close_log_wizard(self) -> None:
        self.wizard_active = False
        self.editing_trip_id = None
        self._refresh_wizard_visibility()
        self._refresh_dashboard()
        self.page.update()

    def _refresh_wizard_visibility(self) -> None:
        self.wizard_view.visible = self.wizard_active
        self.dashboard_view.visible = (not self.wizard_active) and (self.current_tab == 0)
        self.mix_calc_view.visible = (not self.wizard_active) and (self.current_tab == 1)
        self.settings_view.visible = (not self.wizard_active) and (self.current_tab == 2)
        if self.fab is not None:
            self.fab.visible = (not self.wizard_active) and (self.current_tab == 0)

    def _on_wiz_fuel_change(self, e: ft.ControlEvent) -> None:
        self.log_fuel_mode = next(iter(e.control.selected), "cng")
        s = self.store.settings
        if not self.log_enter_qty_mode:
            rate = s.petrol_rate_per_litre if self.log_fuel_mode == "petrol" else s.cng_rate_per_kg
            self.wiz_price_or_qty_input.value = f"{rate:g}"
        self._sync_wiz_step2_labels()
        self._sync_wiz_step3_labels()
        if self.wizard_step == 4:
            self._sync_wiz_review()
        self.page.update()

    def _on_wiz_pay_change(self, e: ft.ControlEvent) -> None:
        self.log_payment = next(iter(e.control.selected), "UPI")

    def _apply_default_rate_chip(self, _e: ft.ControlEvent) -> None:
        s = self.store.settings
        rate = s.petrol_rate_per_litre if self.log_fuel_mode == "petrol" else s.cng_rate_per_kg
        if self.log_enter_qty_mode:
            self.log_enter_qty_mode = False
            self.wiz_toggle_qty_btn.content = "Enter quantity instead"
        self.wiz_price_or_qty_input.value = f"{rate:g}"
        self._sync_wiz_step2_labels()
        self._update_wiz_step2_preview()
        self.page.update()

    def _toggle_wiz_qty_mode(self, _e: ft.ControlEvent) -> None:
        self.log_enter_qty_mode = not self.log_enter_qty_mode
        self.wiz_toggle_qty_btn.content = (
            "Enter fuel price instead" if self.log_enter_qty_mode else "Enter quantity instead"
        )
        # Convert current value nicely if possible
        amt = _parse_optional_float(self.wiz_amount.value) if self.wiz_amount.value.strip() else None
        cur = _parse_optional_float(self.wiz_price_or_qty_input.value) if self.wiz_price_or_qty_input.value.strip() else None
        if amt and cur and cur > 0:
            self.wiz_price_or_qty_input.value = f"{amt / cur:.2f}"
        self._sync_wiz_step2_labels()
        self._update_wiz_step2_preview()
        self.page.update()

    def _sync_wiz_step2_labels(self) -> None:
        s = self.store.settings
        unit = "L" if self.log_fuel_mode == "petrol" else "kg"
        rate_default = s.petrol_rate_per_litre if self.log_fuel_mode == "petrol" else s.cng_rate_per_kg
        self.wiz_default_rate_btn.content = f"Use ₹{rate_default:g}/{unit}"
        if self.log_enter_qty_mode:
            self.wiz_step2_caption.value = f"ENTER QUANTITY ({unit.upper()})"
        else:
            self.wiz_step2_caption.value = f"ENTER FUEL PRICE (₹/{unit.upper()})"

    def _update_wiz_step2_preview(self) -> None:
        unit = "L" if self.log_fuel_mode == "petrol" else "kg"
        try:
            amt = _parse_optional_float(self.wiz_amount.value) or 0.0
            val = _parse_optional_float(self.wiz_price_or_qty_input.value) or 0.0
        except ValidationError:
            return
        if amt > 0 and val > 0:
            if self.log_enter_qty_mode:
                self.wiz_computed_pill.content = ft.Text(
                    f"Price: ₹{amt / val:.2f}/{unit}", size=13, weight=ft.FontWeight.BOLD, color=MIX_COLOR
                )
            else:
                self.wiz_computed_pill.content = ft.Text(
                    f"Quantity: {amt / val:.2f} {unit}", size=13, weight=ft.FontWeight.BOLD, color=MIX_COLOR
                )
        else:
            self.wiz_computed_pill.content = ft.Text(f"0.00 {unit}", size=13, weight=ft.FontWeight.BOLD, color=MIX_COLOR)

    def _sync_wiz_step3_labels(self) -> None:
        prev = self.store.previous_odometer_for(exclude_trip_id=self.editing_trip_id)
        if prev is not None:
            self.wiz_last_odo_pill.content = ft.Text(
                f"{prev:,.0f} km", size=14, weight=ft.FontWeight.BOLD, color=MIX_COLOR
            )
            self.wiz_prev_odo_input.visible = False
        else:
            self.wiz_last_odo_pill.content = ft.Text(
                "No prior reading", size=13, weight=ft.FontWeight.W_600, color=MUTED_TEXT
            )
            self.wiz_prev_odo_input.visible = True

        # Mix petrol split is shown for MIX or CNG (so user can always separate petrol km!)
        self.wiz_mix_box.visible = self.log_fuel_mode in ("mix", "cng")
        self._update_wiz_odo_delta()

    def _update_wiz_odo_delta(self) -> None:
        prev = self.store.previous_odometer_for(exclude_trip_id=self.editing_trip_id)
        if prev is None:
            try:
                prev = _parse_optional_float(self.wiz_prev_odo_input.value)
            except ValidationError:
                prev = None
        try:
            curr = _parse_optional_float(self.wiz_odo_input.value)
        except ValidationError:
            curr = None

        if prev is not None and curr is not None and curr >= prev:
            self.wiz_odo_delta_text.value = f"{curr - prev:,.1f} km since last reading"
            self.wiz_odo_delta_text.color = CNG_COLOR
        else:
            self.wiz_odo_delta_text.value = "ADD ODOMETER READING"
            self.wiz_odo_delta_text.color = MUTED_TEXT

    def _wiz_skip_odo(self, _e: ft.ControlEvent) -> None:
        self.wiz_odo_input.value = ""
        self._wiz_go_step(4, skip_validation=True)

    def _on_rev_full_tank_change(self, e: ft.ControlEvent) -> None:
        self.log_full_tank = bool(e.control.value)
        self._sync_wiz_review()
        self.page.update()

    def _wiz_go_step(self, target_step: int, skip_validation: bool = False) -> None:
        if not skip_validation:
            try:
                if self.wizard_step == 1 and target_step > 1:
                    amt = _parse_required_float(self.wiz_amount.value, "Total Amount")
                    if amt <= 0:
                        raise ValidationError("Total amount must be greater than 0.")
                elif self.wizard_step == 2 and target_step > 2:
                    val = _parse_required_float(
                        self.wiz_price_or_qty_input.value,
                        "Quantity" if self.log_enter_qty_mode else "Fuel Price",
                    )
                    if val <= 0:
                        raise ValidationError("Price / quantity must be greater than 0.")
                elif self.wizard_step == 3 and target_step > 3:
                    odo = _parse_optional_float(self.wiz_odo_input.value)
                    prev = self.store.previous_odometer_for(exclude_trip_id=self.editing_trip_id)
                    if prev is None:
                        prev = _parse_optional_float(self.wiz_prev_odo_input.value)
                    if odo is not None and prev is not None and odo < prev:
                        raise ValidationError(f"Odometer ({odo:g}) cannot be less than {prev:g} km.")
            except ValidationError as exc:
                self._notify(str(exc), error=True)
                return

        self.wizard_step = target_step
        self.wiz_progress.value = target_step / 4.0
        self.wiz_step1.visible = target_step == 1
        self.wiz_step2.visible = target_step == 2
        self.wiz_step3.visible = target_step == 3
        self.wiz_step4.visible = target_step == 4

        if target_step == 2:
            self._sync_wiz_step2_labels()
            self._update_wiz_step2_preview()
        elif target_step == 3:
            self._sync_wiz_step3_labels()
        elif target_step == 4:
            self._sync_wiz_review()

        self.page.update()

    def _extract_wizard_payload(self) -> tuple[dict, Optional[float], Optional[float]]:
        amt = _parse_required_float(self.wiz_amount.value, "Total Amount")
        step2_val = _parse_required_float(
            self.wiz_price_or_qty_input.value,
            "Quantity" if self.log_enter_qty_mode else "Fuel Price",
        )
        unit_price = None if self.log_enter_qty_mode else step2_val
        quantity = step2_val if self.log_enter_qty_mode else None

        curr_odo = _parse_optional_float(self.wiz_odo_input.value)
        prev_odo = self.store.previous_odometer_for(exclude_trip_id=self.editing_trip_id)
        if prev_odo is None:
            prev_odo = _parse_optional_float(self.wiz_prev_odo_input.value)

        petrol_km = 0.0
        if self.log_fuel_mode in ("mix", "cng"):
            petrol_km = _parse_optional_float(self.wiz_petrol_km_input.value) or 0.0

        petrol_rate = _parse_optional_float(self.wiz_petrol_rate_input.value)
        est_petrol_avg = (
            _parse_optional_float(self.wiz_petrol_est_input.value)
            or self.store.settings.baseline_petrol_mileage
        )

        payload = build_fuel_log_payload(
            mode=self.log_fuel_mode,
            amount_paid=amt,
            unit_price=unit_price,
            quantity=quantity,
            odometer_km=curr_odo,
            previous_odometer_km=prev_odo,
            full_tank=bool(self.rev_full_tank_switch.value),
            petrol_km=petrol_km,
            petrol_rate=petrol_rate,
            assumed_petrol_mileage=est_petrol_avg,
        )
        return payload, curr_odo, prev_odo

    def _sync_wiz_review(self) -> None:
        unit = "L" if self.log_fuel_mode == "petrol" else "kg"
        try:
            payload, curr_odo, _ = self._extract_wizard_payload()
        except ValidationError:
            return

        cng_cost = payload["cng_cost"]
        p_cost = payload["petrol_cost"]
        paid_amt = p_cost if payload["mode"] == "petrol" else cng_cost
        qty = payload["petrol_litres"] if payload["mode"] == "petrol" else payload["cng_kg"]
        rate = (paid_amt / qty) if qty > 0 else 0.0

        self.rev_amount_val.value = f"₹{paid_amt:,.2f}"
        self.rev_price_val.value = f"₹/{unit.upper()} {rate:.2f}"
        self.rev_qty_val.value = f"Quantity: {qty:.2f} {unit}s"
        self.rev_odo_val.value = f"{curr_odo:,.0f} Km" if curr_odo is not None else "Skipped"
        self.rev_station_label.value = self.wiz_station.value.strip() or "Not set"
        self.rev_payment_label.value = self.log_payment

        if payload["cng_mileage_km_per_kg"] is not None:
            msg = f"Pure CNG Mileage: {payload['cng_mileage_km_per_kg']:.2f} km/kg"
            if payload["mode"] == "mix":
                msg += f" ({payload['cng_km']:g} km CNG, {payload['petrol_km']:g} km Petrol excluded)"
            self.rev_preview_banner.content = _card(
                ft.Text(msg, size=13, weight=ft.FontWeight.W_700, color=CNG_COLOR),
                border_color="#99F6E4",
                bgcolor="#F0FDFA",
            )
            self.rev_preview_banner.visible = True
        elif payload["petrol_mileage_km_per_litre"] is not None:
            self.rev_preview_banner.content = _card(
                ft.Text(
                    f"Petrol Mileage: {payload['petrol_mileage_km_per_litre']:.2f} km/L ({payload['petrol_km']:g} km)",
                    size=13,
                    weight=ft.FontWeight.W_700,
                    color=PETROL_COLOR,
                ),
                border_color="#FDE68A",
                bgcolor="#FFFBEB",
            )
            self.rev_preview_banner.visible = True
        else:
            self.rev_preview_banner.visible = False

    def _save_wizard_log(self, _e: ft.ControlEvent) -> None:
        try:
            payload, curr_odo, prev_odo = self._extract_wizard_payload()
        except ValidationError as exc:
            self._notify(str(exc), error=True)
            return

        station = self.wiz_station.value.strip()
        note = self.rev_note.value.strip() or station or f"{payload['mode'].upper()} fill"

        if self.editing_trip_id is not None:
            self.store.update_trip(
                self.editing_trip_id,
                note=note,
                odometer_km=curr_odo,
                full_tank=bool(self.rev_full_tank_switch.value),
                fuel_station=station,
                payment_method=self.log_payment,
                **payload,
            )
            self._notify("Fuel log updated!")
        else:
            saved = self.store.add_trip(
                note=note,
                odometer_km=curr_odo,
                previous_odometer_km=prev_odo,
                full_tank=bool(self.rev_full_tank_switch.value),
                fuel_station=station,
                payment_method=self.log_payment,
                **payload,
            )
            self.selected_month = saved.month_key
            self._notify("Fuel log saved!")

        self.set_curr_odo.value = (
            f"{self.store.settings.current_odometer_km:g}"
            if self.store.settings.current_odometer_km is not None
            else ""
        )
        self.set_init_odo.value = (
            f"{self.store.settings.initial_odometer_km:g}"
            if self.store.settings.initial_odometer_km is not None
            else ""
        )
        self._close_log_wizard()

    # ==================================================================
    # 3. QUICK MIX CALCULATOR TAB
    # ==================================================================
    def _build_mix_calc_controls(self) -> None:
        s = self.store.settings
        self.mix_cng_km = _num_field("CNG Distance", "300", suffix="km", expand=True)
        self.mix_petrol_km = _num_field("Petrol Distance", "100", suffix="km", expand=True)
        self.mix_cng_kg = _num_field("CNG Filled", "9", suffix="kg", expand=True)
        self.mix_cng_rate = _num_field("CNG Rate", f"{s.cng_rate_per_kg:g}", suffix="₹/kg", expand=True)
        self.mix_petrol_rate = _num_field(
            "Petrol Rate", f"{s.petrol_rate_per_litre:g}", suffix="₹/L", expand=True
        )
        self.mix_petrol_avg = _num_field(
            "Petrol Avg", f"{s.baseline_petrol_mileage:g}", suffix="km/L", expand=True
        )
        self.mix_calc_result_box = ft.Column(spacing=10, visible=False)

        self.mix_calc_view = ft.Column(
            spacing=12,
            visible=False,
            controls=[
                _card(
                    ft.Column(
                        spacing=6,
                        controls=[
                            _section_header("Quick Mix Calculator (CNG + Petrol)", ft.Icons.COMPARE_ARROWS, MIX_COLOR),
                            ft.Text(
                                "Calculates pure CNG mileage separately from Petrol km and auto-saves to Fuel Logs.",
                                size=12,
                                color=MUTED_TEXT,
                            ),
                        ],
                    ),
                    border_color="#CBD5E1",
                    bgcolor="#EEF2FF",
                ),
                _card(
                    ft.Column(
                        spacing=10,
                        controls=[
                            ft.Row([self.mix_cng_km, self.mix_petrol_km], spacing=10),
                            ft.Row([self.mix_cng_kg, self.mix_cng_rate], spacing=10),
                            ft.Row([self.mix_petrol_rate, self.mix_petrol_avg], spacing=10),
                            ft.Row(
                                [
                                    ft.FilledButton(
                                        content="Calculate & Save Mix",
                                        icon=ft.Icons.CALCULATE,
                                        bgcolor=CNG_COLOR,
                                        on_click=self._calculate_quick_mix,
                                        expand=True,
                                    )
                                ]
                            ),
                        ],
                    )
                ),
                self.mix_calc_result_box,
            ],
        )

    def _calculate_quick_mix(self, _e: ft.ControlEvent) -> None:
        try:
            cng_km = _parse_required_float(self.mix_cng_km.value, "CNG distance (km)")
            petrol_km = _parse_required_float(self.mix_petrol_km.value, "Petrol distance (km)")
            cng_kg = _parse_required_float(self.mix_cng_kg.value, "CNG filled (kg)")
            cng_rate = _parse_required_float(self.mix_cng_rate.value, "CNG rate (₹/kg)")
            petrol_rate = _parse_optional_float(self.mix_petrol_rate.value)
            petrol_avg = _parse_required_float(self.mix_petrol_avg.value, "Petrol avg (km/L)")

            res = calculate_mix(
                cng_kg=cng_kg,
                cng_km=cng_km,
                petrol_km=petrol_km,
                cng_rate_per_kg=cng_rate,
                petrol_rate_per_litre=petrol_rate,
                assumed_petrol_mileage=petrol_avg,
            )
        except ValidationError as exc:
            self._notify(str(exc), error=True)
            return

        saved = self.store.add_trip(
            mode="mix",
            note=f"{res.cng_km:g} km CNG + {res.petrol_km:g} km Petrol",
            cng_km=res.cng_km,
            petrol_km=res.petrol_km,
            total_km=res.total_km,
            cng_kg=res.cng_kg,
            cng_cost=res.cng_cost,
            cng_mileage_km_per_kg=res.cng_mileage_km_per_kg,
            petrol_litres=res.petrol_litres,
            petrol_cost=res.petrol_cost,
            petrol_mileage_km_per_litre=res.petrol_mileage_km_per_litre,
            petrol_is_estimated=res.petrol_is_estimated,
            total_cost=res.total_cost,
            blended_cost_per_km=res.blended_cost_per_km,
            savings_vs_pure_petrol=res.savings_vs_pure_petrol,
        )
        self.selected_month = saved.month_key

        savings_str = f"₹{res.savings_vs_pure_petrol:,.2f}" if res.savings_vs_pure_petrol is not None else "—"
        self.mix_calc_result_box.controls = [
            _card(
                ft.Column(
                    spacing=8,
                    controls=[
                        ft.Text("PURE CNG MILEAGE", size=11, color=CNG_COLOR, weight=ft.FontWeight.W_700),
                        ft.Text(f"{res.cng_mileage_km_per_kg:.2f} km/kg", size=26, weight=ft.FontWeight.BOLD, color=CNG_COLOR),
                        ft.Row(
                            [
                                _metric_tile("CNG Cost", f"₹{res.cng_cost:,.2f}", f"₹{res.cng_cost_per_km:.2f}/km", CNG_COLOR),
                                _metric_tile("Blended/km", f"₹{res.blended_cost_per_km:.2f}", f"Total ₹{res.total_cost:,.2f}", MIX_COLOR),
                                _metric_tile("Saved", savings_str, f"{res.savings_pct or 0:.1f}% vs petrol", "#15803D"),
                            ],
                            spacing=8,
                        ),
                    ],
                ),
                border_color=CNG_COLOR,
            )
        ]
        self.mix_calc_result_box.visible = True
        self._refresh_dashboard()
        self._notify("Mix mileage calculated & saved to Fuel Logs!")
        self.page.update()

    # ==================================================================
    # 4. SETUP / VEHICLE PROFILE TAB
    # ==================================================================
    def _build_settings_controls(self) -> None:
        s = self.store.settings
        self.set_vehicle = ft.TextField(
            label="Car Model", value=s.vehicle_name, border_radius=12, dense=True, bgcolor=CARD_BG
        )
        self.set_reg = ft.TextField(
            label="Registration No.", value=s.vehicle_reg, border_radius=12, dense=True, bgcolor=CARD_BG
        )
        self.set_cng_rate = _num_field("Default CNG Price", f"{s.cng_rate_per_kg:g}", suffix="₹/kg")
        self.set_petrol_rate = _num_field(
            "Default Petrol Price", f"{s.petrol_rate_per_litre:g}", suffix="₹/L"
        )
        self.set_petrol_avg = _num_field(
            "Baseline Petrol Mileage", f"{s.baseline_petrol_mileage:g}", suffix="km/L"
        )
        self.set_cng_tank = _num_field(
            "CNG Cylinder Reference", f"{s.cng_tank_capacity_kg:g}", suffix="kg"
        )
        self.set_init_odo = _num_field(
            "Starting Odometer (optional)",
            f"{s.initial_odometer_km:g}" if s.initial_odometer_km is not None else "",
            suffix="km",
        )
        self.set_curr_odo = _num_field(
            "Current Odometer (optional)",
            f"{s.current_odometer_km:g}" if s.current_odometer_km is not None else "",
            suffix="km",
        )

        self.settings_view = ft.Column(
            spacing=12,
            visible=False,
            controls=[
                _card(
                    ft.Column(
                        spacing=10,
                        controls=[
                            _section_header("Vehicle & Fuel Defaults", ft.Icons.TUNE, MIX_COLOR),
                            self.set_vehicle,
                            self.set_reg,
                            self.set_cng_rate,
                            self.set_petrol_rate,
                            self.set_petrol_avg,
                            self.set_cng_tank,
                            self.set_init_odo,
                            self.set_curr_odo,
                            ft.FilledButton(
                                content="Save Defaults",
                                icon=ft.Icons.SAVE,
                                bgcolor=DARK_HEADER,
                                on_click=self._save_settings,
                            ),
                        ],
                    )
                )
            ],
        )

    def _save_settings(self, _e: ft.ControlEvent) -> None:
        try:
            cng_rate = _parse_required_float(self.set_cng_rate.value, "Default CNG price")
            petrol_rate = _parse_required_float(self.set_petrol_rate.value, "Default Petrol price")
            petrol_avg = _parse_required_float(self.set_petrol_avg.value, "Baseline Petrol mileage")
            cng_tank = _parse_required_float(self.set_cng_tank.value, "CNG tank capacity")
            init_odo = _parse_optional_float(self.set_init_odo.value)
            curr_odo = _parse_optional_float(self.set_curr_odo.value)
            if cng_rate <= 0 or petrol_rate <= 0 or petrol_avg <= 0 or cng_tank <= 0:
                raise ValidationError("Fuel prices, mileage, and tank capacity must be > 0.")
            if (init_odo is not None and init_odo < 0) or (curr_odo is not None and curr_odo < 0):
                raise ValidationError("Odometer cannot be negative.")
            if init_odo is not None and curr_odo is not None and curr_odo < init_odo:
                raise ValidationError("Current odometer cannot be less than starting odometer.")
        except ValidationError as exc:
            self._notify(str(exc), error=True)
            return

        new_settings = AppSettings(
            vehicle_name=self.set_vehicle.value.strip() or "Tata Punch iCNG",
            vehicle_reg=self.set_reg.value.strip().upper() or "MY PUNCH",
            cng_rate_per_kg=cng_rate,
            petrol_rate_per_litre=petrol_rate,
            baseline_petrol_mileage=petrol_avg,
            cng_tank_capacity_kg=cng_tank,
            initial_odometer_km=init_odo,
            current_odometer_km=curr_odo,
        )
        self.store.update_settings(new_settings)
        self.mix_cng_rate.value = f"{cng_rate:g}"
        self.mix_petrol_rate.value = f"{petrol_rate:g}"
        self.mix_petrol_avg.value = f"{petrol_avg:g}"
        self._refresh_dashboard()
        self._notify("Vehicle defaults saved!")
        self.page.update()

    # ==================================================================
    # SHELL & NAVIGATION
    # ==================================================================
    def _mount_shell(self) -> None:
        self.fab = ft.FloatingActionButton(
            content="Log Fuel",
            icon=ft.Icons.ADD,
            bgcolor=DARK_HEADER,
            foreground_color=ft.Colors.WHITE,
            on_click=lambda _e: self._open_log_wizard(),
        )
        self.page.floating_action_button = self.fab
        self.page.floating_action_button_location = ft.FloatingActionButtonLocation.CENTER_FLOAT

        self.nav_bar = ft.NavigationBar(
            selected_index=0,
            indicator_color=CNG_BG,
            bgcolor=CARD_BG,
            on_change=self._on_nav_change,
            destinations=[
                ft.NavigationBarDestination(icon=ft.Icons.ACCOUNT_BALANCE_WALLET, label="Fuel Logs"),
                ft.NavigationBarDestination(icon=ft.Icons.COMPARE_ARROWS, label="Mix Calc"),
                ft.NavigationBarDestination(icon=ft.Icons.DIRECTIONS_CAR, label="Vehicle"),
            ],
        )
        self.page.navigation_bar = self.nav_bar

        body = ft.Container(
            padding=14,
            content=ft.Column(
                spacing=12,
                controls=[
                    self.dashboard_view,
                    self.wizard_view,
                    self.mix_calc_view,
                    self.settings_view,
                ],
            ),
        )

        self.page.add(
            ft.Column(
                spacing=0,
                expand=True,
                controls=[
                    self.dark_header,
                    ft.Column(controls=[body], scroll=ft.ScrollMode.AUTO, expand=True),
                ],
            )
        )
        self._refresh_wizard_visibility()

    def _switch_tab(self, idx: int) -> None:
        self.wizard_active = False
        self.current_tab = idx
        self.nav_bar.selected_index = idx
        if idx == 0:
            self._refresh_dashboard()
        self._refresh_wizard_visibility()
        self.page.update()

    def _on_nav_change(self, e: ft.ControlEvent) -> None:
        self._switch_tab(e.control.selected_index)


def main(page: ft.Page) -> None:
    PunchMileageApp(page)


if __name__ == "__main__":
    ft.run(main)
