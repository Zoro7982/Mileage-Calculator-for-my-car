"""Tata Punch iCNG dual-fuel mileage calculator package."""

from punch_mileage.calculator import (
    CNGResult,
    MixResult,
    PetrolResult,
    ValidationError,
    calculate_cng,
    calculate_mix,
    calculate_petrol,
    resolve_distance,
)
from punch_mileage.storage import (
    AppSettings,
    LifetimeStats,
    OdometerStats,
    PeriodStats,
    TripRecord,
    TripStore,
    build_fuel_log_payload,
    format_month_label,
)

__all__ = [
    "AppSettings",
    "CNGResult",
    "LifetimeStats",
    "MixResult",
    "OdometerStats",
    "PeriodStats",
    "PetrolResult",
    "TripRecord",
    "TripStore",
    "ValidationError",
    "build_fuel_log_payload",
    "calculate_cng",
    "calculate_mix",
    "calculate_petrol",
    "format_month_label",
    "resolve_distance",
]
