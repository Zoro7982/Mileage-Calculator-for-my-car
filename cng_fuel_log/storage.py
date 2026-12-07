"""Local JSON persistence and fuel-log computation for dual-fuel CNG + Petrol cars."""

from __future__ import annotations

import json
import os
import tempfile
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

from cng_fuel_log.calculator import FuelMode, ValidationError, calculate_cng, calculate_mix, calculate_petrol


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


def _parse_month_key(recorded_at: Optional[str], created_at: str) -> str:
    return _parse_dt(recorded_at, created_at).strftime("%Y-%m")


def _parse_day_label(recorded_at: Optional[str], created_at: str) -> str:
    return _parse_dt(recorded_at, created_at).strftime("%d %b")


def format_month_label(month_key: str) -> str:
    """Format 'YYYY-MM' as 'Dec 2026'."""
    try:
        return datetime.strptime(month_key, "%Y-%m").strftime("%b %Y")
    except ValueError:
        return month_key


@dataclass
class AppSettings:
    """User-configurable vehicle, fuel rate, and odometer defaults."""

    vehicle_name: str = "My CNG Car"
    vehicle_reg: str = "MY CAR"
    cng_rate_per_kg: float = 95.0
    petrol_rate_per_litre: float = 105.0
    baseline_petrol_mileage: float = 18.0
    cng_tank_capacity_kg: float = 9.5
    initial_odometer_km: Optional[float] = None
    current_odometer_km: Optional[float] = None

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "AppSettings":
        defaults = cls()
        init_odo = data.get("initial_odometer_km")
        curr_odo = data.get("current_odometer_km")
        return cls(
            vehicle_name=str(data.get("vehicle_name", defaults.vehicle_name)),
            vehicle_reg=str(data.get("vehicle_reg", defaults.vehicle_reg)),
            cng_rate_per_kg=float(data.get("cng_rate_per_kg", defaults.cng_rate_per_kg)),
            petrol_rate_per_litre=float(
                data.get("petrol_rate_per_litre", defaults.petrol_rate_per_litre)
            ),
            baseline_petrol_mileage=float(
                data.get("baseline_petrol_mileage", defaults.baseline_petrol_mileage)
            ),
            cng_tank_capacity_kg=float(
                data.get("cng_tank_capacity_kg", defaults.cng_tank_capacity_kg)
            ),
            initial_odometer_km=float(init_odo) if init_odo is not None else None,
            current_odometer_km=float(curr_odo) if curr_odo is not None else None,
        )


@dataclass
class TripRecord:
    """Saved fuel log record across CNG, Petrol, and Mix modes."""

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

    @classmethod
    def from_dict(cls, data: dict) -> "TripRecord":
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
        )


