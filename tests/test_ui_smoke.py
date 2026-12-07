"""Smoke tests for the Flet Fuel Log dashboard, auth/guest flows, multi-car, and wizard."""

import tempfile
import types
import unittest
from pathlib import Path

import flet as ft

from cng_fuel_log.chart import ChartSeries, build_line_chart
from cng_fuel_log.presets import CUSTOM_CAR_OPTION
from cng_fuel_log.storage import TripStore
from main import CNGFuelLogApp, _sanitize_float_text
from tests.test_cloud_and_multicar import _make_mock_supabase


class _DummyWindow:
    width = 0
    height = 0
    min_width = 0


class _DummyPage:
    def __init__(self) -> None:
        self.window = _DummyWindow()
        self.controls = []
        self.dialogs = []
        self.services = []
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

    def run_task(self, coro_fn, *args, **kwargs) -> None:
        pass


class TestUISmoke(unittest.TestCase):
    def test_guest_to_signup_auto_sync_and_fuel_flows(self) -> None:
        client, remote_state = _make_mock_supabase()
        with tempfile.TemporaryDirectory() as tmpdir:
            store = TripStore(Path(tmpdir) / "ui_test.json")
            page = _DummyPage()
            app = CNGFuelLogApp(page, store=store, supabase_client=client)

            # Starts on Auth view when neither signed in nor guest
            self.assertTrue(app.auth_screen_active)
            self.assertTrue(app.auth_view.visible)

            # 1. Continue as Guest -> local only, no cloud requests
            app._on_continue_as_guest(None)
            self.assertFalse(app.auth_screen_active)
            self.assertTrue(store.is_guest)

            # 2. Log a CNG fill in Guest Mode (price starts empty — user enters on their own)
            app._open_log_wizard(preset_station="City CNG")
            self.assertEqual(app.wiz_price_or_qty_input.value, "")
            app.wiz_amount.value = "855"
            app._wiz_go_step(2)
            self.assertFalse(app.wiz_default_rate_btn.visible)
            self.assertEqual(app.wiz_price_or_qty_input.value, "")
            app.wiz_price_or_qty_input.value = "95"
            app._wiz_go_step(3)
            app.wiz_prev_odo_input.value = "10000"
            app.wiz_odo_input.value = "10300"
            app._wiz_go_step(4)
            app._save_wizard_log(None)
            self.assertEqual(len(store.trips), 1)
            self.assertEqual(len(remote_state["requests"]), 0)

            # 3. Open Sign Up with Name, Email, Custom Car ("Other"), and Diesel/Mix -> auto-uploads guest log!
            app._open_auth_screen("signup")
            app.auth_name.value = "Ananya Verma"
            app.auth_email.value = "ananya@example.com"
            app.auth_password.value = "secret123"
            app.auth_car_dropdown.value = CUSTOM_CAR_OPTION
            app._on_auth_car_select(None)
            self.assertTrue(app.auth_custom_car.visible)
            app.auth_custom_car.value = "Custom Touring Car"
            app.auth_fuel_dropdown.value = "cng_diesel"
            app.auth_car_reg.value = "KA01AB9999"
            app._on_auth_submit(None)

            self.assertFalse(app.auth_screen_active)
            self.assertFalse(store.is_guest)
            self.assertEqual(len(remote_state["fuel_logs"]), 1)
            self.assertTrue(any(v.vehicle_name == "Custom Touring Car" for v in store.vehicles))

            # 4. Log a Diesel fill on the new car -> syncs immediately
            app._open_log_wizard(preset_mode="diesel")
            app.wiz_amount.value = "920"
            app._wiz_go_step(2)
            app.wiz_price_or_qty_input.value = "92"
            app._wiz_go_step(3)
            app.wiz_prev_odo_input.value = "20000"
            app.wiz_odo_input.value = "20200"
            app._wiz_go_step(4)
            app._save_wizard_log(None)
            self.assertEqual(len(remote_state["fuel_logs"]), 2)

            # 5. Detail dialog + Quick Mix Calc tab (CNG + Diesel)
            app._open_detail_dialog(store.trips[0])
            self.assertIsInstance(page.dialogs[-1], ft.AlertDialog)
            page.pop_dialog()

            app._switch_tab(1)
            app._on_mix_calc_liquid_change(
                types.SimpleNamespace(control=types.SimpleNamespace(selected=["diesel"]))
            )
            app.mix_cng_rate.value = "96"
            app._calculate_quick_mix(None)
            self.assertTrue(app.mix_calc_result_box.visible)
            self.assertEqual(len(remote_state["fuel_logs"]), 3)

            # 6. Clear logs resets odometer & rates so next log starts fresh
            app._switch_tab(0)
            app._confirm_clear_history(None)
            confirm_dlg = page.dialogs[-1]
            confirm_dlg.actions[1].on_click(None)
            self.assertEqual(len(store.trips_for_active_vehicle()), 0)
            self.assertIsNone(store.previous_odometer_for())
            app._open_log_wizard()
            app.wiz_amount.value = "500"
            app._wiz_go_step(2)
            self.assertEqual(app.wiz_price_or_qty_input.value, "")
            self.assertFalse(app.wiz_default_rate_btn.visible)
            app.wiz_price_or_qty_input.value = "92"
            app._wiz_go_step(3)
            self.assertTrue(app.wiz_prev_odo_input.visible)
            app._close_log_wizard()

            # 7. Vehicle & Account tab
            app._switch_tab(2)
            self.assertFalse(app.auth_screen_active)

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
                [ChartSeries(name="Dec 2026", color="#2563EB", values=[800, 1550, 1550, 2977])],
                y_prefix="₹",
            )
        )

    def test_numeric_fields_enforce_float_only_and_number_keyboard(self) -> None:
        self.assertEqual(_sanitize_float_text("abc"), "")
        self.assertEqual(_sanitize_float_text("95abc.50xyz"), "95.50")
        self.assertEqual(_sanitize_float_text("92.5.4"), "92.54")

        with tempfile.TemporaryDirectory() as tmpdir:
            store = TripStore(Path(tmpdir) / "num.json")
            page = _DummyPage()
            app = CNGFuelLogApp(page, store=store)

            for field in (
                app.wiz_amount,
                app.wiz_price_or_qty_input,
                app.wiz_odo_input,
                app.mix_cng_rate,
                app.set_cng_rate,
            ):
                self.assertEqual(field.keyboard_type, ft.KeyboardType.NUMBER)
                self.assertFalse(field.autocorrect)
                self.assertFalse(field.enable_suggestions)
                self.assertIsNotNone(field.input_filter)
                self.assertEqual(field.input_filter.regex_string, r"[0-9.]")

            app.wiz_price_or_qty_input.value = "95.4a.2"
            app.wiz_price_or_qty_input.on_change(
                types.SimpleNamespace(control=app.wiz_price_or_qty_input)
            )
            self.assertEqual(app.wiz_price_or_qty_input.value, "95.42")


if __name__ == "__main__":
    unittest.main()
