"""Dual-Fuel CNG, Petrol & Diesel Fuel Log & Mix Mileage mobile app (Flet + Supabase).

Run locally:
    python main.py
    flet run main.py
    flet run --android main.py   # Preview on phone with the Flet app
"""

from __future__ import annotations

import asyncio
from calendar import monthrange
from datetime import datetime
from typing import Optional

import flet as ft

from cng_fuel_log.calculator import ValidationError, calculate_mix
from cng_fuel_log.chart import ChartSeries, build_line_chart
from cng_fuel_log.presets import (
    CAR_PRESET_MAP,
    CAR_PRESETS,
    CUSTOM_CAR_OPTION,
    FUEL_CONFIG_LABELS,
    FUEL_CONFIG_OPTIONS,
    FuelConfig,
)
from cng_fuel_log.storage import (
    TripRecord,
    TripStore,
    VehicleProfile,
    build_fuel_log_payload,
    format_month_label,
)
from cng_fuel_log.supabase_client import (
    LocalOAuthCallbackServer,
    SupabaseClient,
    SupabaseError,
    extract_oauth_code_or_tokens,
    generate_pkce_pair,
)

CNG_COLOR = "#0F766E"
CNG_BG = "#CCFBF1"
PETROL_COLOR = "#D97706"
PETROL_BG = "#FEF3C7"
DIESEL_COLOR = "#7C3AED"
DIESEL_BG = "#EDE9FE"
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


FLOAT_INPUT_FILTER = ft.InputFilter(
    regex_string=r"[0-9.]",
    allow=True,
    replacement_string="",
)


def _sanitize_float_text(raw: str) -> str:
    """Keep digits and at most one decimal point."""
    filtered = "".join(ch for ch in raw if ch.isdigit() or ch == ".")
    if filtered.count(".") <= 1:
        return filtered
    first, rest = filtered.split(".", 1)
    return f"{first}.{rest.replace('.', '')}"


def _make_float_on_change(callback=None):
    def _handler(e: ft.ControlEvent) -> None:
        ctrl = e.control
        cleaned = _sanitize_float_text(ctrl.value or "")
        if cleaned != (ctrl.value or ""):
            ctrl.value = cleaned
            try:
                ctrl.update()
            except RuntimeError:
                pass
        if callback is not None:
            callback(e)

    return _handler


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
        input_filter=FLOAT_INPUT_FILTER,
        autocorrect=False,
        enable_suggestions=False,
        smart_dashes_type=False,
        smart_quotes_type=False,
        capitalization=ft.TextCapitalization.NONE,
        border_radius=12,
        dense=True,
        bgcolor=CARD_BG,
        expand=expand,
        on_change=_make_float_on_change(on_change),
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


def _car_dropdown_options() -> list[ft.dropdown.Option]:
    opts = [ft.dropdown.Option(key=p.name, text=p.name) for p in CAR_PRESETS]
    opts.append(ft.dropdown.Option(key=CUSTOM_CAR_OPTION, text=CUSTOM_CAR_OPTION))
    return opts


def _fuel_config_options() -> list[ft.dropdown.Option]:
    return [ft.dropdown.Option(key=k, text=label) for k, label in FUEL_CONFIG_OPTIONS]


