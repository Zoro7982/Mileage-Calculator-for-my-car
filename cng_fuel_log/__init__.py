"""Dual-fuel CNG, Petrol & Diesel fuel log and mileage calculator package."""

from cng_fuel_log.calculator import (
    CNGResult,
    MixResult,
    PetrolResult,
    ValidationError,
    calculate_cng,
    calculate_diesel,
    calculate_liquid_fuel,
    calculate_mix,
    calculate_petrol,
    resolve_distance,
)
from cng_fuel_log.presets import (
    CAR_PRESETS,
    CUSTOM_CAR_OPTION,
    FUEL_CONFIG_OPTIONS,
    FuelConfig,
)
from cng_fuel_log.storage import (
    AppSettings,
    LifetimeStats,
    OdometerStats,
    PeriodStats,
    TripRecord,
    TripStore,
    VehicleProfile,
    build_fuel_log_payload,
    format_month_label,
)
from cng_fuel_log.supabase_client import (
    AuthSession,
    SupabaseClient,
    SupabaseConfig,
    SupabaseError,
)

__all__ = [
    "AppSettings",
    "AuthSession",
    "CAR_PRESETS",
    "CNGResult",
    "CUSTOM_CAR_OPTION",
    "FUEL_CONFIG_OPTIONS",
    "FuelConfig",
    "LifetimeStats",
    "MixResult",
    "OdometerStats",
    "PeriodStats",
    "PetrolResult",
    "SupabaseClient",
    "SupabaseConfig",
    "SupabaseError",
    "TripRecord",
    "TripStore",
    "ValidationError",
    "VehicleProfile",
    "build_fuel_log_payload",
    "calculate_cng",
    "calculate_diesel",
    "calculate_liquid_fuel",
    "calculate_mix",
    "calculate_petrol",
    "format_month_label",
    "resolve_distance",
]
