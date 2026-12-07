"""Vehicle presets and fuel configuration definitions."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

FuelConfig = Literal["cng_petrol", "petrol", "diesel", "cng_diesel"]

CUSTOM_CAR_OPTION = "Other (Enter car name)"

FUEL_CONFIG_OPTIONS: list[tuple[FuelConfig, str]] = [
    ("cng_petrol", "CNG + Petrol (Mix)"),
    ("petrol", "Petrol Only"),
    ("diesel", "Diesel Only"),
    ("cng_diesel", "CNG + Diesel (Mix)"),
]

FUEL_CONFIG_LABELS: dict[str, str] = dict(FUEL_CONFIG_OPTIONS)


@dataclass(frozen=True)
class CarPreset:
    name: str
    default_fuel_config: FuelConfig
    default_liquid_mileage: float
    default_cng_tank_kg: float = 9.5


CAR_PRESETS: list[CarPreset] = [
    CarPreset("Maruti Suzuki WagonR S-CNG", "cng_petrol", 21.0, 8.5),
    CarPreset("Maruti Suzuki Swift", "petrol", 20.0, 0.0),
    CarPreset("Maruti Suzuki Dzire", "cng_petrol", 20.0, 9.0),
    CarPreset("Maruti Suzuki Ertiga S-CNG", "cng_petrol", 17.0, 9.5),
    CarPreset("Maruti Suzuki Brezza", "cng_petrol", 17.5, 9.0),
    CarPreset("Maruti Suzuki Fronx", "cng_petrol", 19.0, 9.0),
    CarPreset("Maruti Suzuki Baleno", "cng_petrol", 20.0, 9.0),
    CarPreset("Maruti Suzuki Grand Vitara", "cng_petrol", 18.0, 9.5),
    CarPreset("Tata Punch iCNG", "cng_petrol", 18.0, 9.5),
    CarPreset("Tata Tiago iCNG", "cng_petrol", 19.0, 9.0),
    CarPreset("Tata Tigor iCNG", "cng_petrol", 19.0, 9.0),
    CarPreset("Tata Nexon iCNG", "cng_petrol", 17.0, 9.5),
    CarPreset("Tata Nexon Diesel", "diesel", 21.0, 0.0),
    CarPreset("Tata Altroz", "cng_petrol", 18.5, 9.0),
    CarPreset("Hyundai Grand i10 Nios", "cng_petrol", 18.5, 9.0),
    CarPreset("Hyundai Aura", "cng_petrol", 18.5, 9.0),
    CarPreset("Hyundai Exter", "cng_petrol", 18.0, 9.0),
    CarPreset("Hyundai Creta Petrol", "petrol", 15.5, 0.0),
    CarPreset("Hyundai Creta Diesel", "diesel", 19.5, 0.0),
    CarPreset("Hyundai Venue", "petrol", 16.5, 0.0),
    CarPreset("Toyota Glanza", "cng_petrol", 20.0, 9.0),
    CarPreset("Toyota Innova Crysta Diesel", "diesel", 13.0, 0.0),
    CarPreset("Honda City", "petrol", 16.0, 0.0),
    CarPreset("Honda Amaze", "petrol", 17.0, 0.0),
    CarPreset("Mahindra XUV 3XO", "diesel", 19.0, 0.0),
    CarPreset("Mahindra Scorpio-N Diesel", "diesel", 14.5, 0.0),
    CarPreset("Kia Sonet", "diesel", 19.5, 0.0),
    CarPreset("Kia Seltos", "petrol", 15.5, 0.0),
]

CAR_PRESET_MAP: dict[str, CarPreset] = {p.name: p for p in CAR_PRESETS}


def fuel_modes_for_config(fuel_config: str) -> list[str]:
    """Return enabled fuel modes in UI order for a vehicle's fuel configuration."""
    if fuel_config == "petrol":
        return ["petrol"]
    if fuel_config == "diesel":
        return ["diesel"]
    if fuel_config == "cng_diesel":
        return ["cng", "diesel", "mix"]
    return ["cng", "petrol", "mix"]


def liquid_fuel_for_config(fuel_config: str) -> Literal["petrol", "diesel"]:
    """Return the liquid fuel paired with CNG (or standalone) for a vehicle."""
    if fuel_config in ("diesel", "cng_diesel"):
        return "diesel"
    return "petrol"
