"""Tests for Diesel/Mix support, multi-car profiles, Guest mode, and Supabase sync."""

import json
import tempfile
import unittest
from pathlib import Path

import httpx

from cng_fuel_log.calculator import calculate_diesel, calculate_mix
from cng_fuel_log.presets import CUSTOM_CAR_OPTION
from cng_fuel_log.storage import TripStore, VehicleProfile, build_fuel_log_payload
from cng_fuel_log.supabase_client import (
    AuthSession,
    SupabaseClient,
    SupabaseConfig,
    extract_oauth_code_or_tokens,
    generate_pkce_pair,
)


def _make_mock_supabase() -> tuple[SupabaseClient, dict]:
    """Build an in-memory mock Supabase server via httpx.MockTransport."""
    state = {
        "profiles": {},
        "vehicles": {},
        "fuel_logs": {},
        "requests": [],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        state["requests"].append((request.method, request.url.path))
        path = request.url.path

        if path == "/auth/v1/signup":
            body = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "access_token": "tok_signup",
                    "refresh_token": "ref_signup",
                    "user": {
                        "id": "usr_123",
                        "email": body["email"],
                        "user_metadata": body.get("data", {}),
                    },
                },
            )

        if path == "/auth/v1/token":
            grant_type = request.url.params.get("grant_type")
            if grant_type == "password":
                body = json.loads(request.content)
                return httpx.Response(
                    200,
                    json={
                        "access_token": "tok_login",
                        "refresh_token": "ref_login",
                        "user": {
                            "id": "usr_123",
                            "email": body["email"],
                            "user_metadata": {"full_name": "Test Driver"},
                        },
                    },
                )
            if grant_type == "pkce":
                return httpx.Response(
                    200,
                    json={
                        "access_token": "tok_google",
                        "refresh_token": "ref_google",
                        "user": {
                            "id": "usr_123",
                            "email": "driver@gmail.com",
                            "user_metadata": {"full_name": "Google Driver"},
                        },
                    },
                )

        if path == "/rest/v1/profiles":
            if request.method == "POST":
                body = json.loads(request.content)
                state["profiles"][body["id"]] = body
                return httpx.Response(201, json=[body])

        if path == "/rest/v1/vehicles":
            if request.method == "GET":
                return httpx.Response(200, json=list(state["vehicles"].values()))
            if request.method == "POST":
                rows = json.loads(request.content)
                for row in rows:
                    state["vehicles"][row["id"]] = row
                return httpx.Response(201, json=rows)
            if request.method == "DELETE":
                vid = request.url.params.get("id", "").removeprefix("eq.")
                state["vehicles"].pop(vid, None)
                return httpx.Response(204)

        if path == "/rest/v1/fuel_logs":
            if request.method == "GET":
                return httpx.Response(200, json=list(state["fuel_logs"].values()))
            if request.method == "POST":
                rows = json.loads(request.content)
                for row in rows:
                    state["fuel_logs"][row["id"]] = row
                return httpx.Response(201, json=rows)
            if request.method == "DELETE":
                lid = request.url.params.get("id", "").removeprefix("eq.")
                state["fuel_logs"].pop(lid, None)
                return httpx.Response(204)

        if path == "/auth/v1/logout":
            return httpx.Response(204)

        return httpx.Response(404, json={"message": f"Unhandled {path}"})

    client = SupabaseClient(
        SupabaseConfig(url="https://demo.supabase.co", anon_key="anon_key_demo"),
        transport=httpx.MockTransport(handler),
    )
    return client, state


