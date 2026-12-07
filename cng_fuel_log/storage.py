"""Local cache, multi-vehicle management, and Supabase cloud sync for CNG Mix Fuel Log."""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from cng_fuel_log.calculator import (
    FuelMode,
    LiquidFuelType,
    ValidationError,
    calculate_cng,
    calculate_liquid_fuel,
    calculate_mix,
)
from cng_fuel_log.presets import FuelConfig, liquid_fuel_for_config
from cng_fuel_log.supabase_client import AuthSession, SupabaseClient, SupabaseConfig, SupabaseError


def _parse_dt(recorded_at: Optional[str], created_at: str) -> datetime:
    if recorded_at:
        try:
            return datetime.fromisoformat(recorded_at)
        except ValueError:
            pass
    for fmt in ("%d %b %Y, %I:%M %p", "%d %B %Y . %I:%M %p", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(created_at, fmt)
        except ValueError:
            continue
    return datetime.now()


def format_month_label(month_key: str) -> str:
    """Format 'YYYY-MM' as 'Dec 2026'."""
    try:
        return datetime.strptime(month_key, "%Y-%m").strftime("%b %Y")
    except ValueError:
        return month_key


@dataclass
class VehicleProfile:
    """Per-vehicle settings supporting CNG, Petrol, Diesel, and Mix configurations."""

    vehicle_name: str = "My CNG Car"
    vehicle_reg: str = "MY CAR"
    fuel_config: FuelConfig = "cng_petrol"
    cng_rate_per_kg: float = 0.0
    petrol_rate_per_litre: float = 0.0
    diesel_rate_per_litre: float = 0.0
    baseline_petrol_mileage: float = 18.0
    cng_tank_capacity_kg: float = 9.5
    initial_odometer_km: Optional[float] = None
    current_odometer_km: Optional[float] = None
    id: str = "default"
    is_default_placeholder: bool = False

    @property
    def liquid_fuel_type(self) -> LiquidFuelType:
        return liquid_fuel_for_config(self.fuel_config)

    @property
    def default_liquid_rate(self) -> float:
        return (
            self.diesel_rate_per_litre
            if self.liquid_fuel_type == "diesel"
            else self.petrol_rate_per_litre
        )

    def to_dict(self) -> dict:
        return asdict(self)

    def to_supabase_row(self, user_id: str, is_active: bool) -> dict:
        return {
            "id": self.id,
            "user_id": user_id,
            "vehicle_name": self.vehicle_name,
            "vehicle_reg": self.vehicle_reg,
            "fuel_config": self.fuel_config,
            "cng_rate_per_kg": self.cng_rate_per_kg,
            "petrol_rate_per_litre": self.petrol_rate_per_litre,
            "diesel_rate_per_litre": self.diesel_rate_per_litre,
            "baseline_petrol_mileage": self.baseline_petrol_mileage,
            "cng_tank_capacity_kg": self.cng_tank_capacity_kg,
            "initial_odometer_km": self.initial_odometer_km,
            "current_odometer_km": self.current_odometer_km,
            "is_active": is_active,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "VehicleProfile":
        defaults = cls()
        init_odo = data.get("initial_odometer_km")
        curr_odo = data.get("current_odometer_km")
        return cls(
            id=str(data.get("id") or "default"),
            vehicle_name=str(data.get("vehicle_name", defaults.vehicle_name)),
            vehicle_reg=str(data.get("vehicle_reg", defaults.vehicle_reg)),
            fuel_config=data.get("fuel_config", defaults.fuel_config),
            cng_rate_per_kg=float(data.get("cng_rate_per_kg", defaults.cng_rate_per_kg)),
            petrol_rate_per_litre=float(
                data.get("petrol_rate_per_litre", defaults.petrol_rate_per_litre)
            ),
            diesel_rate_per_litre=float(
                data.get("diesel_rate_per_litre", defaults.diesel_rate_per_litre)
            ),
            baseline_petrol_mileage=float(
                data.get("baseline_petrol_mileage", defaults.baseline_petrol_mileage)
            ),
            cng_tank_capacity_kg=float(
                data.get("cng_tank_capacity_kg", defaults.cng_tank_capacity_kg)
            ),
            initial_odometer_km=float(init_odo) if init_odo is not None else None,
            current_odometer_km=float(curr_odo) if curr_odo is not None else None,
            is_default_placeholder=bool(data.get("is_default_placeholder", False)),
        )


# Backward-compatible alias
AppSettings = VehicleProfile


@dataclass
class TripRecord:
    """Saved fuel fill record across CNG, Petrol, Diesel, and Mix modes."""

    id: str
    created_at: str
    mode: FuelMode
    note: str
    cng_km: float
    petrol_km: float
    total_km: float
    cng_kg: float
    cng_cost: float
    cng_mileage_km_per_kg: Optional[float]
    petrol_litres: float
    petrol_cost: float
    petrol_mileage_km_per_litre: Optional[float]
    petrol_is_estimated: bool
    total_cost: float
    blended_cost_per_km: float
    savings_vs_pure_petrol: Optional[float]
    recorded_at: str = ""
    odometer_km: Optional[float] = None
    full_tank: bool = True
    fuel_station: str = ""
    payment_method: str = ""
    vehicle_id: str = "default"
    liquid_fuel_type: LiquidFuelType = "petrol"
    synced_to_cloud: bool = False

    @property
    def timestamp(self) -> datetime:
        return _parse_dt(self.recorded_at, self.created_at)

    @property
    def month_key(self) -> str:
        return self.timestamp.strftime("%Y-%m")

    @property
    def day_label(self) -> str:
        return self.timestamp.strftime("%d %b")

    @property
    def day_num(self) -> int:
        return self.timestamp.day

    def to_dict(self) -> dict:
        return asdict(self)

    def to_supabase_row(self, user_id: str) -> dict:
        return {
            "id": self.id,
            "user_id": user_id,
            "vehicle_id": self.vehicle_id,
            "mode": self.mode,
            "liquid_fuel_type": self.liquid_fuel_type,
            "note": self.note,
            "cng_km": self.cng_km,
            "petrol_km": self.petrol_km,
            "total_km": self.total_km,
            "cng_kg": self.cng_kg,
            "cng_cost": self.cng_cost,
            "cng_mileage_km_per_kg": self.cng_mileage_km_per_kg,
            "petrol_litres": self.petrol_litres,
            "petrol_cost": self.petrol_cost,
            "petrol_mileage_km_per_litre": self.petrol_mileage_km_per_litre,
            "petrol_is_estimated": self.petrol_is_estimated,
            "total_cost": self.total_cost,
            "blended_cost_per_km": self.blended_cost_per_km,
            "savings_vs_pure_petrol": self.savings_vs_pure_petrol,
            "created_at": self.created_at,
            "recorded_at": self.recorded_at,
            "odometer_km": self.odometer_km,
            "full_tank": self.full_tank,
            "fuel_station": self.fuel_station,
            "payment_method": self.payment_method,
        }

    @classmethod
    def from_dict(cls, data: dict, default_synced: bool = False) -> "TripRecord":
        odo = data.get("odometer_km")
        return cls(
            id=str(data["id"]),
            created_at=str(data["created_at"]),
            mode=data["mode"],
            note=str(data.get("note", "")),
            cng_km=float(data.get("cng_km", 0.0)),
            petrol_km=float(data.get("petrol_km", 0.0)),
            total_km=float(data.get("total_km", 0.0)),
            cng_kg=float(data.get("cng_kg", 0.0)),
            cng_cost=float(data.get("cng_cost", 0.0)),
            cng_mileage_km_per_kg=data.get("cng_mileage_km_per_kg"),
            petrol_litres=float(data.get("petrol_litres", 0.0)),
            petrol_cost=float(data.get("petrol_cost", 0.0)),
            petrol_mileage_km_per_litre=data.get("petrol_mileage_km_per_litre"),
            petrol_is_estimated=bool(data.get("petrol_is_estimated", False)),
            total_cost=float(data.get("total_cost", 0.0)),
            blended_cost_per_km=float(data.get("blended_cost_per_km", 0.0)),
            savings_vs_pure_petrol=data.get("savings_vs_pure_petrol"),
            recorded_at=str(data.get("recorded_at", "")),
            odometer_km=float(odo) if odo is not None else None,
            full_tank=bool(data.get("full_tank", True)),
            fuel_station=str(data.get("fuel_station", "")),
            payment_method=str(data.get("payment_method", "")),
            vehicle_id=str(data.get("vehicle_id") or "default"),
            liquid_fuel_type=data.get("liquid_fuel_type", "petrol"),
            synced_to_cloud=bool(data.get("synced_to_cloud", default_synced)),
        )


@dataclass(frozen=True)
class PeriodStats:
    """Weighted mileage and cost metrics keeping CNG km/kg strictly separate from liquid km."""

    trip_count: int
    total_km: float
    total_cng_km: float
    total_petrol_km: float
    total_cng_kg: float
    total_petrol_litres_actual: float
    total_spent: float
    total_saved: float
    avg_cng_mileage_km_per_kg: Optional[float]
    avg_petrol_mileage_km_per_litre: Optional[float]
    overall_cost_per_km: Optional[float]


@dataclass(frozen=True)
class OdometerStats:
    """Car odometer and distance-driven summary derived from fuel fills."""

    current_odometer_km: Optional[float]
    initial_odometer_km: Optional[float]
    total_driven_km: Optional[float]
    period_driven_km: float


LifetimeStats = PeriodStats


def build_fuel_log_payload(
    mode: FuelMode,
    amount_paid: float,
    unit_price: Optional[float],
    quantity: Optional[float],
    odometer_km: Optional[float],
    previous_odometer_km: Optional[float],
    full_tank: bool,
    petrol_km: float = 0.0,
    petrol_litres: Optional[float] = None,
    petrol_rate: Optional[float] = None,
    assumed_petrol_mileage: float = 18.0,
    direct_cng_km: Optional[float] = None,
    direct_total_km: Optional[float] = None,
    liquid_fuel_type: LiquidFuelType = "petrol",
) -> dict:
    """Compute normalized TripRecord fields for CNG, Petrol, Diesel, or Mix logs."""
    if amount_paid <= 0:
        raise ValidationError("Total amount must be greater than 0.")

    if quantity is not None and quantity > 0:
        qty = float(quantity)
        rate = float(amount_paid) / qty
    elif unit_price is not None and unit_price > 0:
        rate = float(unit_price)
        qty = float(amount_paid) / rate
    else:
        raise ValidationError("Enter either Fuel Price or Quantity.")

    if petrol_km < 0:
        raise ValidationError("Liquid fuel distance cannot be negative.")

    total_km = 0.0
    if odometer_km is not None:
        if odometer_km < 0:
            raise ValidationError("Odometer reading cannot be negative.")
        if previous_odometer_km is not None:
            if odometer_km < previous_odometer_km:
                raise ValidationError(
                    f"Odometer ({odometer_km:g} km) cannot be less than last reading ({previous_odometer_km:g} km)."
                )
            total_km = float(odometer_km - previous_odometer_km)
    elif direct_total_km is not None and direct_total_km > 0:
        total_km = float(direct_total_km)
    elif direct_cng_km is not None and direct_cng_km > 0:
        total_km = float(direct_cng_km) + float(petrol_km)

    effective_mode: FuelMode = "mix" if (mode == "cng" and petrol_km > 0) else mode

    if effective_mode in ("petrol", "diesel"):
        liq_type: LiquidFuelType = "diesel" if effective_mode == "diesel" else "petrol"
        label = "Diesel" if liq_type == "diesel" else "Petrol"
        if full_tank and total_km > 0:
            res = calculate_liquid_fuel(
                distance_km=total_km,
                litres=qty,
                total_cost=amount_paid,
                fuel_label=label,
            )
            return {
                "mode": effective_mode,
                "liquid_fuel_type": liq_type,
                "cng_km": 0.0,
                "petrol_km": res.distance_km,
                "total_km": res.distance_km,
                "cng_kg": 0.0,
                "cng_cost": 0.0,
                "cng_mileage_km_per_kg": None,
                "petrol_litres": res.petrol_litres,
                "petrol_cost": res.total_cost,
                "petrol_mileage_km_per_litre": res.mileage_km_per_litre,
                "petrol_is_estimated": False,
                "total_cost": res.total_cost,
                "blended_cost_per_km": res.cost_per_km,
                "savings_vs_pure_petrol": 0.0,
            }
        return {
            "mode": effective_mode,
            "liquid_fuel_type": liq_type,
            "cng_km": 0.0,
            "petrol_km": round(total_km, 2),
            "total_km": round(total_km, 2),
            "cng_kg": 0.0,
            "cng_cost": 0.0,
            "cng_mileage_km_per_kg": None,
            "petrol_litres": round(qty, 3),
            "petrol_cost": round(amount_paid, 2),
            "petrol_mileage_km_per_litre": None,
            "petrol_is_estimated": False,
            "total_cost": round(amount_paid, 2),
            "blended_cost_per_km": round(amount_paid / total_km, 2) if total_km > 0 else 0.0,
            "savings_vs_pure_petrol": 0.0,
        }

    if effective_mode == "mix":
        if direct_cng_km is not None and direct_cng_km > 0 and odometer_km is None:
            cng_km = float(direct_cng_km)
        else:
            cng_km = max(0.0, total_km - petrol_km)

        if full_tank and cng_km > 0:
            res = calculate_mix(
                cng_kg=qty,
                cng_km=cng_km,
                petrol_km=petrol_km,
                cng_total_cost=amount_paid,
                petrol_litres=petrol_litres,
                petrol_rate_per_litre=petrol_rate,
                assumed_petrol_mileage=assumed_petrol_mileage,
                liquid_fuel_type=liquid_fuel_type,
            )
            return {
                "mode": "mix",
                "liquid_fuel_type": liquid_fuel_type,
                "cng_km": res.cng_km,
                "petrol_km": res.petrol_km,
                "total_km": res.total_km,
                "cng_kg": res.cng_kg,
                "cng_cost": res.cng_cost,
                "cng_mileage_km_per_kg": res.cng_mileage_km_per_kg,
                "petrol_litres": res.petrol_litres,
                "petrol_cost": res.petrol_cost,
                "petrol_mileage_km_per_litre": res.petrol_mileage_km_per_litre,
                "petrol_is_estimated": res.petrol_is_estimated,
                "total_cost": res.total_cost,
                "blended_cost_per_km": res.blended_cost_per_km,
                "savings_vs_pure_petrol": res.savings_vs_pure_petrol,
            }

        p_rate = float(petrol_rate or 0.0)
        p_litres = (
            float(petrol_litres)
            if petrol_litres and petrol_litres > 0
            else (
                (petrol_km / assumed_petrol_mileage)
                if (petrol_km > 0 and assumed_petrol_mileage > 0)
                else 0.0
            )
        )
        p_cost = p_litres * p_rate
        combined_cost = amount_paid + p_cost
        return {
            "mode": "mix",
            "liquid_fuel_type": liquid_fuel_type,
            "cng_km": round(cng_km, 2),
            "petrol_km": round(petrol_km, 2),
            "total_km": round(total_km, 2),
            "cng_kg": round(qty, 3),
            "cng_cost": round(amount_paid, 2),
            "cng_mileage_km_per_kg": None,
            "petrol_litres": round(p_litres, 3),
            "petrol_cost": round(p_cost, 2),
            "petrol_mileage_km_per_litre": None,
            "petrol_is_estimated": not bool(petrol_litres and petrol_litres > 0),
            "total_cost": round(combined_cost, 2),
            "blended_cost_per_km": round(combined_cost / total_km, 2) if total_km > 0 else 0.0,
            "savings_vs_pure_petrol": None,
        }

    # Pure CNG fill
    if full_tank and total_km > 0:
        res = calculate_cng(
            distance_km=total_km,
            cng_kg=qty,
            cng_total_cost=amount_paid,
            baseline_petrol_mileage=assumed_petrol_mileage,
            petrol_rate_per_litre=petrol_rate,
        )
        return {
            "mode": "cng",
            "liquid_fuel_type": liquid_fuel_type,
            "cng_km": res.distance_km,
            "petrol_km": 0.0,
            "total_km": res.distance_km,
            "cng_kg": res.cng_kg,
            "cng_cost": res.total_cost,
            "cng_mileage_km_per_kg": res.mileage_km_per_kg,
            "petrol_litres": 0.0,
            "petrol_cost": 0.0,
            "petrol_mileage_km_per_litre": None,
            "petrol_is_estimated": False,
            "total_cost": res.total_cost,
            "blended_cost_per_km": res.cost_per_km,
            "savings_vs_pure_petrol": res.savings_vs_petrol,
        }

    return {
        "mode": "cng",
        "liquid_fuel_type": liquid_fuel_type,
        "cng_km": round(total_km, 2),
        "petrol_km": 0.0,
        "total_km": round(total_km, 2),
        "cng_kg": round(qty, 3),
        "cng_cost": round(amount_paid, 2),
        "cng_mileage_km_per_kg": None,
        "petrol_litres": 0.0,
        "petrol_cost": 0.0,
        "petrol_mileage_km_per_litre": None,
        "petrol_is_estimated": False,
        "total_cost": round(amount_paid, 2),
        "blended_cost_per_km": round(amount_paid / total_km, 2) if total_km > 0 else 0.0,
        "savings_vs_pure_petrol": None,
    }


def _is_writable_dir(directory: Path) -> bool:
    """Return True if directory exists (or can be created) and is writable."""
    try:
        directory.mkdir(parents=True, exist_ok=True)
        return os.access(directory, os.W_OK)
    except OSError:
        return False


def default_data_path() -> Path:
    """Resolve a durable, writable JSON storage path across Android, iOS, and desktop."""
    flet_data_dir = os.environ.get("FLET_APP_STORAGE_DATA")
    if flet_data_dir:
        candidate = Path(flet_data_dir)
        if _is_writable_dir(candidate):
            return candidate / "data.json"

    home = Path.home()
    if str(home) != "/data":
        home_dir = home / ".cng_fuel_log"
        if _is_writable_dir(home_dir):
            return home_dir / "data.json"

    cwd_dir = Path.cwd() / ".cng_fuel_log"
    if _is_writable_dir(cwd_dir):
        return cwd_dir / "data.json"

    temp_dir = Path(os.environ.get("FLET_APP_STORAGE_TEMP") or tempfile.gettempdir()) / "cng_fuel_log"
    _is_writable_dir(temp_dir)
    return temp_dir / "data.json"


class TripStore:
    """Local-first repository with multi-car profiles, Guest mode, and Supabase sync."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path) if path is not None else default_data_path()
        self.vehicles: list[VehicleProfile] = [
            VehicleProfile(id="default", is_default_placeholder=True)
        ]
        self.active_vehicle_id: str = "default"
        self.trips: list[TripRecord] = []
        self.session: Optional[AuthSession] = None
        self.guest_chosen: bool = False
        self.cloud_config: SupabaseConfig = SupabaseConfig.from_env()
        self.last_sync_error: str = ""
        self.load()

    @property
    def is_guest(self) -> bool:
        return self.session is None

    @property
    def active_vehicle(self) -> VehicleProfile:
        for v in self.vehicles:
            if v.id == self.active_vehicle_id:
                return v
        return self.vehicles[0]

    @property
    def settings(self) -> VehicleProfile:
        """Backward-compatible accessor returning the currently active vehicle."""
        return self.active_vehicle

    def _client(self, client_override: Optional[SupabaseClient] = None) -> Optional[SupabaseClient]:
        if client_override is not None:
            return client_override
        if self.cloud_config.is_configured:
            return SupabaseClient(self.cloud_config)
        return None

    def load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return

        if raw.get("vehicles"):
            self.vehicles = [VehicleProfile.from_dict(v) for v in raw["vehicles"]]
            self.active_vehicle_id = str(raw.get("active_vehicle_id") or self.vehicles[0].id)
        elif raw.get("settings"):
            v = VehicleProfile.from_dict(raw["settings"])
            self.vehicles = [v]
            self.active_vehicle_id = v.id

        if not self.vehicles:
            self.vehicles = [VehicleProfile(id="default", is_default_placeholder=True)]
            self.active_vehicle_id = "default"

        self.trips = [TripRecord.from_dict(item) for item in raw.get("trips", [])]
        if raw.get("session"):
            self.session = AuthSession.from_dict(raw["session"])
        self.guest_chosen = bool(raw.get("guest_chosen", False))
        self.cloud_config = SupabaseConfig.from_env()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "vehicles": [v.to_dict() for v in self.vehicles],
            "active_vehicle_id": self.active_vehicle_id,
            "trips": [trip.to_dict() for trip in self.trips],
            "session": self.session.to_dict() if self.session is not None else None,
            "guest_chosen": self.guest_chosen,
        }
        self.path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def enter_guest_mode(self) -> None:
        self.guest_chosen = True
        self.save()

    # ------------------------------------------------------------------
    # MULTI-VEHICLE MANAGEMENT
    # ------------------------------------------------------------------
    def add_vehicle(
        self,
        vehicle: VehicleProfile,
        make_active: bool = True,
        client: Optional[SupabaseClient] = None,
        sync_to_cloud: bool = True,
    ) -> VehicleProfile:
        if not vehicle.id or vehicle.id == "default":
            vehicle.id = f"veh_{uuid.uuid4().hex[:10]}"
        vehicle.is_default_placeholder = False

        # Replace untouched empty placeholder if this is the user's first real car
        if (
            len(self.vehicles) == 1
            and self.vehicles[0].is_default_placeholder
            and not self.trips
        ):
            old_id = self.vehicles[0].id
            self.vehicles = [vehicle]
            for t in self.trips:
                if t.vehicle_id == old_id:
                    t.vehicle_id = vehicle.id
        else:
            self.vehicles.append(vehicle)

        if make_active:
            self.active_vehicle_id = vehicle.id

        if sync_to_cloud:
            self._push_vehicles_if_authed(client)
        self.save()
        return vehicle

    def switch_vehicle(self, vehicle_id: str, client: Optional[SupabaseClient] = None) -> None:
        if any(v.id == vehicle_id for v in self.vehicles):
            self.active_vehicle_id = vehicle_id
            self._push_vehicles_if_authed(client)
            self.save()

    def update_settings(
        self,
        settings: VehicleProfile,
        client: Optional[SupabaseClient] = None,
    ) -> None:
        settings.id = self.active_vehicle.id
        settings.is_default_placeholder = False
        for idx, v in enumerate(self.vehicles):
            if v.id == settings.id:
                self.vehicles[idx] = settings
                break
        self._push_vehicles_if_authed(client)
        self.save()

    def delete_vehicle(self, vehicle_id: str, client: Optional[SupabaseClient] = None) -> bool:
        if len(self.vehicles) <= 1:
            return False
        self.vehicles = [v for v in self.vehicles if v.id != vehicle_id]
        self.trips = [t for t in self.trips if t.vehicle_id != vehicle_id]
        if self.active_vehicle_id == vehicle_id:
            self.active_vehicle_id = self.vehicles[0].id

        supa = self._client(client)
        if self.session is not None and supa is not None:
            try:
                self.session = supa.delete_vehicle(self.session, vehicle_id)
                self.last_sync_error = ""
            except SupabaseError as exc:
                self.last_sync_error = str(exc)

        self.save()
        return True

    def _push_vehicles_if_authed(self, client: Optional[SupabaseClient] = None) -> None:
        supa = self._client(client)
        if self.session is None or supa is None:
            return
        try:
            rows = [
                v.to_supabase_row(self.session.user_id, is_active=(v.id == self.active_vehicle_id))
                for v in self.vehicles
            ]
            self.session = supa.upsert_vehicles(self.session, rows)
            self.last_sync_error = ""
        except SupabaseError as exc:
            self.last_sync_error = str(exc)

    def _sync_odo_from_trips(
        self, vehicle_id: str, candidate_start: Optional[float] = None
    ) -> None:
        veh = next((v for v in self.vehicles if v.id == vehicle_id), None)
        if veh is None:
            return
        odos = [
            t.odometer_km
            for t in self.trips
            if t.vehicle_id == vehicle_id and t.odometer_km is not None
        ]
        if odos:
            veh.current_odometer_km = max(odos)
            min_odo = min(odos)
            if candidate_start is not None and candidate_start < min_odo:
                min_odo = candidate_start
            if veh.initial_odometer_km is None or min_odo < veh.initial_odometer_km:
                veh.initial_odometer_km = max(0.0, round(min_odo, 1))
        else:
            veh.current_odometer_km = None
            veh.initial_odometer_km = None

    # ------------------------------------------------------------------
    # FUEL LOG CRUD (GUEST LOCAL-ONLY OR CLOUD-SYNCED)
    # ------------------------------------------------------------------
    def add_trip(
        self,
        mode: FuelMode,
        note: str,
        cng_km: float,
        petrol_km: float,
        total_km: float,
        cng_kg: float,
        cng_cost: float,
        cng_mileage_km_per_kg: Optional[float],
        petrol_litres: float,
        petrol_cost: float,
        petrol_mileage_km_per_litre: Optional[float],
        petrol_is_estimated: bool,
        total_cost: float,
        blended_cost_per_km: float,
        savings_vs_pure_petrol: Optional[float],
        recorded_at: Optional[datetime] = None,
        odometer_km: Optional[float] = None,
        previous_odometer_km: Optional[float] = None,
        full_tank: bool = True,
        fuel_station: str = "",
        payment_method: str = "",
        vehicle_id: Optional[str] = None,
        liquid_fuel_type: Optional[LiquidFuelType] = None,
        client: Optional[SupabaseClient] = None,
    ) -> TripRecord:
        ts = recorded_at or datetime.now()
        target_veh_id = vehicle_id or self.active_vehicle_id
        veh = next((v for v in self.vehicles if v.id == target_veh_id), self.active_vehicle)
        veh.is_default_placeholder = False

        liq_type = liquid_fuel_type or veh.liquid_fuel_type
        odo_rounded = round(float(odometer_km), 1) if odometer_km is not None else None
        record = TripRecord(
            id=uuid.uuid4().hex[:10],
            created_at=ts.strftime("%d %b %Y, %I:%M %p"),
            recorded_at=ts.isoformat(timespec="seconds"),
            mode=mode,
            note=note.strip(),
            cng_km=cng_km,
            petrol_km=petrol_km,
            total_km=total_km,
            cng_kg=cng_kg,
            cng_cost=cng_cost,
            cng_mileage_km_per_kg=cng_mileage_km_per_kg,
            petrol_litres=petrol_litres,
            petrol_cost=petrol_cost,
            petrol_mileage_km_per_litre=petrol_mileage_km_per_litre,
            petrol_is_estimated=petrol_is_estimated,
            total_cost=total_cost,
            blended_cost_per_km=blended_cost_per_km,
            savings_vs_pure_petrol=savings_vs_pure_petrol,
            odometer_km=odo_rounded,
            full_tank=full_tank,
            fuel_station=fuel_station.strip(),
            payment_method=payment_method.strip(),
            vehicle_id=veh.id,
            liquid_fuel_type=liq_type,
            synced_to_cloud=False,
        )
        self.trips.insert(0, record)
        self.trips.sort(key=lambda t: t.timestamp, reverse=True)

        if odo_rounded is not None:
            start_odo = (
                round(float(previous_odometer_km), 1)
                if previous_odometer_km is not None
                else round(odo_rounded - total_km, 1)
            )
            self._sync_odo_from_trips(veh.id, candidate_start=start_odo)

        if cng_kg > 0 and cng_cost > 0:
            veh.cng_rate_per_kg = round(cng_cost / cng_kg, 2)
        if petrol_litres > 0 and petrol_cost > 0 and not petrol_is_estimated:
            rate_val = round(petrol_cost / petrol_litres, 2)
            if liq_type == "diesel":
                veh.diesel_rate_per_litre = rate_val
            else:
                veh.petrol_rate_per_litre = rate_val

        # Guest mode MUST NOT call cloud APIs; only authenticated sessions sync
        supa = self._client(client)
        if self.session is not None and supa is not None:
            try:
                self.session = supa.upsert_vehicles(
                    self.session,
                    [veh.to_supabase_row(self.session.user_id, is_active=(veh.id == self.active_vehicle_id))],
                )
                self.session = supa.upsert_fuel_logs(
                    self.session, [record.to_supabase_row(self.session.user_id)]
                )
                record.synced_to_cloud = True
                self.last_sync_error = ""
            except SupabaseError as exc:
                self.last_sync_error = str(exc)

        self.save()
        return record

    def update_trip(
        self,
        trip_id: str,
        *,
        mode: FuelMode,
        note: str,
        cng_km: float,
        petrol_km: float,
        total_km: float,
        cng_kg: float,
        cng_cost: float,
        cng_mileage_km_per_kg: Optional[float],
        petrol_litres: float,
        petrol_cost: float,
        petrol_mileage_km_per_litre: Optional[float],
        petrol_is_estimated: bool,
        total_cost: float,
        blended_cost_per_km: float,
        savings_vs_pure_petrol: Optional[float],
        odometer_km: Optional[float] = None,
        full_tank: bool = True,
        fuel_station: str = "",
        payment_method: str = "",
        liquid_fuel_type: Optional[LiquidFuelType] = None,
        client: Optional[SupabaseClient] = None,
    ) -> Optional[TripRecord]:
        for idx, existing in enumerate(self.trips):
            if existing.id == trip_id:
                updated = TripRecord(
                    id=existing.id,
                    created_at=existing.created_at,
                    recorded_at=existing.recorded_at,
                    mode=mode,
                    note=note.strip(),
                    cng_km=cng_km,
                    petrol_km=petrol_km,
                    total_km=total_km,
                    cng_kg=cng_kg,
                    cng_cost=cng_cost,
                    cng_mileage_km_per_kg=cng_mileage_km_per_kg,
                    petrol_litres=petrol_litres,
                    petrol_cost=petrol_cost,
                    petrol_mileage_km_per_litre=petrol_mileage_km_per_litre,
                    petrol_is_estimated=petrol_is_estimated,
                    total_cost=total_cost,
                    blended_cost_per_km=blended_cost_per_km,
                    savings_vs_pure_petrol=savings_vs_pure_petrol,
                    odometer_km=round(float(odometer_km), 1) if odometer_km is not None else None,
                    full_tank=full_tank,
                    fuel_station=fuel_station.strip(),
                    payment_method=payment_method.strip(),
                    vehicle_id=existing.vehicle_id,
                    liquid_fuel_type=liquid_fuel_type or existing.liquid_fuel_type,
                    synced_to_cloud=False,
                )
                self.trips[idx] = updated
                self._sync_odo_from_trips(updated.vehicle_id)

                supa = self._client(client)
                if self.session is not None and supa is not None:
                    try:
                        self.session = supa.upsert_fuel_logs(
                            self.session, [updated.to_supabase_row(self.session.user_id)]
                        )
                        updated.synced_to_cloud = True
                        self._push_vehicles_if_authed(supa)
                        self.last_sync_error = ""
                    except SupabaseError as exc:
                        self.last_sync_error = str(exc)

                self.save()
                return updated
        return None

    def delete_trip(self, trip_id: str, client: Optional[SupabaseClient] = None) -> None:
        target = next((t for t in self.trips if t.id == trip_id), None)
        self.trips = [t for t in self.trips if t.id != trip_id]
        if target is not None:
            self._sync_odo_from_trips(target.vehicle_id)

        supa = self._client(client)
        if self.session is not None and supa is not None:
            try:
                self.session = supa.delete_fuel_log(self.session, trip_id)
                self._push_vehicles_if_authed(supa)
                self.last_sync_error = ""
            except SupabaseError as exc:
                self.last_sync_error = str(exc)

        self.save()

    def clear_trips(self, client: Optional[SupabaseClient] = None) -> None:
        vid = self.active_vehicle_id
        self.trips = [t for t in self.trips if t.vehicle_id != vid]
        veh = self.active_vehicle
        veh.initial_odometer_km = None
        veh.current_odometer_km = None
        veh.cng_rate_per_kg = 0.0
        veh.petrol_rate_per_litre = 0.0
        veh.diesel_rate_per_litre = 0.0

        supa = self._client(client)
        if self.session is not None and supa is not None:
            try:
                self.session = supa.clear_vehicle_logs(self.session, vid)
                self._push_vehicles_if_authed(supa)
                self.last_sync_error = ""
            except SupabaseError as exc:
                self.last_sync_error = str(exc)
        self.save()

    # ------------------------------------------------------------------
    # CLOUD AUTH + AUTOMATIC GUEST -> CLOUD MIGRATION ON SIGN IN
    # ------------------------------------------------------------------
    def sync_after_login(
        self,
        session: AuthSession,
        client: Optional[SupabaseClient] = None,
        signup_vehicle: Optional[VehicleProfile] = None,
    ) -> tuple[int, int]:
        """Bind session, auto-upload any guest vehicles/logs, and merge cloud state.

        Returns (uploaded_vehicles_count, uploaded_logs_count).
        """
        supa = self._client(client)
        if supa is None:
            raise SupabaseError("Supabase client is not configured.")

        self.session = session
        self.guest_chosen = False

        # Ensure profile exists (especially for OAuth / Email confirmation logins)
        session = supa.upsert_profile(session, session.full_name, session.email)

        remote_veh_rows, session = supa.fetch_vehicles(session)
        remote_log_rows, session = supa.fetch_fuel_logs(session)

        remote_vehicles = [VehicleProfile.from_dict(r) for r in remote_veh_rows]
        remote_logs = [TripRecord.from_dict(r, default_synced=True) for r in remote_log_rows]

        # If a vehicle was selected during Sign-Up, ensure it's registered locally first
        if signup_vehicle is not None:
            self.add_vehicle(signup_vehicle, make_active=True, sync_to_cloud=False)

        # Remap generic 'default' guest vehicle ID to a unique per-car UUID before cloud upload
        # so it won't collide with another user's ID in Supabase primary key!
        for v in self.vehicles:
            if v.id == "default" and (not v.is_default_placeholder or any(t.vehicle_id == "default" for t in self.trips)):
                new_id = f"veh_{uuid.uuid4().hex[:10]}"
                for t in self.trips:
                    if t.vehicle_id == "default":
                        t.vehicle_id = new_id
                if self.active_vehicle_id == "default":
                    self.active_vehicle_id = new_id
                v.id = new_id

        # Decide which local guest vehicles should be uploaded:
        # skip an untouched empty placeholder if remote already has vehicles.
        local_real_vehicles = [
            v
            for v in self.vehicles
            if (not v.is_default_placeholder) or any(t.vehicle_id == v.id for t in self.trips)
        ]
        if not local_real_vehicles and not remote_vehicles:
            # First ever login with no guest trips & no remote vehicles -> keep & upload default car
            self.vehicles[0].id = f"veh_{uuid.uuid4().hex[:10]}"
            self.vehicles[0].is_default_placeholder = False
            self.active_vehicle_id = self.vehicles[0].id
            local_real_vehicles = list(self.vehicles)

        # Merge vehicles (local guest vehicles take precedence for pending edits, remote fills rest)
        merged_veh_by_id: dict[str, VehicleProfile] = {v.id: v for v in remote_vehicles}
        uploaded_vehicles = 0
        for v in local_real_vehicles:
            if v.id not in merged_veh_by_id:
                uploaded_vehicles += 1
            merged_veh_by_id[v.id] = v

        # Upload local real vehicles
        if local_real_vehicles:
            veh_rows_to_upload = [
                v.to_supabase_row(
                    session.user_id,
                    is_active=(v.id == self.active_vehicle_id),
                )
                for v in merged_veh_by_id.values()
            ]
            session = supa.upsert_vehicles(session, veh_rows_to_upload)

        # Upload all unsynced guest/local fuel logs
        unsynced_logs = [t for t in self.trips if not t.synced_to_cloud]
        if unsynced_logs:
            log_rows = [t.to_supabase_row(session.user_id) for t in unsynced_logs]
            session = supa.upsert_fuel_logs(session, log_rows)
            for t in unsynced_logs:
                t.synced_to_cloud = True

        # Merge remote + local fuel logs by ID
        merged_logs_by_id: dict[str, TripRecord] = {t.id: t for t in remote_logs}
        for t in self.trips:
            merged_logs_by_id[t.id] = t

        self.vehicles = list(merged_veh_by_id.values())
        if not self.vehicles:
            self.vehicles = [VehicleProfile(id=f"veh_{uuid.uuid4().hex[:10]}")]

        # Pick active vehicle: prefer signup/local active if it's real, else remote active
        if self.active_vehicle_id not in merged_veh_by_id:
            remote_active = next((r["id"] for r in remote_veh_rows if r.get("is_active")), None)
            self.active_vehicle_id = remote_active or self.vehicles[0].id

        self.trips = sorted(merged_logs_by_id.values(), key=lambda t: t.timestamp, reverse=True)
        for v in self.vehicles:
            self._sync_odo_from_trips(v.id)

        self.session = session
        self.last_sync_error = ""
        self.save()
        return uploaded_vehicles, len(unsynced_logs)

    def sign_out(self, client: Optional[SupabaseClient] = None) -> None:
        supa = self._client(client)
        if self.session is not None and supa is not None:
            supa.sign_out(self.session.access_token)
        self.session = None
        self.guest_chosen = False
        self.last_sync_error = ""
        self.save()

    # ------------------------------------------------------------------
    # VEHICLE-SCOPED QUERIES & STATS
    # ------------------------------------------------------------------
    def trips_for_active_vehicle(self) -> list[TripRecord]:
        return [t for t in self.trips if t.vehicle_id == self.active_vehicle_id]

    def previous_odometer_for(self, exclude_trip_id: Optional[str] = None) -> Optional[float]:
        veh_trips = self.trips_for_active_vehicle()
        odos = [
            t.odometer_km
            for t in veh_trips
            if t.odometer_km is not None and t.id != exclude_trip_id
        ]
        if odos:
            return max(odos)
        return (
            self.active_vehicle.current_odometer_km
            if exclude_trip_id is None
            else self.active_vehicle.initial_odometer_km
        )

    def recent_stations(self, limit: int = 4) -> list[str]:
        seen: list[str] = []
        for t in self.trips_for_active_vehicle():
            if t.fuel_station and t.fuel_station not in seen:
                seen.append(t.fuel_station)
                if len(seen) >= limit:
                    break
        return seen

    def available_months(self) -> list[str]:
        current = datetime.now().strftime("%Y-%m")
        months = {t.month_key for t in self.trips_for_active_vehicle()}
        months.add(current)
        return sorted(months)

    def trips_for_month(self, month_key: str) -> list[TripRecord]:
        return [t for t in self.trips_for_active_vehicle() if t.month_key == month_key]

    def trips_for_week(self, reference: Optional[datetime] = None) -> list[TripRecord]:
        ref = reference or datetime.now()
        cutoff = ref - timedelta(days=7)
        return [t for t in self.trips_for_active_vehicle() if t.timestamp >= cutoff]

    def compute_odometer_stats(self, month_key: Optional[str] = None) -> OdometerStats:
        veh = self.active_vehicle
        curr = veh.current_odometer_km
        init = veh.initial_odometer_km
        total_driven = round(curr - init, 1) if (curr is not None and init is not None) else None

        subset = (
            self.trips_for_month(month_key)
            if month_key is not None
            else self.trips_for_active_vehicle()
        )
        period_driven = round(sum(t.total_km for t in subset), 1)
        return OdometerStats(
            current_odometer_km=curr,
            initial_odometer_km=init,
            total_driven_km=total_driven,
            period_driven_km=period_driven,
        )

    def compute_stats(
        self, month_key: Optional[str] = None, subset_override: Optional[list[TripRecord]] = None
    ) -> PeriodStats:
        if subset_override is not None:
            subset = subset_override
        elif month_key is not None:
            subset = self.trips_for_month(month_key)
        else:
            subset = self.trips_for_active_vehicle()

        total_km = sum(t.total_km for t in subset)
        total_cng_km = sum(t.cng_km for t in subset)
        total_petrol_km = sum(t.petrol_km for t in subset)
        total_cng_kg = sum(t.cng_kg for t in subset)

        actual_petrol_km = sum(
            t.petrol_km for t in subset if not t.petrol_is_estimated and t.petrol_litres > 0
        )
        actual_petrol_litres = sum(
            t.petrol_litres
            for t in subset
            if not t.petrol_is_estimated and t.petrol_litres > 0
        )

        total_spent = sum(t.total_cost for t in subset)
        total_saved = sum(
            t.savings_vs_pure_petrol for t in subset if t.savings_vs_pure_petrol is not None
        )

        avg_cng = (total_cng_km / total_cng_kg) if total_cng_kg > 0 else None
        avg_petrol = (actual_petrol_km / actual_petrol_litres) if actual_petrol_litres > 0 else None
        overall_cost = (total_spent / total_km) if total_km > 0 else None

        return PeriodStats(
            trip_count=len(subset),
            total_km=round(total_km, 1),
            total_cng_km=round(total_cng_km, 1),
            total_petrol_km=round(total_petrol_km, 1),
            total_cng_kg=round(total_cng_kg, 2),
            total_petrol_litres_actual=round(actual_petrol_litres, 2),
            total_spent=round(total_spent, 2),
            total_saved=round(total_saved, 2),
            avg_cng_mileage_km_per_kg=round(avg_cng, 2) if avg_cng is not None else None,
            avg_petrol_mileage_km_per_litre=round(avg_petrol, 2)
            if avg_petrol is not None
            else None,
            overall_cost_per_km=round(overall_cost, 2) if overall_cost is not None else None,
        )