@dataclass(frozen=True)
class PeriodStats:
    """Weighted mileage and cost metrics keeping CNG km/kg strictly separate from petrol km."""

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
) -> dict:
    """Compute normalized TripRecord fields for a Log Fuel submission.

    Handles:
    - Deriving quantity from (amount_paid / unit_price) or unit_price from (amount_paid / quantity).
    - Deriving distance from (odometer_km - previous_odometer_km), or direct distance if provided.
    - Partial fills (`full_tank=False`) or skipped odometer (`total_km=0`) without failing.
    - Mix split (`petrol_km > 0`) so petrol distance never inflates CNG km/kg.
    """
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
        raise ValidationError("Petrol distance cannot be negative.")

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

    # Effective mode: if user logged CNG with petrol_km > 0, treat as mix!
    effective_mode: FuelMode = "mix" if (mode == "cng" and petrol_km > 0) else mode

    if effective_mode == "petrol":
        if full_tank and total_km > 0:
            res = calculate_petrol(
                distance_km=total_km,
                petrol_litres=qty,
                petrol_total_cost=amount_paid,
            )
            return {
                "mode": "petrol",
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
            "mode": "petrol",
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
            )
            return {
                "mode": "mix",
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

        # Partial fill or first fill without prior distance
        p_rate = float(petrol_rate or 0.0)
        p_litres = (
            float(petrol_litres)
            if petrol_litres and petrol_litres > 0
            else ((petrol_km / assumed_petrol_mileage) if (petrol_km > 0 and assumed_petrol_mileage > 0) else 0.0)
        )
        p_cost = p_litres * p_rate
        combined_cost = amount_paid + p_cost
        return {
            "mode": "mix",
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
    """JSON-backed repository for fuel logs and vehicle settings."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self.path = Path(path) if path is not None else default_data_path()
        self.settings = AppSettings()
        self.trips: list[TripRecord] = []
        self.load()

    def load(self) -> None:
        if not self.path.exists():
            return
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return
        self.settings = AppSettings.from_dict(raw.get("settings", {}))
        self.trips = [TripRecord.from_dict(item) for item in raw.get("trips", [])]

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "settings": self.settings.to_dict(),
            "trips": [trip.to_dict() for trip in self.trips],
        }
        self.path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    def update_settings(self, settings: AppSettings) -> None:
        self.settings = settings
        self.save()

    def _sync_odo_from_trips(self, candidate_start: Optional[float] = None) -> None:
        odos = [t.odometer_km for t in self.trips if t.odometer_km is not None]
        if odos:
            self.settings.current_odometer_km = max(odos)
            min_odo = min(odos)
            if candidate_start is not None and candidate_start < min_odo:
                min_odo = candidate_start
            if (
                self.settings.initial_odometer_km is None
                or min_odo < self.settings.initial_odometer_km
            ):
                self.settings.initial_odometer_km = max(0.0, round(min_odo, 1))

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
    ) -> TripRecord:
        ts = recorded_at or datetime.now()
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
        )
        self.trips.insert(0, record)
        self.trips.sort(key=lambda t: t.timestamp, reverse=True)

        if odo_rounded is not None:
            start_odo = (
                round(float(previous_odometer_km), 1)
                if previous_odometer_km is not None
                else round(odo_rounded - total_km, 1)
            )
            self._sync_odo_from_trips(candidate_start=start_odo)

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
                )
                self.trips[idx] = updated
                self._sync_odo_from_trips()
                self.save()
                return updated
        return None

    def delete_trip(self, trip_id: str) -> None:
        self.trips = [t for t in self.trips if t.id != trip_id]
        self._sync_odo_from_trips()
        self.save()

    def clear_trips(self) -> None:
        self.trips = []
        self.save()

    def previous_odometer_for(self, exclude_trip_id: Optional[str] = None) -> Optional[float]:
        """Latest odometer reading excluding an optional trip being edited."""
        odos = [
            t.odometer_km
            for t in self.trips
            if t.odometer_km is not None and t.id != exclude_trip_id
        ]
        if odos:
            return max(odos)
        return self.settings.current_odometer_km if exclude_trip_id is None else self.settings.initial_odometer_km

    def recent_stations(self, limit: int = 4) -> list[str]:
        seen: list[str] = []
        for t in self.trips:
            if t.fuel_station and t.fuel_station not in seen:
                seen.append(t.fuel_station)
                if len(seen) >= limit:
                    break
        return seen

    def available_months(self) -> list[str]:
        current = datetime.now().strftime("%Y-%m")
        months = {t.month_key for t in self.trips}
        months.add(current)
        return sorted(months)

    def trips_for_month(self, month_key: str) -> list[TripRecord]:
        return [t for t in self.trips if t.month_key == month_key]

    def trips_for_week(self, reference: Optional[datetime] = None) -> list[TripRecord]:
        ref = reference or datetime.now()
        cutoff = ref - timedelta(days=7)
        return [t for t in self.trips if t.timestamp >= cutoff]

    def compute_odometer_stats(self, month_key: Optional[str] = None) -> OdometerStats:
        curr = self.settings.current_odometer_km
        init = self.settings.initial_odometer_km
        total_driven = round(curr - init, 1) if (curr is not None and init is not None) else None

        subset = self.trips_for_month(month_key) if month_key is not None else self.trips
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
            subset = self.trips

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
