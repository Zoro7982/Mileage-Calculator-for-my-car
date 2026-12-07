"""Unit tests for dual-fuel CNG + Petrol mileage calculator and fuel-log storage."""

import tempfile
import unittest
from datetime import datetime
from pathlib import Path

from cng_fuel_log.calculator import (
    ValidationError,
    calculate_cng,
    calculate_mix,
    calculate_petrol,
    resolve_distance,
)
from cng_fuel_log.storage import (
    AppSettings,
    TripStore,
    build_fuel_log_payload,
    format_month_label,
)


class TestCalculator(unittest.TestCase):
    def test_user_mix_example_keeps_cng_and_petrol_separate(self) -> None:
        # User example: 9 kg CNG @ Rs 95/kg, 300 km on CNG, 100 km on Petrol
        res = calculate_mix(
            cng_kg=9.0,
            cng_km=300.0,
            petrol_km=100.0,
            cng_rate_per_kg=95.0,
            petrol_rate_per_litre=105.0,
            assumed_petrol_mileage=18.0,
        )
        # Pure CNG mileage MUST be 300 / 9 = 33.33 km/kg, NOT 400 / 9 = 44.44
        self.assertEqual(res.total_km, 400.0)
        self.assertEqual(res.cng_km, 300.0)
        self.assertEqual(res.petrol_km, 100.0)
        self.assertEqual(res.cng_cost, 855.0)
        self.assertEqual(res.cng_mileage_km_per_kg, 33.33)
        self.assertEqual(res.cng_cost_per_km, 2.85)
        self.assertTrue(res.petrol_is_estimated)
        self.assertAlmostEqual(res.petrol_litres, 5.556, places=3)
        self.assertAlmostEqual(res.petrol_cost, 583.33, places=2)
        self.assertAlmostEqual(res.total_cost, 1438.33, places=2)
        self.assertAlmostEqual(res.blended_cost_per_km, 3.60, places=2)
        self.assertGreater(res.savings_vs_pure_petrol, 0)

    def test_mix_from_total_and_petrol_distance(self) -> None:
        res = calculate_mix(
            cng_kg=9.0,
            total_km=400.0,
            petrol_km=100.0,
            cng_rate_per_kg=95.0,
            petrol_litres=5.0,
            petrol_rate_per_litre=105.0,
        )
        self.assertEqual(res.cng_km, 300.0)
        self.assertEqual(res.cng_mileage_km_per_kg, 33.33)
        self.assertFalse(res.petrol_is_estimated)
        self.assertEqual(res.petrol_mileage_km_per_litre, 20.0)
        self.assertEqual(res.petrol_cost, 525.0)
        self.assertEqual(res.total_cost, 1380.0)
        self.assertEqual(res.blended_cost_per_km, 3.45)

    def test_mix_rejects_petrol_exceeding_total(self) -> None:
        with self.assertRaises(ValidationError):
            calculate_mix(
                cng_kg=8.0,
                total_km=100.0,
                petrol_km=120.0,
                cng_rate_per_kg=95.0,
            )

    def test_cng_only_with_total_paid(self) -> None:
        res = calculate_cng(
            distance_km=270.0,
            cng_kg=9.0,
            cng_total_cost=855.0,
            baseline_petrol_mileage=18.0,
            petrol_rate_per_litre=105.0,
        )
        self.assertEqual(res.cng_rate_per_kg, 95.0)
        self.assertEqual(res.mileage_km_per_kg, 30.0)
        self.assertEqual(res.cost_per_km, 3.17)
        self.assertEqual(res.savings_vs_petrol, 720.0)

    def test_petrol_only(self) -> None:
        res = calculate_petrol(
            distance_km=360.0,
            petrol_litres=20.0,
            petrol_rate_per_litre=105.0,
        )
        self.assertEqual(res.mileage_km_per_litre, 18.0)
        self.assertEqual(res.total_cost, 2100.0)
        self.assertEqual(res.cost_per_km, 5.83)

    def test_resolve_distance_odometer(self) -> None:
        self.assertEqual(resolve_distance(odo_start=12400, odo_end=12700), 300.0)
        with self.assertRaises(ValidationError):
            resolve_distance(odo_start=12700, odo_end=12400)


