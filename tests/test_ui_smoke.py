"""Smoke tests for the Flet Fuel Log dashboard, 4-step wizard, and area chart."""

import tempfile
import types
import unittest
from pathlib import Path

from main import PunchMileageApp
from punch_mileage.chart import ChartSeries, build_line_chart
from punch_mileage.storage import TripStore


class _DummyWindow:
    width = 0
    height = 0
    min_width = 0


class _DummyPage:
    def __init__(self) -> None:
        self.window = _DummyWindow()
        self.controls = []
        self.dialogs = []
        self.title = ""
        self.bgcolor = ""
        self.theme_mode = None
        self.theme = None
        self.padding = 0
        self.appbar = None
        self.navigation_bar = None
        self.floating_action_button = None
        self.floating_action_button_location = None

    def add(self, *controls) -> None:
        self.controls.extend(controls)

    def update(self) -> None:
        pass

    def show_dialog(self, dialog) -> None:
        self.dialogs.append(dialog)

    def pop_dialog(self) -> None:
        if self.dialogs:
            self.dialogs.pop()


class TestUISmoke(unittest.TestCase):
    def test_log_fuel_wizard_mix_edit_and_dashboard_views(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = TripStore(Path(tmpdir) / "ui_test.json")
            page = _DummyPage()
            app = PunchMileageApp(page, store=store)

            self.assertEqual(app.stats_scope, "monthly")
            self.assertEqual(len(store.trips), 0)

            # 1. Open Log Fuel wizard -> first CNG fill (₹800 @ 104.58/kg, odo 16670)
            app._open_log_wizard(preset_station="City CNG")
            self.assertTrue(app.wizard_active)
            app.wiz_amount.value = "800"
            app._wiz_go_step(2)
            app.wiz_price_or_qty_input.value = "104.58"
            app._wiz_go_step(3)
            self.assertTrue(app.wiz_prev_odo_input.visible)
            app.wiz_prev_odo_input.value = "16446"
            app.wiz_odo_input.value = "16670"
            app._wiz_go_step(4)
            app._save_wizard_log(None)

            self.assertFalse(app.wizard_active)
            self.assertEqual(len(store.trips), 1)
            self.assertEqual(store.settings.current_odometer_km, 16670.0)
            self.assertAlmostEqual(store.trips[0].cng_kg, 7.65, places=2)

            # 2. Second fill via MIX: Last reading 16670 -> 17070 (400 km), 100 km Petrol, ₹855 @ ₹95/kg
            app._open_log_wizard(preset_mode="mix")
            app.wiz_amount.value = "855"
            app._wiz_go_step(2)
            app.wiz_price_or_qty_input.value = "95"
            app._wiz_go_step(3)
            self.assertFalse(app.wiz_prev_odo_input.visible)
            app.wiz_odo_input.value = "17070"
            app.wiz_petrol_km_input.value = "100"
            app._wiz_go_step(4)
            app._save_wizard_log(None)

            self.assertEqual(len(store.trips), 2)
            self.assertEqual(store.trips[0].mode, "mix")
            self.assertEqual(store.trips[0].cng_km, 300.0)
            self.assertEqual(store.trips[0].cng_mileage_km_per_kg, 33.33)
            self.assertEqual(store.settings.current_odometer_km, 17070.0)

            # 3. Open transaction detail & edit log
            import flet as ft
            app._open_detail_dialog(store.trips[0])
            self.assertIsInstance(page.dialogs[-1], ft.AlertDialog)
            page.pop_dialog()
            app._open_log_wizard(edit_trip=store.trips[0])
            self.assertTrue(app.wizard_active)
            app.rev_note.value = "Edited Mix Run"
            app._save_wizard_log(None)
            self.assertEqual(store.trips[0].note, "Edited Mix Run")

            # 4. Dashboard chart & scope toggles (Spent vs Mileage, Monthly/Weekly/All)
            app._on_chart_metric_change(
                types.SimpleNamespace(control=types.SimpleNamespace(selected=["mileage"]))
            )
            for scope in ("weekly", "all", "monthly"):
                app._on_scope_change(
                    types.SimpleNamespace(control=types.SimpleNamespace(selected=[scope]))
                )
            self.assertEqual(app.stats_scope, "monthly")

            # 5. Quick Mix Calc tab auto-saves too
            app._switch_tab(1)
            app._calculate_quick_mix(None)
            self.assertEqual(len(store.trips), 3)
            self.assertTrue(app.mix_calc_result_box.visible)

            # 6. Vehicle Setup tab
            app._switch_tab(2)
            app.set_reg.value = "DL01AB1234"
            app._save_settings(None)
            self.assertEqual(store.settings.vehicle_reg, "DL01AB1234")

    def test_area_line_chart_handles_empty_single_and_multi_points(self) -> None:
        self.assertIsNotNone(build_line_chart([], []))
        self.assertIsNotNone(
            build_line_chart(
                ["06 Dec"],
                [ChartSeries(name="CNG", color="#0F766E", values=[33.33])],
            )
        )
        self.assertIsNotNone(
            build_line_chart(
                ["1", "9", "17", "25"],
                [
                    ChartSeries(name="Nov 2026", color="#2563EB", values=[800, 1550, 1550, 2977]),
                ],
                y_prefix="₹",
            )
        )


if __name__ == "__main__":
    unittest.main()