class CNGFuelLogApp:
    """Controller for the open dual-fuel CNG/Petrol/Diesel Fuel Log mobile UI."""

    def __init__(
        self,
        page: ft.Page,
        store: Optional[TripStore] = None,
        supabase_client: Optional[SupabaseClient] = None,
    ) -> None:
        self.page = page
        self.store = store or TripStore()
        self._supa_override = supabase_client
        self.current_tab = 0  # 0: Fuel Logs, 1: Mix Calc, 2: Vehicle & Account

        # Show auth screen on first launch unless already signed in or guest chosen
        self.auth_screen_active = (self.store.session is None) and (not self.store.guest_chosen)

        # Dashboard state (Monthly default with Weekly and All/Lifetime options)
        self.stats_scope = "monthly"
        self.chart_metric = "spent"
        self.selected_month = datetime.now().strftime("%Y-%m")

        # Log Fuel wizard state
        self.wizard_active = False
        self.wizard_step = 1
        self.editing_trip_id: Optional[str] = None
        self.log_fuel_mode = "cng"  # "cng", "petrol", "diesel", "mix"
        self.log_mix_liquid = "petrol"  # "petrol" or "diesel"
        self.log_enter_qty_mode = False
        self.log_payment = "UPI"
        self.log_full_tank = True

        self.url_launcher = ft.UrlLauncher()
        if hasattr(self.page, "services"):
            self.page.services.append(self.url_launcher)

        self._configure_page()
        self._build_auth_controls()
        self._build_dashboard_controls()
        self._build_wizard_controls()
        self._build_mix_calc_controls()
        self._build_settings_controls()
        self._mount_shell()
        self._refresh_dashboard()
        self._refresh_account_panel()

    def _configure_page(self) -> None:
        self.page.title = "CNG Mix Fuel Log"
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

    def _get_supa_client(self) -> SupabaseClient:
        if self._supa_override is not None:
            return self._supa_override
        return SupabaseClient(self.store.cloud_config)

    # ==================================================================
    # 0. AUTHENTICATION VIEW (EMAIL+PASS, GOOGLE SIGN-IN, GUEST MODE)
    # ==================================================================
    def _build_auth_controls(self) -> None:
        self.auth_mode = "signin"  # "signin" or "signup"
        self.auth_mode_toggle = ft.SegmentedButton(
            selected=["signin"],
            segments=[
                ft.Segment(value="signin", label=ft.Text("Sign In")),
                ft.Segment(value="signup", label=ft.Text("Sign Up")),
            ],
            on_change=self._on_auth_mode_change,
        )

        self.auth_name = ft.TextField(
            label="Full Name",
            hint_text="e.g., Rahul Sharma",
            border_radius=12,
            dense=True,
            bgcolor=CARD_BG,
            visible=False,
        )
        self.auth_email = ft.TextField(
            label="Email ID",
            hint_text="you@example.com",
            keyboard_type=ft.KeyboardType.EMAIL,
            border_radius=12,
            dense=True,
            bgcolor=CARD_BG,
        )
        self.auth_password = ft.TextField(
            label="Password",
            password=True,
            can_reveal_password=True,
            border_radius=12,
            dense=True,
            bgcolor=CARD_BG,
        )

        # Car selection during Sign Up (with "Other" custom car fallback + fuel config)
        self.auth_car_dropdown = ft.Dropdown(
            label="Which car do you drive?",
            value=CAR_PRESETS[0].name,
            options=_car_dropdown_options(),
            on_select=self._on_auth_car_select,
            border_radius=12,
            dense=True,
            enable_search=True,
        )
        self.auth_custom_car = ft.TextField(
            label="Your Car Name",
            hint_text="e.g., Skoda Slavia / Custom Car",
            border_radius=12,
            dense=True,
            bgcolor=CARD_BG,
            visible=False,
        )
        self.auth_fuel_dropdown = ft.Dropdown(
            label="Fuel Type",
            value=CAR_PRESETS[0].default_fuel_config,
            options=_fuel_config_options(),
            border_radius=12,
            dense=True,
        )
        self.auth_car_reg = ft.TextField(
            label="Registration No. (optional)",
            hint_text="e.g., DL01AB1234",
            border_radius=12,
            dense=True,
            bgcolor=CARD_BG,
        )
        self.auth_signup_car_box = ft.Column(
            spacing=8,
            visible=False,
            controls=[
                self.auth_car_dropdown,
                self.auth_custom_car,
                self.auth_fuel_dropdown,
                self.auth_car_reg,
            ],
        )

        self.auth_submit_btn = ft.FilledButton(
            content="Sign In",
            icon=ft.Icons.LOGIN,
            bgcolor=DARK_HEADER,
            on_click=self._on_auth_submit,
            expand=True,
        )
        self.auth_google_btn = ft.OutlinedButton(
            content="Continue with Google",
            icon=ft.Icons.ACCOUNT_CIRCLE,
            on_click=self._on_google_signin_clicked,
            expand=True,
        )
        self.auth_guest_btn = ft.TextButton(
            content="Continue as Guest (Local Only)",
            icon=ft.Icons.PERSON_OUTLINE,
            on_click=self._on_continue_as_guest,
        )

        self.auth_cloud_hint = ft.Text(
            "", size=11, color=PETROL_COLOR, text_align=ft.TextAlign.CENTER
        )

        self.auth_view = ft.Column(
            spacing=12,
            visible=self.auth_screen_active,
            controls=[
                _card(
                    ft.Column(
                        spacing=6,
                        controls=[
                            ft.Text(
                                "Welcome to CNG Mix Fuel Log",
                                size=18,
                                weight=ft.FontWeight.BOLD,
                                color=MIX_COLOR,
                            ),
                            ft.Text(
                                "Track CNG, Petrol, Diesel & Mix mileage for all your cars. Sign in to sync to cloud, or continue as Guest locally.",
                                size=12,
                                color=MUTED_TEXT,
                            ),
                        ],
                    ),
                    border_color="#99F6E4",
                    bgcolor="#F0FDFA",
                ),
                _card(
                    ft.Column(
                        spacing=10,
                        controls=[
                            self.auth_mode_toggle,
                            self.auth_name,
                            self.auth_email,
                            self.auth_password,
                            self.auth_signup_car_box,
                            ft.Row([self.auth_submit_btn]),
                            ft.Row([self.auth_google_btn]),
                            self.auth_cloud_hint,
                            ft.Divider(height=1, color=BORDER_COLOR),
                            ft.Column(
                                horizontal_alignment=ft.CrossAxisAlignment.CENTER,
                                spacing=2,
                                controls=[
                                    self.auth_guest_btn,
                                    ft.Text(
                                        "Guest mode saves locally only (no cloud sync). Signing in later automatically uploads your guest logs.",
                                        size=11,
                                        color=MUTED_TEXT,
                                        text_align=ft.TextAlign.CENTER,
                                    ),
                                ],
                            ),
                        ],
                    )
                ),
            ],
        )

    def _on_auth_mode_change(self, e: ft.ControlEvent) -> None:
        self.auth_mode = next(iter(e.control.selected), "signin")
        is_signup = self.auth_mode == "signup"
        self.auth_name.visible = is_signup
        self.auth_signup_car_box.visible = is_signup
        self.auth_submit_btn.content = "Create Account" if is_signup else "Sign In"
        self.auth_google_btn.content = "Sign Up with Google" if is_signup else "Continue with Google"
        self.page.update()

    def _on_auth_car_select(self, e: ft.ControlEvent) -> None:
        chosen = self.auth_car_dropdown.value or ""
        is_custom = chosen == CUSTOM_CAR_OPTION
        self.auth_custom_car.visible = is_custom
        if not is_custom and chosen in CAR_PRESET_MAP:
            self.auth_fuel_dropdown.value = CAR_PRESET_MAP[chosen].default_fuel_config
        self.page.update()

    def _build_signup_vehicle_from_auth(self) -> VehicleProfile:
        chosen = self.auth_car_dropdown.value or CAR_PRESETS[0].name
        if chosen == CUSTOM_CAR_OPTION:
            car_name = self.auth_custom_car.value.strip()
            if not car_name:
                raise ValidationError("Please enter your car name.")
            preset = None
        else:
            car_name = chosen
            preset = CAR_PRESET_MAP.get(chosen)

        fuel_cfg: FuelConfig = self.auth_fuel_dropdown.value or "cng_petrol"  # type: ignore[assignment]
        reg = self.auth_car_reg.value.strip().upper() or "MY CAR"
        baseline = preset.default_liquid_mileage if preset else 18.0
        tank = preset.default_cng_tank_kg if (preset and preset.default_cng_tank_kg > 0) else 9.5

        return VehicleProfile(
            id=f"veh_{datetime.now().strftime('%H%M%S%f')[:10]}",
            vehicle_name=car_name,
            vehicle_reg=reg,
            fuel_config=fuel_cfg,
            baseline_petrol_mileage=baseline,
            cng_tank_capacity_kg=tank,
            is_default_placeholder=False,
        )

    def _refresh_auth_hint(self) -> None:
        if self.store.cloud_config.is_configured or self._supa_override is not None:
            self.auth_cloud_hint.value = ""
        else:
            self.auth_cloud_hint.value = (
                "Tip: Configure Supabase URL & Anon Key below to enable Cloud Auth & Sync."
            )

    def _open_auth_screen(self, mode: str = "signin") -> None:
        self.auth_mode = mode
        self.auth_mode_toggle.selected = [mode]
        is_signup = mode == "signup"
        self.auth_name.visible = is_signup
        self.auth_signup_car_box.visible = is_signup
        self.auth_submit_btn.content = "Create Account" if is_signup else "Sign In"
        self.auth_google_btn.content = "Sign Up with Google" if is_signup else "Continue with Google"
        self.auth_screen_active = True
        self.wizard_active = False
        self._refresh_auth_hint()
        self._refresh_view_visibility()
        self.page.update()

    def _on_continue_as_guest(self, _e: ft.ControlEvent) -> None:
        self.store.enter_guest_mode()
        self.auth_screen_active = False
        self._refresh_dashboard()
        self._refresh_account_panel()
        self._refresh_view_visibility()
        self._notify("Guest Mode active (saved locally on this device only).")
        self.page.update()

    def _finish_cloud_login(
        self,
        session,
        signup_vehicle: Optional[VehicleProfile] = None,
    ) -> None:
        client = self._get_supa_client()
        up_vehs, up_logs = self.store.sync_after_login(
            session, client=client, signup_vehicle=signup_vehicle
        )
        self.auth_screen_active = False
        self._refresh_settings_inputs()
        self._refresh_dashboard()
        self._refresh_account_panel()
        self._refresh_view_visibility()
        if up_logs > 0 or up_vehs > 0:
            self._notify(
                f"Signed in! Auto-uploaded {up_logs} guest log(s) and {up_vehs} car(s) to cloud."
            )
        else:
            self._notify(f"Signed in as {session.full_name or session.email}!")
        self.page.update()

    def _on_auth_submit(self, _e: ft.ControlEvent) -> None:
        email = self.auth_email.value.strip()
        password = self.auth_password.value
        if not email or "@" not in email:
            self._notify("Enter a valid email ID.", error=True)
            return
        if len(password) < 6:
            self._notify("Password must be at least 6 characters.", error=True)
            return

        client = self._get_supa_client()
        if self.auth_mode == "signup":
            full_name = self.auth_name.value.strip()
            if not full_name:
                self._notify("Please enter your full name.", error=True)
                return
            try:
                signup_vehicle = self._build_signup_vehicle_from_auth()
                session, needs_confirm, msg = client.sign_up_email(email, password, full_name)
            except (ValidationError, SupabaseError) as exc:
                self._notify(str(exc), error=True)
                return

            if needs_confirm or session is None:
                # Save chosen vehicle locally so it auto-uploads when user confirms & signs in!
                self.store.add_vehicle(signup_vehicle, make_active=True, client=None)
                self.auth_mode = "signin"
                self.auth_mode_toggle.selected = ["signin"]
                self.auth_name.visible = False
                self.auth_signup_car_box.visible = False
                self.auth_submit_btn.content = "Sign In"
                self._notify(msg)
                self.page.update()
                return

            try:
                self._finish_cloud_login(session, signup_vehicle=signup_vehicle)
            except SupabaseError as exc:
                self._notify(str(exc), error=True)
            return

        # Sign In
        try:
            session = client.sign_in_email(email, password)
            self._finish_cloud_login(session)
        except SupabaseError as exc:
            self._notify(str(exc), error=True)

    def _on_google_signin_clicked(self, _e: ft.ControlEvent) -> None:
        client = self._get_supa_client()
        if not client.config.is_configured:
            self._notify(
                "Configure Supabase URL & Anon Key first to use Google Sign-In.",
                error=True,
            )
            return

        signup_vehicle: Optional[VehicleProfile] = None
        if self.auth_mode == "signup":
            try:
                signup_vehicle = self._build_signup_vehicle_from_auth()
            except ValidationError as exc:
                self._notify(str(exc), error=True)
                return

        verifier, challenge = generate_pkce_pair()
        callback_srv = LocalOAuthCallbackServer()
        oauth_url = client.build_google_oauth_url(callback_srv.redirect_uri, challenge)

        manual_code_field = ft.TextField(
            label="Or paste redirected URL / code (if browser didn't return automatically)",
            hint_text="http://127.0.0.1:.../callback?code=...",
            border_radius=12,
            dense=True,
        )
        cancelled = {"flag": False}

        def complete_from_manual(_ev: ft.ControlEvent) -> None:
            raw = manual_code_field.value.strip()
            code, tokens = extract_oauth_code_or_tokens(raw)
            try:
                if code:
                    session = client.exchange_pkce_code(code, verifier)
                elif tokens and tokens.get("access_token"):
                    session = client.fetch_user_from_token(
                        tokens["access_token"], tokens.get("refresh_token", "")
                    )
                else:
                    self._notify("Could not find an auth code or token in that text.", error=True)
                    return
                cancelled["flag"] = True
                callback_srv.close()
                self.page.pop_dialog()
                self._finish_cloud_login(session, signup_vehicle=signup_vehicle)
            except SupabaseError as exc:
                self._notify(str(exc), error=True)

        def cancel_google(_ev: ft.ControlEvent) -> None:
            cancelled["flag"] = True
            callback_srv.close()
            self.page.pop_dialog()

        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("Complete Google Sign-In"),
            content=ft.Column(
                tight=True,
                spacing=10,
                controls=[
                    ft.Text(
                        "Finish signing in with Google in the browser that just opened. This dialog closes automatically once redirected.",
                        size=12,
                        color=MUTED_TEXT,
                    ),
                    manual_code_field,
                ],
            ),
            actions=[
                ft.TextButton(content="Cancel", on_click=cancel_google),
                ft.FilledButton(content="Verify Code", bgcolor=DARK_HEADER, on_click=complete_from_manual),
            ],
        )
        self.page.show_dialog(dialog)

        async def _launch_and_wait() -> None:
            try:
                await self.url_launcher.launch_url(oauth_url)
                code = await asyncio.to_thread(callback_srv.wait_for_code, 180.0)
                if cancelled["flag"]:
                    return
                if code:
                    session = await asyncio.to_thread(client.exchange_pkce_code, code, verifier)
                    self.page.pop_dialog()
                    self._finish_cloud_login(session, signup_vehicle=signup_vehicle)
            except Exception as exc:
                if not cancelled["flag"]:
                    self._notify(f"Google Sign-In failed: {exc}", error=True)
            finally:
                callback_srv.close()

        self.page.run_task(_launch_and_wait)

    # ==================================================================
    # 1. FUEL LOGS DASHBOARD (HOME) + MULTI-CAR HEADER
    # ==================================================================
    def _build_dashboard_controls(self) -> None:
        self.header_reg = ft.Text(
            self.store.active_vehicle.vehicle_reg,
            size=15,
            weight=ft.FontWeight.BOLD,
            color=ft.Colors.WHITE,
        )
        self.header_sub = ft.Text(
            "",
            size=11,
            color="#94A3B8",
        )
        self.header_sync_badge = ft.Container(
            padding=ft.Padding.symmetric(horizontal=10, vertical=5),
            border_radius=12,
            bgcolor="#1F2937",
            content=ft.Text("Guest", size=11, color=ft.Colors.WHITE, weight=ft.FontWeight.W_600),
            on_click=self._on_header_sync_clicked,
        )

        self.dark_header = ft.Container(
            bgcolor=DARK_HEADER,
            padding=ft.Padding.symmetric(horizontal=14, vertical=10),
            content=ft.Row(
                [
                    ft.Container(
                        on_click=lambda _e: self._open_car_switcher_dialog(),
                        content=ft.Row(
                            [
                                ft.Container(
                                    content=ft.Icon(ft.Icons.DIRECTIONS_CAR, color=ft.Colors.WHITE, size=20),
                                    bgcolor="#1F2937",
                                    padding=7,
                                    border_radius=10,
                                ),
                                ft.Column(
                                    [
                                        ft.Row(
                                            [
                                                self.header_reg,
                                                ft.Icon(
                                                    ft.Icons.KEYBOARD_ARROW_DOWN,
                                                    color="#94A3B8",
                                                    size=18,
                                                ),
                                            ],
                                            spacing=2,
                                        ),
                                        self.header_sub,
                                    ],
                                    spacing=1,
                                ),
                            ],
                            spacing=8,
                        ),
                    ),
                    self.header_sync_badge,
                ],
                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
            ),
        )

        self.guest_banner = ft.Container(
            visible=False,
            bgcolor="#FFFBEB",
            border=ft.Border.all(1, "#FDE68A"),
            border_radius=12,
            padding=ft.Padding.symmetric(horizontal=12, vertical=8),
            content=ft.Row(
                [
                    ft.Text(
                        "Guest Mode (Local only). Sign in to sync logs to cloud.",
                        size=11,
                        color="#92400E",
                        expand=True,
                    ),
                    ft.TextButton(
                        content="Sign In",
                        on_click=lambda _e: self._open_auth_screen("signin"),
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
                self.guest_banner,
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
                ft.Container(height=64),
            ],
        )

    def _on_header_sync_clicked(self, _e: ft.ControlEvent) -> None:
        if self.store.is_guest:
            self._open_auth_screen("signin")
        else:
            self._sync_cloud_now()

    def _sync_cloud_now(self) -> None:
        if self.store.session is None:
            self._open_auth_screen("signin")
            return
        try:
            up_v, up_l = self.store.sync_after_login(
                self.store.session, client=self._get_supa_client()
            )
            self._refresh_settings_inputs()
            self._refresh_dashboard()
            self._refresh_account_panel()
            self._notify(f"Synced with cloud! (Uploaded {up_l} pending logs, {up_v} cars)")
            self.page.update()
        except SupabaseError as exc:
            self._notify(str(exc), error=True)

    def _open_car_switcher_dialog(self) -> None:
        items: list[ft.Control] = []
        for veh in self.store.vehicles:
            is_active = veh.id == self.store.active_vehicle_id
            fuel_lbl = FUEL_CONFIG_LABELS.get(veh.fuel_config, veh.fuel_config)

            def select_car(_e, vid=veh.id) -> None:
                self.store.switch_vehicle(vid, client=self._get_supa_client() if not self.store.is_guest else None)
                self.page.pop_dialog()
                self._refresh_settings_inputs()
                self._refresh_dashboard()
                self._refresh_account_panel()
                self.page.update()

            items.append(
                ft.Container(
                    padding=10,
                    border_radius=12,
                    bgcolor=CNG_BG if is_active else "#F8FAFC",
                    border=ft.Border.all(1, CNG_COLOR if is_active else BORDER_COLOR),
                    on_click=select_car,
                    content=ft.Row(
                        [
                            ft.Column(
                                [
                                    ft.Text(
                                        f"{veh.vehicle_name} ({veh.vehicle_reg})",
                                        size=13,
                                        weight=ft.FontWeight.BOLD,
                                        color=MIX_COLOR,
                                    ),
                                    ft.Text(fuel_lbl, size=11, color=MUTED_TEXT),
                                ],
                                spacing=2,
                                expand=True,
                            ),
                            ft.Icon(
                                ft.Icons.CHECK_CIRCLE if is_active else ft.Icons.RADIO_BUTTON_UNCHECKED,
                                color=CNG_COLOR if is_active else MUTED_TEXT,
                                size=18,
                            ),
                        ]
                    ),
                )
            )

        def open_add_car(_e: ft.ControlEvent) -> None:
            self.page.pop_dialog()
            self._open_add_car_dialog()

        dialog = ft.AlertDialog(
            title=ft.Text("Select or Add Car", size=16, weight=ft.FontWeight.BOLD),
            content=ft.Column(items, spacing=8, tight=True),
            actions=[
                ft.TextButton(content="Close", on_click=lambda _e: self.page.pop_dialog()),
                ft.FilledButton(content="+ Add Car", bgcolor=DARK_HEADER, on_click=open_add_car),
            ],
        )
        self.page.show_dialog(dialog)

    def _open_add_car_dialog(self, _e: Optional[ft.ControlEvent] = None) -> None:
        car_dd = ft.Dropdown(
            label="Car Model",
            value=CAR_PRESETS[0].name,
            options=_car_dropdown_options(),
            border_radius=12,
            dense=True,
            enable_search=True,
        )
        custom_name = ft.TextField(
            label="Custom Car Name",
            hint_text="Enter your car model",
            border_radius=12,
            dense=True,
            visible=False,
        )
        fuel_dd = ft.Dropdown(
            label="Fuel Type",
            value=CAR_PRESETS[0].default_fuel_config,
            options=_fuel_config_options(),
            border_radius=12,
            dense=True,
        )
        reg_field = ft.TextField(
            label="Registration No. (optional)",
            hint_text="e.g., DL01AB1234",
            border_radius=12,
            dense=True,
        )

        def on_car_pick(_ev: ft.ControlEvent) -> None:
            chosen = car_dd.value or ""
            custom_name.visible = chosen == CUSTOM_CAR_OPTION
            if chosen in CAR_PRESET_MAP:
                fuel_dd.value = CAR_PRESET_MAP[chosen].default_fuel_config
            self.page.update()

        car_dd.on_select = on_car_pick

        def save_new_car(_ev: ft.ControlEvent) -> None:
            chosen = car_dd.value or CAR_PRESETS[0].name
            if chosen == CUSTOM_CAR_OPTION:
                v_name = custom_name.value.strip()
                if not v_name:
                    self._notify("Enter your car name.", error=True)
                    return
                preset = None
            else:
                v_name = chosen
                preset = CAR_PRESET_MAP.get(chosen)

            fuel_cfg: FuelConfig = fuel_dd.value or "cng_petrol"  # type: ignore[assignment]
            new_v = VehicleProfile(
                id=f"veh_{datetime.now().strftime('%H%M%S%f')[:10]}",
                vehicle_name=v_name,
                vehicle_reg=reg_field.value.strip().upper() or "MY CAR",
                fuel_config=fuel_cfg,
                baseline_petrol_mileage=preset.default_liquid_mileage if preset else 18.0,
                cng_tank_capacity_kg=(
                    preset.default_cng_tank_kg if (preset and preset.default_cng_tank_kg > 0) else 9.5
                ),
            )
            self.store.add_vehicle(
                new_v,
                make_active=True,
                client=self._get_supa_client() if not self.store.is_guest else None,
            )
            self.page.pop_dialog()
            self._refresh_settings_inputs()
            self._refresh_dashboard()
            self._refresh_account_panel()
            self._notify(f"Switched to {new_v.vehicle_name}!")
            self.page.update()

        dialog = ft.AlertDialog(
            title=ft.Text("Add Another Car", size=16, weight=ft.FontWeight.BOLD),
            content=ft.Column(
                tight=True,
                spacing=10,
                controls=[car_dd, custom_name, fuel_dd, reg_field],
            ),
            actions=[
                ft.TextButton(content="Cancel", on_click=lambda _ev: self.page.pop_dialog()),
                ft.FilledButton(content="Add Car", bgcolor=DARK_HEADER, on_click=save_new_car),
            ],
        )
        self.page.show_dialog(dialog)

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
        liq_label = "Diesel" if self.store.active_vehicle.liquid_fuel_type == "diesel" else "Petrol"
        liq_color = DIESEL_COLOR if liq_label == "Diesel" else PETROL_COLOR

        if self.stats_scope == "monthly":
            if self.chart_metric == "spent":
                year_s, mon_s = self.selected_month.split("-")
                days_in_month = monthrange(int(year_s), int(mon_s))[1]
                daily_spend = [0.0] * days_in_month
                for t in visible_trips:
                    daily_spend[t.day_num - 1] += t.total_cost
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
                        name=f"{liq_label} (km/L)",
                        color=liq_color,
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
                        name=f"{liq_label} (km/L)",
                        color=liq_color,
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
                    name=f"Avg {liq_label} (km/L)",
                    color=liq_color,
                    values=[ms.avg_petrol_mileage_km_per_litre for ms in month_stats],
                    fill_area=False,
                ),
            ],
            empty_text="Tap + Log Fuel to start tracking mileage.",
        )

    def _refresh_dashboard(self) -> None:
        veh = self.store.active_vehicle
        fuel_lbl = FUEL_CONFIG_LABELS.get(veh.fuel_config, veh.fuel_config)
        self.header_reg.value = veh.vehicle_reg
        self.header_sub.value = f"{veh.vehicle_name} • {fuel_lbl}"

        if self.store.is_guest:
            self.header_sync_badge.bgcolor = "#334155"
            self.header_sync_badge.content = ft.Text(
                "Guest • Sign In", size=11, color=ft.Colors.WHITE, weight=ft.FontWeight.W_600
            )
            self.guest_banner.visible = not self.auth_screen_active
        else:
            self.header_sync_badge.bgcolor = CNG_COLOR
            name = (self.store.session.full_name or self.store.session.email).split()[0]
            self.header_sync_badge.content = ft.Text(
                f"Synced • {name}", size=11, color=ft.Colors.WHITE, weight=ft.FontWeight.W_600
            )
            self.guest_banner.visible = False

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
            visible_trips = self.store.trips_for_active_vehicle()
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

        liq_name = "Diesel" if veh.liquid_fuel_type == "diesel" else "Petrol"
        sub_parts: list[str] = []
        if odo_stats.current_odometer_km is not None:
            sub_parts.append(f"Odo: {odo_stats.current_odometer_km:,.0f} km")
        if stats.total_km > 0:
            sub_parts.append(f"Driven: {stats.total_km:,.0f} km")
        if stats.avg_petrol_mileage_km_per_litre is not None and stats.avg_cng_mileage_km_per_kg is not None:
            sub_parts.append(f"{liq_name}: {stats.avg_petrol_mileage_km_per_litre:.1f} km/L")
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
                        "No fuel logs in this view yet. Tap '+ Log Fuel' below to add a CNG, Petrol, Diesel, or Mix fill.",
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
            "diesel": ("DIESEL", DIESEL_COLOR, DIESEL_BG),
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
        is_liquid = trip.mode in ("petrol", "diesel")
        qty_display = f"{trip.petrol_litres:.2f} L" if is_liquid else f"{trip.cng_kg:.2f} KG"
        unit = "L" if is_liquid else "KG"
        rate_val = (
            (trip.petrol_cost / trip.petrol_litres)
            if (is_liquid and trip.petrol_litres > 0)
            else ((trip.cng_cost / trip.cng_kg) if trip.cng_kg > 0 else 0.0)
        )
        liq_label = "Diesel" if trip.liquid_fuel_type == "diesel" else "Petrol"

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
                                f"CNG: {trip.cng_km:g} km ({trip.cng_mileage_km_per_kg or 0:.2f} km/kg) • {liq_label}: {trip.petrol_km:g} km",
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
                    color=DIESEL_COLOR if trip.mode == "diesel" else PETROL_COLOR,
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
                f"{self.store.active_vehicle.vehicle_reg} • {self.store.active_vehicle.vehicle_name}",
                size=12,
                color=MUTED_TEXT,
            )
        )

        def on_delete(_e: ft.ControlEvent) -> None:
            self.page.pop_dialog()
            self.store.delete_trip(
                trip.id,
                client=self._get_supa_client() if not self.store.is_guest else None,
            )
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
                ft.OutlinedButton(content="Delete Log", icon=ft.Icons.DELETE_OUTLINE, on_click=on_delete),
                ft.FilledButton(content="Edit Log", icon=ft.Icons.EDIT, bgcolor=DARK_HEADER, on_click=on_edit),
            ],
        )
        self.page.show_dialog(dialog)

    def _confirm_clear_history(self, _e: ft.ControlEvent) -> None:
        if not self.store.trips_for_active_vehicle():
            return

        def close_and_clear(_ev: ft.ControlEvent) -> None:
            self.store.clear_trips(
                client=self._get_supa_client() if not self.store.is_guest else None
            )
            self.wiz_prev_odo_input.value = ""
            self.wiz_odo_input.value = ""
            self.wiz_price_or_qty_input.value = ""
            self.page.pop_dialog()
            self._refresh_settings_inputs()
            self._refresh_account_panel()
            self._refresh_dashboard()
            self._notify("Cleared fuel logs and reset odometer for this car.")
            self.page.update()

        dialog = ft.AlertDialog(
            modal=True,
            title=ft.Text("Clear logs for this car?"),
            content=ft.Text("This removes all saved fuel logs for the currently selected vehicle."),
            actions=[
                ft.TextButton(content="Cancel", on_click=lambda _ev: self.page.pop_dialog()),
                ft.FilledButton(content="Clear", bgcolor="#B91C1C", on_click=close_and_clear),
            ],
        )
        self.page.show_dialog(dialog)

    # ==================================================================
    # 2. STEP-BY-STEP LOG FUEL WIZARD (CNG | PETROL | DIESEL | MIX)
    # ==================================================================
    def _build_wizard_controls(self) -> None:
        self.wiz_title = ft.Text("Log Fuel", size=16, weight=ft.FontWeight.BOLD, color=MIX_COLOR)
        self.wiz_reg_pill = ft.Text(
            self.store.active_vehicle.vehicle_reg, size=11, weight=ft.FontWeight.BOLD, color=MIX_COLOR
        )
        self.wiz_fuel_toggle = ft.SegmentedButton(
            selected=["cng"],
            segments=[
                ft.Segment(value="cng", label=ft.Text("CNG")),
                ft.Segment(value="petrol", label=ft.Text("PETROL")),
                ft.Segment(value="diesel", label=ft.Text("DIESEL")),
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
            input_filter=FLOAT_INPUT_FILTER,
            autocorrect=False,
            enable_suggestions=False,
            smart_dashes_type=False,
            smart_quotes_type=False,
            capitalization=ft.TextCapitalization.NONE,
            border_radius=14,
            bgcolor=CARD_BG,
            on_change=_make_float_on_change(),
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
            value="",
            hint_text="0.00",
            text_align=ft.TextAlign.CENTER,
            text_style=ft.TextStyle(size=30, weight=ft.FontWeight.BOLD, color=MIX_COLOR),
            keyboard_type=ft.KeyboardType.NUMBER,
            input_filter=FLOAT_INPUT_FILTER,
            autocorrect=False,
            enable_suggestions=False,
            smart_dashes_type=False,
            smart_quotes_type=False,
            capitalization=ft.TextCapitalization.NONE,
            border_radius=14,
            bgcolor=CARD_BG,
            on_change=_make_float_on_change(lambda _e: self._update_wiz_step2_preview()),
        )
        self.wiz_step2_caption = ft.Text(
            "ENTER FUEL PRICE (₹/KG)", size=11, color=MUTED_TEXT, weight=ft.FontWeight.W_600
        )
        self.wiz_default_rate_btn = ft.OutlinedButton(
            content="",
            visible=False,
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

        # Step 3: Odometer Reading + Optional Liquid Split (Mix Petrol or Diesel)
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
            input_filter=FLOAT_INPUT_FILTER,
            autocorrect=False,
            enable_suggestions=False,
            smart_dashes_type=False,
            smart_quotes_type=False,
            capitalization=ft.TextCapitalization.NONE,
            border_radius=14,
            bgcolor=CARD_BG,
            on_change=_make_float_on_change(lambda _e: self._update_wiz_odo_delta()),
        )
        self.wiz_odo_delta_text = ft.Text(
            "ADD ODOMETER READING", size=11, color=MUTED_TEXT, weight=ft.FontWeight.W_600
        )
        self.wiz_mix_liquid_toggle = ft.SegmentedButton(
            selected=["petrol"],
            segments=[
                ft.Segment(value="petrol", label=ft.Text("Petrol")),
                ft.Segment(value="diesel", label=ft.Text("Diesel")),
            ],
            on_change=self._on_wiz_mix_liquid_change,
        )
        self.wiz_petrol_km_input = _num_field(
            "Liquid Fuel Distance in this run (Mix)",
            "0",
            suffix="km",
            hint="e.g., 100 km driven on Petrol/Diesel",
        )
        self.wiz_petrol_rate_input = _num_field("Petrol Rate", "105", suffix="₹/L", expand=True)
        self.wiz_petrol_est_input = _num_field("Est. Avg", "18", suffix="km/L", expand=True)
        self.wiz_mix_box = _card(
            ft.Column(
                spacing=8,
                controls=[
                    _section_header(
                        "Mix Split (Exclude Liquid km from CNG)",
                        ft.Icons.COMPARE_ARROWS,
                        PETROL_COLOR,
                    ),
                    self.wiz_mix_liquid_toggle,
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
                        ft.OutlinedButton(content="Skip Odo →", on_click=self._wiz_skip_odo, expand=True),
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

        # Step 4: Review & Save Fuel Log
        self.rev_amount_val = ft.Text("₹0", size=15, weight=ft.FontWeight.BOLD, color=MIX_COLOR)
        self.rev_price_val = ft.Text("₹0/KG", size=15, weight=ft.FontWeight.BOLD, color=MIX_COLOR)
        self.rev_qty_val = ft.Text("Quantity: 0.00 kgs", size=13, weight=ft.FontWeight.W_600, color=MIX_COLOR)
        self.rev_odo_val = ft.Text("Skipped", size=15, weight=ft.FontWeight.BOLD, color=MIX_COLOR)
        self.rev_full_tank_switch = ft.Switch(value=True, on_change=self._on_rev_full_tank_change)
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
                                            ft.Text("This helps us calculate mileage.", size=11, color=MUTED_TEXT),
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
                        ft.IconButton(icon=ft.Icons.ARROW_BACK, on_click=lambda _e: self._close_log_wizard()),
                        self.wiz_title,
                        ft.Container(
                            content=self.wiz_reg_pill,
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
        self.auth_screen_active = False
        self.editing_trip_id = edit_trip.id if edit_trip else None
        self.wiz_title.value = "Edit Fuel Log" if edit_trip else "Log Fuel"
        self.rev_save_btn.content = "Update Fuel Log" if edit_trip else "Save Fuel Log"

        veh = self.store.active_vehicle
        self.wiz_reg_pill.value = veh.vehicle_reg
        self.log_enter_qty_mode = False
        self.wiz_toggle_qty_btn.content = "Enter quantity instead"

        if edit_trip is not None:
            self.log_fuel_mode = edit_trip.mode
            self.log_mix_liquid = edit_trip.liquid_fuel_type
            self.wiz_fuel_toggle.selected = [edit_trip.mode]
            self.wiz_mix_liquid_toggle.selected = [self.log_mix_liquid]
            is_liq = edit_trip.mode in ("petrol", "diesel")
            amount = edit_trip.petrol_cost if is_liq else edit_trip.cng_cost
            qty = edit_trip.petrol_litres if is_liq else edit_trip.cng_kg
            default_r = veh.diesel_rate_per_litre if edit_trip.mode == "diesel" else (
                veh.petrol_rate_per_litre if edit_trip.mode == "petrol" else veh.cng_rate_per_kg
            )
            rate = (amount / qty) if qty > 0 else default_r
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
            default_mode = preset_mode or (
                "petrol"
                if veh.fuel_config == "petrol"
                else ("diesel" if veh.fuel_config == "diesel" else "cng")
            )
            self.log_fuel_mode = default_mode
            self.log_mix_liquid = veh.liquid_fuel_type
            self.wiz_fuel_toggle.selected = [default_mode]
            self.wiz_mix_liquid_toggle.selected = [self.log_mix_liquid]

            self.wiz_amount.value = ""
            self.wiz_price_or_qty_input.value = ""
            self.wiz_station.value = preset_station
            self.log_payment = "UPI"
            self.wiz_pay_toggle.selected = ["UPI"]
            self.wiz_odo_input.value = ""
            self.wiz_prev_odo_input.value = ""
            self.wiz_petrol_km_input.value = "0"
            self.wiz_petrol_rate_input.value = (
                f"{veh.default_liquid_rate:g}" if veh.default_liquid_rate > 0 else ""
            )
            self.wiz_petrol_est_input.value = f"{veh.baseline_petrol_mileage:g}"
            self.rev_full_tank_switch.value = True
            self.log_full_tank = True
            self.rev_note.value = ""
            self._wiz_go_step(1, skip_validation=True)

        self._refresh_view_visibility()
        self.page.update()

    def _close_log_wizard(self) -> None:
        self.wizard_active = False
        self.editing_trip_id = None
        self._refresh_view_visibility()
        self._refresh_dashboard()
        self.page.update()

    def _on_wiz_fuel_change(self, e: ft.ControlEvent) -> None:
        self.log_fuel_mode = next(iter(e.control.selected), "cng")
        if not self.log_enter_qty_mode and self.editing_trip_id is None:
            self.wiz_price_or_qty_input.value = ""
        self._sync_wiz_step2_labels()
        self._sync_wiz_step3_labels()
        if self.wizard_step == 4:
            self._sync_wiz_review()
        self.page.update()

    def _on_wiz_mix_liquid_change(self, e: ft.ControlEvent) -> None:
        self.log_mix_liquid = next(iter(e.control.selected), "petrol")
        veh = self.store.active_vehicle
        rate_val = (
            veh.diesel_rate_per_litre
            if self.log_mix_liquid == "diesel"
            else veh.petrol_rate_per_litre
        )
        self.wiz_petrol_rate_input.value = f"{rate_val:g}" if rate_val > 0 else ""
        self._sync_wiz_step3_labels()
        self.page.update()

    def _on_wiz_pay_change(self, e: ft.ControlEvent) -> None:
        self.log_payment = next(iter(e.control.selected), "UPI")

    def _apply_default_rate_chip(self, _e: ft.ControlEvent) -> None:
        veh = self.store.active_vehicle
        rate = (
            veh.diesel_rate_per_litre
            if self.log_fuel_mode == "diesel"
            else (veh.petrol_rate_per_litre if self.log_fuel_mode == "petrol" else veh.cng_rate_per_kg)
        )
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
        amt = _parse_optional_float(self.wiz_amount.value) if self.wiz_amount.value.strip() else None
        cur = (
            _parse_optional_float(self.wiz_price_or_qty_input.value)
            if self.wiz_price_or_qty_input.value.strip()
            else None
        )
        if amt and cur and cur > 0:
            self.wiz_price_or_qty_input.value = f"{amt / cur:.2f}"
        self._sync_wiz_step2_labels()
        self._update_wiz_step2_preview()
        self.page.update()

    def _sync_wiz_step2_labels(self) -> None:
        veh = self.store.active_vehicle
        is_liq = self.log_fuel_mode in ("petrol", "diesel")
        unit = "L" if is_liq else "kg"
        rate_default = (
            veh.diesel_rate_per_litre
            if self.log_fuel_mode == "diesel"
            else (veh.petrol_rate_per_litre if self.log_fuel_mode == "petrol" else veh.cng_rate_per_kg)
        )
        if rate_default > 0:
            self.wiz_default_rate_btn.content = f"Use last: ₹{rate_default:g}/{unit}"
            self.wiz_default_rate_btn.visible = True
        else:
            self.wiz_default_rate_btn.visible = False
        if self.log_enter_qty_mode:
            self.wiz_step2_caption.value = f"ENTER QUANTITY ({unit.upper()})"
        else:
            self.wiz_step2_caption.value = f"ENTER FUEL PRICE (₹/{unit.upper()})"

    def _update_wiz_step2_preview(self) -> None:
        unit = "L" if self.log_fuel_mode in ("petrol", "diesel") else "kg"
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

        self.wiz_mix_box.visible = self.log_fuel_mode in ("mix", "cng")
        liq_label = "Diesel" if self.log_mix_liquid == "diesel" else "Petrol"
        self.wiz_petrol_km_input.label = f"{liq_label} Distance in this run (Mix)"
        self.wiz_petrol_rate_input.label = f"{liq_label} Rate"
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
            or self.store.active_vehicle.baseline_petrol_mileage
        )

        liq_type = (
            "diesel"
            if self.log_fuel_mode == "diesel"
            else ("petrol" if self.log_fuel_mode == "petrol" else self.log_mix_liquid)
        )

        payload = build_fuel_log_payload(
            mode=self.log_fuel_mode,  # type: ignore[arg-type]
            amount_paid=amt,
            unit_price=unit_price,
            quantity=quantity,
            odometer_km=curr_odo,
            previous_odometer_km=prev_odo,
            full_tank=bool(self.rev_full_tank_switch.value),
            petrol_km=petrol_km,
            petrol_rate=petrol_rate,
            assumed_petrol_mileage=est_petrol_avg,
            liquid_fuel_type=liq_type,  # type: ignore[arg-type]
        )
        return payload, curr_odo, prev_odo

    def _sync_wiz_review(self) -> None:
        is_liq = self.log_fuel_mode in ("petrol", "diesel")
        unit = "L" if is_liq else "kg"
        try:
            payload, curr_odo, _ = self._extract_wizard_payload()
        except ValidationError:
            return

        paid_amt = payload["petrol_cost"] if payload["mode"] in ("petrol", "diesel") else payload["cng_cost"]
        qty = payload["petrol_litres"] if payload["mode"] in ("petrol", "diesel") else payload["cng_kg"]
        rate = (paid_amt / qty) if qty > 0 else 0.0

        self.rev_amount_val.value = f"₹{paid_amt:,.2f}"
        self.rev_price_val.value = f"₹/{unit.upper()} {rate:.2f}"
        self.rev_qty_val.value = f"Quantity: {qty:.2f} {unit}s"
        self.rev_odo_val.value = f"{curr_odo:,.0f} Km" if curr_odo is not None else "Skipped"
        self.rev_station_label.value = self.wiz_station.value.strip() or "Not set"
        self.rev_payment_label.value = self.log_payment

        liq_label = "Diesel" if payload.get("liquid_fuel_type") == "diesel" else "Petrol"
        if payload["cng_mileage_km_per_kg"] is not None:
            msg = f"Pure CNG Mileage: {payload['cng_mileage_km_per_kg']:.2f} km/kg"
            if payload["mode"] == "mix":
                msg += f" ({payload['cng_km']:g} km CNG, {payload['petrol_km']:g} km {liq_label} excluded)"
            self.rev_preview_banner.content = _card(
                ft.Text(msg, size=13, weight=ft.FontWeight.W_700, color=CNG_COLOR),
                border_color="#99F6E4",
                bgcolor="#F0FDFA",
            )
            self.rev_preview_banner.visible = True
        elif payload["petrol_mileage_km_per_litre"] is not None:
            color = DIESEL_COLOR if payload["mode"] == "diesel" else PETROL_COLOR
            self.rev_preview_banner.content = _card(
                ft.Text(
                    f"{liq_label} Mileage: {payload['petrol_mileage_km_per_litre']:.2f} km/L ({payload['petrol_km']:g} km)",
                    size=13,
                    weight=ft.FontWeight.W_700,
                    color=color,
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
        client = self._get_supa_client() if not self.store.is_guest else None

        if self.editing_trip_id is not None:
            self.store.update_trip(
                self.editing_trip_id,
                note=note,
                odometer_km=curr_odo,
                full_tank=bool(self.rev_full_tank_switch.value),
                fuel_station=station,
                payment_method=self.log_payment,
                client=client,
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
                client=client,
                **payload,
            )
            self.selected_month = saved.month_key
            self._notify(
                "Fuel log saved locally (Guest)!"
                if self.store.is_guest
                else "Fuel log saved & synced!"
            )

        self._refresh_settings_inputs()
        self._close_log_wizard()

    # ==================================================================
    # 3. QUICK MIX CALCULATOR TAB (CNG + PETROL OR DIESEL)
    # ==================================================================
    def _build_mix_calc_controls(self) -> None:
        veh = self.store.active_vehicle
        self.mix_calc_liquid = veh.liquid_fuel_type
        self.mix_calc_liquid_toggle = ft.SegmentedButton(
            selected=[self.mix_calc_liquid],
            segments=[
                ft.Segment(value="petrol", label=ft.Text("CNG + Petrol")),
                ft.Segment(value="diesel", label=ft.Text("CNG + Diesel")),
            ],
            on_change=self._on_mix_calc_liquid_change,
        )
        self.mix_cng_km = _num_field("CNG Distance", "300", suffix="km", expand=True)
        self.mix_petrol_km = _num_field("Petrol Distance", "100", suffix="km", expand=True)
        self.mix_cng_kg = _num_field("CNG Filled", "9", suffix="kg", expand=True)
        self.mix_cng_rate = _num_field(
            "CNG Rate",
            f"{veh.cng_rate_per_kg:g}" if veh.cng_rate_per_kg > 0 else "",
            suffix="₹/kg",
            hint="Enter ₹/kg",
            expand=True,
        )
        self.mix_petrol_rate = _num_field(
            "Petrol Rate",
            f"{veh.default_liquid_rate:g}" if veh.default_liquid_rate > 0 else "",
            suffix="₹/L",
            hint="Optional ₹/L",
            expand=True,
        )
        self.mix_petrol_avg = _num_field(
            "Petrol Avg", f"{veh.baseline_petrol_mileage:g}", suffix="km/L", expand=True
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
                            _section_header("Quick Mix Calculator", ft.Icons.COMPARE_ARROWS, MIX_COLOR),
                            ft.Text(
                                "Calculates pure CNG mileage separately from Petrol/Diesel km and saves to your active car's logs.",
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
                            self.mix_calc_liquid_toggle,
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

    def _on_mix_calc_liquid_change(self, e: ft.ControlEvent) -> None:
        self.mix_calc_liquid = next(iter(e.control.selected), "petrol")  # type: ignore[assignment]
        veh = self.store.active_vehicle
        label = "Diesel" if self.mix_calc_liquid == "diesel" else "Petrol"
        self.mix_petrol_km.label = f"{label} Distance"
        self.mix_petrol_rate.label = f"{label} Rate"
        self.mix_petrol_avg.label = f"{label} Avg"
        rate_val = (
            veh.diesel_rate_per_litre
            if self.mix_calc_liquid == "diesel"
            else veh.petrol_rate_per_litre
        )
        self.mix_petrol_rate.value = f"{rate_val:g}" if rate_val > 0 else ""
        self.page.update()

    def _calculate_quick_mix(self, _e: ft.ControlEvent) -> None:
        try:
            cng_km = _parse_required_float(self.mix_cng_km.value, "CNG distance (km)")
            petrol_km = _parse_required_float(self.mix_petrol_km.value, "Liquid fuel distance (km)")
            cng_kg = _parse_required_float(self.mix_cng_kg.value, "CNG filled (kg)")
            cng_rate = _parse_required_float(self.mix_cng_rate.value, "CNG rate (₹/kg)")
            petrol_rate = _parse_optional_float(self.mix_petrol_rate.value)
            petrol_avg = _parse_required_float(self.mix_petrol_avg.value, "Liquid avg (km/L)")

            res = calculate_mix(
                cng_kg=cng_kg,
                cng_km=cng_km,
                petrol_km=petrol_km,
                cng_rate_per_kg=cng_rate,
                petrol_rate_per_litre=petrol_rate,
                assumed_petrol_mileage=petrol_avg,
                liquid_fuel_type=self.mix_calc_liquid,
            )
        except ValidationError as exc:
            self._notify(str(exc), error=True)
            return

        liq_label = "Diesel" if self.mix_calc_liquid == "diesel" else "Petrol"
        saved = self.store.add_trip(
            mode="mix",
            note=f"{res.cng_km:g} km CNG + {res.petrol_km:g} km {liq_label}",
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
            liquid_fuel_type=self.mix_calc_liquid,
            client=self._get_supa_client() if not self.store.is_guest else None,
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
                                _metric_tile(f"Saved vs {liq_label}", savings_str, f"{res.savings_pct or 0:.1f}% saved", "#15803D"),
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
        self._notify("Mix mileage calculated & saved!")
        self.page.update()

    # ==================================================================
    # 4. VEHICLE, MULTI-CAR & CLOUD ACCOUNT TAB
    # ==================================================================
    def _build_settings_controls(self) -> None:
        veh = self.store.active_vehicle
        self.account_card_holder = ft.Column(spacing=8)
        self.cars_list_holder = ft.Column(spacing=8)

        self.set_vehicle = ft.TextField(
            label="Car Model", value=veh.vehicle_name, border_radius=12, dense=True, bgcolor=CARD_BG
        )
        self.set_reg = ft.TextField(
            label="Registration No.", value=veh.vehicle_reg, border_radius=12, dense=True, bgcolor=CARD_BG
        )
        self.set_fuel_cfg = ft.Dropdown(
            label="Fuel Configuration",
            value=veh.fuel_config,
            options=_fuel_config_options(),
            border_radius=12,
            dense=True,
        )
        self.set_cng_rate = _num_field(
            "Last/Default CNG Price (optional)",
            f"{veh.cng_rate_per_kg:g}" if veh.cng_rate_per_kg > 0 else "",
            suffix="₹/kg",
            hint="Enter at pump or set here",
        )
        self.set_petrol_rate = _num_field(
            "Last/Default Petrol Price (optional)",
            f"{veh.petrol_rate_per_litre:g}" if veh.petrol_rate_per_litre > 0 else "",
            suffix="₹/L",
            hint="Optional",
        )
        self.set_diesel_rate = _num_field(
            "Last/Default Diesel Price (optional)",
            f"{veh.diesel_rate_per_litre:g}" if veh.diesel_rate_per_litre > 0 else "",
            suffix="₹/L",
            hint="Optional",
        )
        self.set_petrol_avg = _num_field(
            "Baseline Petrol/Diesel Mileage", f"{veh.baseline_petrol_mileage:g}", suffix="km/L"
        )
        self.set_cng_tank = _num_field(
            "CNG Cylinder Reference", f"{veh.cng_tank_capacity_kg:g}", suffix="kg"
        )
        self.set_init_odo = _num_field(
            "Starting Odometer (optional)",
            f"{veh.initial_odometer_km:g}" if veh.initial_odometer_km is not None else "",
            suffix="km",
        )
        self.set_curr_odo = _num_field(
            "Current Odometer (optional)",
            f"{veh.current_odometer_km:g}" if veh.current_odometer_km is not None else "",
            suffix="km",
        )

        self.settings_view = ft.Column(
            spacing=12,
            visible=False,
            controls=[
                self.account_card_holder,
                _card(
                    ft.Column(
                        spacing=8,
                        controls=[
                            ft.Row(
                                [
                                    _section_header("My Cars", ft.Icons.DIRECTIONS_CAR, MIX_COLOR),
                                    ft.TextButton(
                                        content="+ Add Car",
                                        on_click=self._open_add_car_dialog,
                                    ),
                                ],
                                alignment=ft.MainAxisAlignment.SPACE_BETWEEN,
                            ),
                            self.cars_list_holder,
                        ],
                    )
                ),
                _card(
                    ft.Column(
                        spacing=10,
                        controls=[
                            _section_header("Active Car Settings", ft.Icons.TUNE, MIX_COLOR),
                            self.set_vehicle,
                            self.set_reg,
                            self.set_fuel_cfg,
                            self.set_cng_rate,
                            self.set_petrol_rate,
                            self.set_diesel_rate,
                            self.set_petrol_avg,
                            self.set_cng_tank,
                            self.set_init_odo,
                            self.set_curr_odo,
                            ft.FilledButton(
                                content="Save Car Settings",
                                icon=ft.Icons.SAVE,
                                bgcolor=DARK_HEADER,
                                on_click=self._save_settings,
                            ),
                        ],
                    )
                ),
            ],
        )

    def _refresh_settings_inputs(self) -> None:
        veh = self.store.active_vehicle
        self.set_vehicle.value = veh.vehicle_name
        self.set_reg.value = veh.vehicle_reg
        self.set_fuel_cfg.value = veh.fuel_config
        self.set_cng_rate.value = f"{veh.cng_rate_per_kg:g}" if veh.cng_rate_per_kg > 0 else ""
        self.set_petrol_rate.value = (
            f"{veh.petrol_rate_per_litre:g}" if veh.petrol_rate_per_litre > 0 else ""
        )
        self.set_diesel_rate.value = (
            f"{veh.diesel_rate_per_litre:g}" if veh.diesel_rate_per_litre > 0 else ""
        )
        self.set_petrol_avg.value = f"{veh.baseline_petrol_mileage:g}"
        self.set_cng_tank.value = f"{veh.cng_tank_capacity_kg:g}"
        self.set_init_odo.value = f"{veh.initial_odometer_km:g}" if veh.initial_odometer_km is not None else ""
        self.set_curr_odo.value = f"{veh.current_odometer_km:g}" if veh.current_odometer_km is not None else ""

        self.mix_calc_liquid = veh.liquid_fuel_type
        self.mix_calc_liquid_toggle.selected = [self.mix_calc_liquid]
        self.mix_cng_rate.value = f"{veh.cng_rate_per_kg:g}" if veh.cng_rate_per_kg > 0 else ""
        self.mix_petrol_rate.value = (
            f"{veh.default_liquid_rate:g}" if veh.default_liquid_rate > 0 else ""
        )
        self.mix_petrol_avg.value = f"{veh.baseline_petrol_mileage:g}"

    def _refresh_account_panel(self) -> None:
        if self.store.is_guest:
            pending_count = len([t for t in self.store.trips if not t.synced_to_cloud])
            self.account_card_holder.controls = [
                _card(
                    ft.Column(
                        spacing=8,
                        controls=[
                            _section_header("Account • Guest Mode", ft.Icons.PERSON_OUTLINE, PETROL_COLOR),
                            ft.Text(
                                f"Cloud sync is disabled in Guest Mode. {pending_count} local log(s) will auto-upload when you sign in.",
                                size=12,
                                color=MUTED_TEXT,
                            ),
                            ft.Row(
                                [
                                    ft.FilledButton(
                                        content="Sign In / Sync",
                                        icon=ft.Icons.CLOUD_UPLOAD,
                                        bgcolor=DARK_HEADER,
                                        on_click=lambda _e: self._open_auth_screen("signin"),
                                        expand=True,
                                    ),
                                    ft.OutlinedButton(
                                        content="Create Account",
                                        on_click=lambda _e: self._open_auth_screen("signup"),
                                        expand=True,
                                    ),
                                ],
                                spacing=8,
                            ),
                        ],
                    ),
                    border_color="#FDE68A",
                    bgcolor="#FFFBEB",
                )
            ]
        else:
            sess = self.store.session
            self.account_card_holder.controls = [
                _card(
                    ft.Column(
                        spacing=8,
                        controls=[
                            _section_header("Cloud Account (Supabase)", ft.Icons.CLOUD_DONE, CNG_COLOR),
                            ft.Text(
                                f"{sess.full_name or 'Driver'} • {sess.email} ({sess.provider.title()})",
                                size=13,
                                weight=ft.FontWeight.W_600,
                                color=MIX_COLOR,
                            ),
                            ft.Row(
                                [
                                    ft.OutlinedButton(
                                        content="Sync Now",
                                        icon=ft.Icons.SYNC,
                                        on_click=lambda _e: self._sync_cloud_now(),
                                        expand=True,
                                    ),
                                    ft.OutlinedButton(
                                        content="Sign Out",
                                        icon=ft.Icons.LOGOUT,
                                        on_click=self._on_sign_out_clicked,
                                        expand=True,
                                    ),
                                ],
                                spacing=8,
                            ),
                        ],
                    ),
                    border_color="#99F6E4",
                    bgcolor="#F0FDFA",
                )
            ]

        car_rows: list[ft.Control] = []
        for veh in self.store.vehicles:
            is_active = veh.id == self.store.active_vehicle_id
            fuel_lbl = FUEL_CONFIG_LABELS.get(veh.fuel_config, veh.fuel_config)

            def on_pick(_e, vid=veh.id) -> None:
                self.store.switch_vehicle(
                    vid, client=self._get_supa_client() if not self.store.is_guest else None
                )
                self._refresh_settings_inputs()
                self._refresh_dashboard()
                self._refresh_account_panel()
                self.page.update()

            def on_del(_e, vid=veh.id) -> None:
                if self.store.delete_vehicle(
                    vid, client=self._get_supa_client() if not self.store.is_guest else None
                ):
                    self._refresh_settings_inputs()
                    self._refresh_dashboard()
                    self._refresh_account_panel()
                    self._notify("Vehicle removed.")
                    self.page.update()

            row_actions: list[ft.Control] = [
                ft.TextButton(
                    content="Active" if is_active else "Use",
                    disabled=is_active,
                    on_click=on_pick,
                )
            ]
            if len(self.store.vehicles) > 1:
                row_actions.append(
                    ft.IconButton(
                        icon=ft.Icons.DELETE_OUTLINE,
                        icon_size=18,
                        icon_color=MUTED_TEXT,
                        on_click=on_del,
                    )
                )

            car_rows.append(
                ft.Container(
                    padding=10,
                    border_radius=12,
                    bgcolor=CNG_BG if is_active else "#F8FAFC",
                    border=ft.Border.all(1, CNG_COLOR if is_active else BORDER_COLOR),
                    content=ft.Row(
                        [
                            ft.Column(
                                [
                                    ft.Text(
                                        f"{veh.vehicle_name} ({veh.vehicle_reg})",
                                        size=13,
                                        weight=ft.FontWeight.BOLD,
                                        color=MIX_COLOR,
                                    ),
                                    ft.Text(fuel_lbl, size=11, color=MUTED_TEXT),
                                ],
                                spacing=1,
                                expand=True,
                            ),
                            ft.Row(row_actions, spacing=2),
                        ]
                    ),
                )
            )
        self.cars_list_holder.controls = car_rows

    def _on_sign_out_clicked(self, _e: ft.ControlEvent) -> None:
        self.store.sign_out(client=self._get_supa_client())
        self.auth_screen_active = True
        self._refresh_auth_hint()
        self._refresh_dashboard()
        self._refresh_account_panel()
        self._refresh_view_visibility()
        self._notify("Signed out.")
        self.page.update()

    def _save_settings(self, _e: ft.ControlEvent) -> None:
        try:
            cng_rate = _parse_optional_float(self.set_cng_rate.value) or 0.0
            petrol_rate = _parse_optional_float(self.set_petrol_rate.value) or 0.0
            diesel_rate = _parse_optional_float(self.set_diesel_rate.value) or 0.0
            petrol_avg = _parse_required_float(self.set_petrol_avg.value, "Baseline mileage")
            cng_tank = _parse_required_float(self.set_cng_tank.value, "CNG tank capacity")
            init_odo = _parse_optional_float(self.set_init_odo.value)
            curr_odo = _parse_optional_float(self.set_curr_odo.value)
            if cng_rate < 0 or petrol_rate < 0 or diesel_rate < 0:
                raise ValidationError("Fuel prices cannot be negative.")
            if petrol_avg <= 0 or cng_tank <= 0:
                raise ValidationError("Baseline mileage and tank capacity must be > 0.")
            if (init_odo is not None and init_odo < 0) or (curr_odo is not None and curr_odo < 0):
                raise ValidationError("Odometer cannot be negative.")
            if init_odo is not None and curr_odo is not None and curr_odo < init_odo:
                raise ValidationError("Current odometer cannot be less than starting odometer.")
        except ValidationError as exc:
            self._notify(str(exc), error=True)
            return

        fuel_cfg: FuelConfig = self.set_fuel_cfg.value or "cng_petrol"  # type: ignore[assignment]
        updated_veh = VehicleProfile(
            id=self.store.active_vehicle.id,
            vehicle_name=self.set_vehicle.value.strip() or "My CNG Car",
            vehicle_reg=self.set_reg.value.strip().upper() or "MY CAR",
            fuel_config=fuel_cfg,
            cng_rate_per_kg=cng_rate,
            petrol_rate_per_litre=petrol_rate,
            diesel_rate_per_litre=diesel_rate,
            baseline_petrol_mileage=petrol_avg,
            cng_tank_capacity_kg=cng_tank,
            initial_odometer_km=init_odo,
            current_odometer_km=curr_odo,
        )
        self.store.update_settings(
            updated_veh,
            client=self._get_supa_client() if not self.store.is_guest else None,
        )
        self._refresh_settings_inputs()
        self._refresh_dashboard()
        self._refresh_account_panel()
        self._notify("Vehicle settings saved!")
        self.page.update()

    # ==================================================================
    # SHELL & NAVIGATION
    # ==================================================================
    def _refresh_view_visibility(self) -> None:
        self.auth_view.visible = self.auth_screen_active
        self.wizard_view.visible = (not self.auth_screen_active) and self.wizard_active
        show_tabs = (not self.auth_screen_active) and (not self.wizard_active)
        self.dashboard_view.visible = show_tabs and (self.current_tab == 0)
        self.mix_calc_view.visible = show_tabs and (self.current_tab == 1)
        self.settings_view.visible = show_tabs and (self.current_tab == 2)
        if self.fab is not None:
            self.fab.visible = show_tabs and (self.current_tab == 0)
        if self.nav_bar is not None:
            self.nav_bar.visible = not self.auth_screen_active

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
                    self.auth_view,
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
        self._refresh_auth_hint()
        self._refresh_view_visibility()

    def _switch_tab(self, idx: int) -> None:
        self.auth_screen_active = False
        self.wizard_active = False
        self.current_tab = idx
        self.nav_bar.selected_index = idx
        if idx == 0:
            self._refresh_dashboard()
        elif idx == 2:
            self._refresh_account_panel()
        self._refresh_view_visibility()
        self.page.update()

    def _on_nav_change(self, e: ft.ControlEvent) -> None:
        self._switch_tab(e.control.selected_index)


def main(page: ft.Page) -> None:
    CNGFuelLogApp(page)


if __name__ == "__main__":
    ft.run(main)