class TestStorage(unittest.TestCase):
    def test_store_roundtrip_monthly_and_lifetime_stats(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "trips.json"
            store = TripStore(path)
            store.update_settings(AppSettings(cng_rate_per_kg=95.0, petrol_rate_per_litre=105.0))

            mix = calculate_mix(
                cng_kg=9.0,
                cng_km=300.0,
                petrol_km=100.0,
                cng_rate_per_kg=95.0,
                petrol_rate_per_litre=105.0,
                assumed_petrol_mileage=18.0,
            )
            store.add_trip(
                mode="mix",
                note="Highway + City",
                cng_km=mix.cng_km,
                petrol_km=mix.petrol_km,
                total_km=mix.total_km,
                cng_kg=mix.cng_kg,
                cng_cost=mix.cng_cost,
                cng_mileage_km_per_kg=mix.cng_mileage_km_per_kg,
                petrol_litres=mix.petrol_litres,
                petrol_cost=mix.petrol_cost,
                petrol_mileage_km_per_litre=mix.petrol_mileage_km_per_litre,
                petrol_is_estimated=mix.petrol_is_estimated,
                total_cost=mix.total_cost,
                blended_cost_per_km=mix.blended_cost_per_km,
                savings_vs_pure_petrol=mix.savings_vs_pure_petrol,
                recorded_at=datetime(2026, 12, 6, 9, 30),
            )

            petrol = calculate_petrol(distance_km=180.0, petrol_litres=10.0, petrol_rate_per_litre=105.0)
            store.add_trip(
                mode="petrol",
                note="Pure petrol run",
                cng_km=0.0,
                petrol_km=petrol.distance_km,
                total_km=petrol.distance_km,
                cng_kg=0.0,
                cng_cost=0.0,
                cng_mileage_km_per_kg=None,
                petrol_litres=petrol.petrol_litres,
                petrol_cost=petrol.total_cost,
                petrol_mileage_km_per_litre=petrol.mileage_km_per_litre,
                petrol_is_estimated=False,
                total_cost=petrol.total_cost,
                blended_cost_per_km=petrol.cost_per_km,
                savings_vs_pure_petrol=0.0,
                recorded_at=datetime(2026, 11, 20, 14, 15),
            )

            reloaded = TripStore(path)
            self.assertEqual(format_month_label("2026-12"), "Dec 2026")
            self.assertIn("2026-11", reloaded.available_months())
            self.assertIn("2026-12", reloaded.available_months())

            dec_stats = reloaded.compute_stats(month_key="2026-12")
            self.assertEqual(dec_stats.trip_count, 1)
            self.assertEqual(dec_stats.total_km, 400.0)
            self.assertEqual(dec_stats.avg_cng_mileage_km_per_kg, 33.33)
            self.assertIsNone(dec_stats.avg_petrol_mileage_km_per_litre)

            nov_stats = reloaded.compute_stats(month_key="2026-11")
            self.assertEqual(nov_stats.trip_count, 1)
            self.assertEqual(nov_stats.avg_petrol_mileage_km_per_litre, 18.0)

            lifetime = reloaded.compute_stats(month_key=None)
            self.assertEqual(lifetime.trip_count, 2)
            self.assertEqual(lifetime.total_km, 580.0)
            # Weighted CNG average uses only 300 km / 9 kg = 33.33 (ignores petrol km)
            self.assertEqual(lifetime.avg_cng_mileage_km_per_kg, 33.33)
            # Weighted Petrol average uses only actual non-estimated petrol run (180 / 10 = 18.0)
            self.assertEqual(lifetime.avg_petrol_mileage_km_per_litre, 18.0)

    def test_fuel_log_odometer_tracking_and_period_driven(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            path = Path(tmpdir) / "odo.json"
            store = TripStore(path)

            mix = calculate_mix(
                cng_kg=9.0,
                total_km=400.0,
                petrol_km=100.0,
                cng_rate_per_kg=95.0,
                petrol_rate_per_litre=105.0,
                assumed_petrol_mileage=18.0,
            )
            store.add_trip(
                mode="mix",
                note="Fill 1",
                cng_km=mix.cng_km,
                petrol_km=mix.petrol_km,
                total_km=mix.total_km,
                cng_kg=mix.cng_kg,
                cng_cost=mix.cng_cost,
                cng_mileage_km_per_kg=mix.cng_mileage_km_per_kg,
                petrol_litres=mix.petrol_litres,
                petrol_cost=mix.petrol_cost,
                petrol_mileage_km_per_litre=mix.petrol_mileage_km_per_litre,
                petrol_is_estimated=mix.petrol_is_estimated,
                total_cost=mix.total_cost,
                blended_cost_per_km=mix.blended_cost_per_km,
                savings_vs_pure_petrol=mix.savings_vs_pure_petrol,
                recorded_at=datetime(2026, 12, 1, 9, 0),
                odometer_km=12400.0,
                previous_odometer_km=12000.0,
            )

            cng = calculate_cng(distance_km=270.0, cng_kg=9.0, cng_rate_per_kg=95.0)
            store.add_trip(
                mode="cng",
                note="Fill 2",
                cng_km=cng.distance_km,
                petrol_km=0.0,
                total_km=cng.distance_km,
                cng_kg=cng.cng_kg,
                cng_cost=cng.total_cost,
                cng_mileage_km_per_kg=cng.mileage_km_per_kg,
                petrol_litres=0.0,
                petrol_cost=0.0,
                petrol_mileage_km_per_litre=None,
                petrol_is_estimated=False,
                total_cost=cng.total_cost,
                blended_cost_per_km=cng.cost_per_km,
                savings_vs_pure_petrol=None,
                recorded_at=datetime(2026, 12, 6, 9, 0),
                odometer_km=12670.0,
            )

            dec_odo = store.compute_odometer_stats(month_key="2026-12")
            self.assertEqual(dec_odo.initial_odometer_km, 12000.0)
            self.assertEqual(dec_odo.current_odometer_km, 12670.0)
            self.assertEqual(dec_odo.total_driven_km, 670.0)
            self.assertEqual(dec_odo.period_driven_km, 670.0)

    def test_build_fuel_log_payload_mix_partial_and_edit(self) -> None:
        # Mix via odometer (16670 -> 17070 = 400 km total, 100 km Petrol -> 300 km CNG)
        payload = build_fuel_log_payload(
            mode="mix",
            amount_paid=855.0,
            unit_price=95.0,
            quantity=None,
            odometer_km=17070.0,
            previous_odometer_km=16670.0,
            full_tank=True,
            petrol_km=100.0,
            petrol_rate=105.0,
            assumed_petrol_mileage=18.0,
        )
        self.assertEqual(payload["mode"], "mix")
        self.assertEqual(payload["cng_kg"], 9.0)
        self.assertEqual(payload["cng_km"], 300.0)
        self.assertEqual(payload["petrol_km"], 100.0)
        self.assertEqual(payload["cng_mileage_km_per_kg"], 33.33)

        # Partial fill keeps expense & quantity without mileage
        partial = build_fuel_log_payload(
            mode="cng",
            amount_paid=555.0,
            unit_price=95.0,
            quantity=None,
            odometer_km=16800.0,
            previous_odometer_km=16670.0,
            full_tank=False,
        )
        self.assertIsNone(partial["cng_mileage_km_per_kg"])
        self.assertEqual(partial["cng_cost"], 555.0)

        with tempfile.TemporaryDirectory() as tmpdir:
            store = TripStore(Path(tmpdir) / "edit.json")
            saved = store.add_trip(
                note="Initial",
                odometer_km=16800.0,
                previous_odometer_km=16670.0,
                full_tank=True,
                fuel_station="City CNG",
                payment_method="UPI",
                **partial,
            )
            self.assertEqual(store.recent_stations(), ["City CNG"])
            updated = store.update_trip(
                saved.id,
                note="Updated full tank",
                odometer_km=17070.0,
                full_tank=True,
                fuel_station="City CNG",
                payment_method="Card",
                **payload,
            )
            self.assertIsNotNone(updated)
            self.assertEqual(store.trips[0].payment_method, "Card")
            self.assertEqual(store.settings.current_odometer_km, 17070.0)

    def test_default_data_path_uses_flet_storage_and_avoids_unwritable_data(self) -> None:
        import os
        from unittest.mock import patch
        from cng_fuel_log.storage import default_data_path

        with tempfile.TemporaryDirectory() as tmpdir:
            with patch.dict(os.environ, {"FLET_APP_STORAGE_DATA": tmpdir, "HOME": "/data"}):
                resolved = default_data_path()
                self.assertEqual(resolved, Path(tmpdir) / "data.json")

            # Even without FLET_APP_STORAGE_DATA, HOME=/data must never return /data/.cng_fuel_log
            env_without_flet = {k: v for k, v in os.environ.items() if k != "FLET_APP_STORAGE_DATA"}
            env_without_flet["HOME"] = "/data"
            with patch.dict(os.environ, env_without_flet, clear=True):
                resolved_fallback = default_data_path()
                self.assertFalse(str(resolved_fallback).startswith("/data/.cng_fuel_log"))

    def test_clear_and_delete_last_trip_resets_odometer_and_rates(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            store = TripStore(Path(tmpdir) / "clear.json")
            self.assertEqual(store.active_vehicle.cng_rate_per_kg, 0.0)

            p = build_fuel_log_payload("cng", 855.0, 95.0, None, 10300.0, 10000.0, True)
            rec = store.add_trip(note="Fill 1", odometer_km=10300.0, previous_odometer_km=10000.0, **p)
            self.assertEqual(store.previous_odometer_for(), 10300.0)
            self.assertEqual(store.active_vehicle.cng_rate_per_kg, 95.0)

            # Deleting last remaining trip clears odometer
            store.delete_trip(rec.id)
            self.assertIsNone(store.active_vehicle.current_odometer_km)
            self.assertIsNone(store.active_vehicle.initial_odometer_km)
            self.assertIsNone(store.previous_odometer_for())

            # Re-add and then clear_trips -> resets odometer & saved rates
            store.add_trip(note="Fill 2", odometer_km=10500.0, previous_odometer_km=10200.0, **p)
            store.clear_trips()
            self.assertEqual(len(store.trips), 0)
            self.assertIsNone(store.active_vehicle.current_odometer_km)
            self.assertIsNone(store.active_vehicle.initial_odometer_km)
            self.assertIsNone(store.previous_odometer_for())
            self.assertEqual(store.active_vehicle.cng_rate_per_kg, 0.0)



if __name__ == "__main__":
    unittest.main()
