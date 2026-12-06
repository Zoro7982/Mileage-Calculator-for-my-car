"""Dual-fuel CNG & Petrol fuel log and mileage calculator package."""

from cng_fuel_log.calculator import (
    CNGResult,
    MixResult,
    PetrolResult,
    ValidationError,
    calculate_cng,
    calculate_mix,
    calculate_petrol,
    resolve_distance,
)
from cng_fuel_log.storage import (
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