class TestDieselAndMultiCar(unittest.TestCase):
    def test_diesel_and_cng_diesel_mix(self) -> None:
        d = calculate_diesel(distance_km=400.0, diesel_litres=20.0, diesel_rate_per_litre=92.0)
        self.assertEqual(d.mileage_km_per_litre, 20.0)
        self.assertEqual(d.total_cost, 1840.0)

        mix = calculate_mix(
            cng_kg=8.0,
            cng_km=240.0,
            petrol_km=100.0,
            cng_rate_per_kg=95.0,
            petrol_rate_per_litre=92.0,
            assumed_petrol_mileage=20.0,
            liquid_fuel_type="diesel",
        )
        self.assertEqual(mix.liquid_fuel_type, "diesel")
        self.assertEqual(mix.cng_mileage_km_per_kg, 30.0)

        payload = build_fuel_log_payload(
            mode="diesel",
            amount_paid=920.0,
            unit_price=92.0,
            quantity=None,
            odometer_km=10200.0,
            previous_odometer_km=10000.0,
            full_tank=True,
        )
        self.assertEqual(payload["mode"], "diesel")
        self.assertEqual(payload["liquid_fuel_type"], "diesel")
        self.assertEqual(payload["petrol_mileage_km_per_litre"], 20.0)

    def test_multicar_scoping(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = TripStore(Path(tmpdir) / "multicar.json")
            car1 = store.add_vehicle(
                VehicleProfile(id="car_1", vehicle_name="City CNG", vehicle_reg="CAR01", fuel_config="cng_petrol")
            )
            p1 = build_fuel_log_payload("cng", 855.0, 95.0, None, 1300.0, 1000.0, True)
            store.add_trip(note="Car 1 fill", odometer_km=1300.0, previous_odometer_km=1000.0, **p1)

            car2 = store.add_vehicle(
                VehicleProfile(id="car_2", vehicle_name="Highway Diesel", vehicle_reg="CAR02", fuel_config="diesel")
            )
            p2 = build_fuel_log_payload("diesel", 920.0, 92.0, None, 5200.0, 5000.0, True)
            store.add_trip(note="Car 2 fill", odometer_km=5200.0, previous_odometer_km=5000.0, **p2)

            self.assertEqual(store.active_vehicle_id, car2.id)
            self.assertEqual(len(store.trips_for_active_vehicle()), 1)
            self.assertEqual(store.compute_stats().avg_petrol_mileage_km_per_litre, 20.0)

            store.switch_vehicle(car1.id)
            self.assertEqual(len(store.trips_for_active_vehicle()), 1)
            self.assertEqual(store.compute_stats().avg_cng_mileage_km_per_kg, 33.33)


class TestGuestToCloudSync(unittest.TestCase):
    def test_guest_has_no_cloud_access_until_signin_then_auto_uploads(self) -> None:
        client, remote_state = _make_mock_supabase()
        with tempfile.TemporaryDirectory() as tmpdir:
            store = TripStore(Path(tmpdir) / "sync.json")
            store.enter_guest_mode()
            self.assertTrue(store.is_guest)

            # Log as Guest — remote_state MUST receive zero requests!
            payload = build_fuel_log_payload("cng", 855.0, 95.0, None, 10300.0, 10000.0, True)
            store.add_trip(
                note="Guest Fill",
                odometer_km=10300.0,
                previous_odometer_km=10000.0,
                client=client,
                **payload,
            )
            self.assertEqual(len(remote_state["requests"]), 0)
            self.assertFalse(store.trips[0].synced_to_cloud)

            # Pre-seed an existing remote log from another device
            remote_state["vehicles"]["veh_remote"] = {
                "id": "veh_remote",
                "user_id": "usr_123",
                "vehicle_name": "Weekend SUV",
                "vehicle_reg": "SUV99",
                "fuel_config": "diesel",
                "cng_rate_per_kg": 95.0,
                "petrol_rate_per_litre": 105.0,
                "diesel_rate_per_litre": 92.0,
                "baseline_petrol_mileage": 16.0,
                "cng_tank_capacity_kg": 9.5,
                "initial_odometer_km": 20000.0,
                "current_odometer_km": 20300.0,
                "is_active": False,
            }

            # User signs in -> Guest logs auto-upload & merge!
            session = client.sign_in_email("driver@example.com", "secret123")
            up_v, up_l = store.sync_after_login(session, client=client)

            self.assertFalse(store.is_guest)
            self.assertEqual(up_l, 1)
            self.assertEqual(up_v, 1)
            self.assertTrue(store.trips[0].synced_to_cloud)
            self.assertEqual(len(remote_state["fuel_logs"]), 1)
            self.assertEqual(len(store.vehicles), 2)

    def test_pkce_and_google_oauth_helpers(self) -> None:
        verifier, challenge = generate_pkce_pair()
        self.assertTrue(len(verifier) >= 40)
        self.assertNotIn("=", challenge)

        code, tokens = extract_oauth_code_or_tokens("http://127.0.0.1:9999/callback?code=abc123")
        self.assertEqual(code, "abc123")
        self.assertIsNone(tokens)

        client, _ = _make_mock_supabase()
        session = client.exchange_pkce_code("abc123", verifier)
        self.assertEqual(session.provider, "google")
        self.assertEqual(session.full_name, "Google Driver")

        sess2, confirm, _ = client.sign_up_email("new@example.com", "pass123", "New User")
        self.assertFalse(confirm)
        self.assertIsNotNone(sess2)
        self.assertEqual(CUSTOM_CAR_OPTION, "Other (Enter car name)")

    def test_publishable_key_headers_and_default_config(self) -> None:
        import os
        from unittest.mock import patch

        with patch.dict(
            os.environ,
            {
                "SUPABASE_URL": "https://demo.supabase.co",
                "SUPABASE_ANON_KEY": "sb_publishable_testkey",
            },
        ):
            cfg = SupabaseConfig.from_env()
            self.assertEqual(cfg.url, "https://demo.supabase.co")
            self.assertEqual(cfg.anon_key, "sb_publishable_testkey")

        pub_client = SupabaseClient(
            SupabaseConfig(url="https://demo.supabase.co", anon_key="sb_publishable_testkey")
        )
        unauth_headers = pub_client._headers()
        self.assertEqual(unauth_headers["apikey"], "sb_publishable_testkey")
        self.assertNotIn("Authorization", unauth_headers)

        auth_headers = pub_client._headers(access_token="user_jwt_123")
        self.assertEqual(auth_headers["Authorization"], "Bearer user_jwt_123")


if __name__ == "__main__":
    unittest.main()
