"""Core fuel mileage and dual-fuel (CNG + Petrol) calculation engine.

Designed for dual-fuel CNG + Petrol vehicles so that petrol
distance never inflates CNG km/kg mileage, while still computing blended
running costs, effective petrol-equivalent mileage, and savings.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Literal, Optional

FuelMode = Literal["mix", "cng", "petrol", "diesel"]
LiquidFuelType = Literal["petrol", "diesel"]


class ValidationError(ValueError):
    """Raised when user-supplied trip inputs are invalid."""


@dataclass(frozen=True)
class CNGResult:
    """Result for a pure CNG trip."""

    distance_km: float
    cng_kg: float
    cng_rate_per_kg: float
    total_cost: float
    mileage_km_per_kg: float
    cost_per_km: float
    savings_vs_petrol: Optional[float] = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class PetrolResult:
    """Result for a pure Petrol trip."""

    distance_km: float
    petrol_litres: float
    petrol_rate_per_litre: float
    total_cost: float
    mileage_km_per_litre: float
    cost_per_km: float

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class MixResult:
    """Result for a mixed CNG + Petrol trip without polluting CNG km/kg."""

    cng_km: float
    petrol_km: float
    total_km: float
    cng_share_pct: float
    petrol_share_pct: float

    cng_kg: float
    cng_rate_per_kg: float
    cng_cost: float
    cng_mileage_km_per_kg: float
    cng_cost_per_km: float

    petrol_litres: float
    petrol_rate_per_litre: float
    petrol_cost: float
    petrol_mileage_km_per_litre: float
    petrol_cost_per_km: float
    petrol_is_estimated: bool

    total_cost: float
    blended_cost_per_km: float
    petrol_equivalent_mileage: Optional[float]
    pure_petrol_trip_cost: Optional[float]
    savings_vs_pure_petrol: Optional[float]
    savings_pct: Optional[float]
    liquid_fuel_type: LiquidFuelType = "petrol"

    def to_dict(self) -> dict:
        return asdict(self)


def _require_positive(value: float, label: str) -> float:
    if value <= 0:
        raise ValidationError(f"{label} must be greater than 0.")
    return float(value)


def _require_non_negative(value: float, label: str) -> float:
    if value < 0:
        raise ValidationError(f"{label} cannot be negative.")
    return float(value)


def resolve_distance(
    distance_km: Optional[float] = None,
    odo_start: Optional[float] = None,
    odo_end: Optional[float] = None,
    label: str = "Distance",
) -> float:
    """Resolve distance from either direct km or odometer readings."""
    if odo_start is not None and odo_end is not None:
        if odo_end <= odo_start:
            raise ValidationError("End odometer must be greater than start odometer.")
        return float(odo_end - odo_start)
    if distance_km is not None:
        return _require_positive(distance_km, label)
    raise ValidationError(f"Provide either {label} or both start and end odometer values.")


def resolve_rate_and_cost(
    quantity: float,
    rate: Optional[float] = None,
    total_cost: Optional[float] = None,
    qty_label: str = "Fuel quantity",
    rate_label: str = "Fuel rate",
) -> tuple[float, float]:
    """Return (rate_per_unit, total_cost) from either unit rate or total paid."""
    qty = _require_positive(quantity, qty_label)
    if total_cost is not None and total_cost > 0:
        cost = float(total_cost)
        return cost / qty, cost
    if rate is not None and rate >= 0:
        unit_rate = float(rate)
        return unit_rate, qty * unit_rate
    raise ValidationError(f"Provide {rate_label} or total amount paid.")


def calculate_cng(
    distance_km: float,
    cng_kg: float,
    cng_rate_per_kg: Optional[float] = None,
    cng_total_cost: Optional[float] = None,
    baseline_petrol_mileage: Optional[float] = None,
    petrol_rate_per_litre: Optional[float] = None,
) -> CNGResult:
    """Calculate mileage and running cost for a CNG-only trip."""
    dist = _require_positive(distance_km, "CNG distance (km)")
    qty = _require_positive(cng_kg, "CNG filled (kg)")
    rate, cost = resolve_rate_and_cost(
        qty,
        rate=cng_rate_per_kg,
        total_cost=cng_total_cost,
        qty_label="CNG filled (kg)",
        rate_label="CNG price (₹/kg)",
    )
    mileage = dist / qty
    cost_per_km = cost / dist

    savings = None
    if (
        baseline_petrol_mileage is not None
        and baseline_petrol_mileage > 0
        and petrol_rate_per_litre is not None
        and petrol_rate_per_litre > 0
    ):
        petrol_equivalent_cost = (dist / baseline_petrol_mileage) * petrol_rate_per_litre
        savings = petrol_equivalent_cost - cost

    return CNGResult(
        distance_km=round(dist, 2),
        cng_kg=round(qty, 3),
        cng_rate_per_kg=round(rate, 2),
        total_cost=round(cost, 2),
        mileage_km_per_kg=round(mileage, 2),
        cost_per_km=round(cost_per_km, 2),
        savings_vs_petrol=round(savings, 2) if savings is not None else None,
    )


def calculate_liquid_fuel(
    distance_km: float,
    litres: float,
    rate_per_litre: Optional[float] = None,
    total_cost: Optional[float] = None,
    fuel_label: str = "Petrol",
) -> PetrolResult:
    """Calculate mileage and running cost for a Petrol or Diesel trip."""
    dist = _require_positive(distance_km, f"{fuel_label} distance (km)")
    qty = _require_positive(litres, f"{fuel_label} filled (L)")
    rate, cost = resolve_rate_and_cost(
        qty,
        rate=rate_per_litre,
        total_cost=total_cost,
        qty_label=f"{fuel_label} filled (L)",
        rate_label=f"{fuel_label} price (₹/L)",
    )
    mileage = dist / qty
    cost_per_km = cost / dist

    return PetrolResult(
        distance_km=round(dist, 2),
        petrol_litres=round(qty, 3),
        petrol_rate_per_litre=round(rate, 2),
        total_cost=round(cost, 2),
        mileage_km_per_litre=round(mileage, 2),
        cost_per_km=round(cost_per_km, 2),
    )


def calculate_petrol(
    distance_km: float,
    petrol_litres: float,
    petrol_rate_per_litre: Optional[float] = None,
    petrol_total_cost: Optional[float] = None,
) -> PetrolResult:
    """Calculate mileage and running cost for a Petrol-only trip."""
    return calculate_liquid_fuel(
        distance_km=distance_km,
        litres=petrol_litres,
        rate_per_litre=petrol_rate_per_litre,
        total_cost=petrol_total_cost,
        fuel_label="Petrol",
    )


def calculate_diesel(
    distance_km: float,
    diesel_litres: float,
    diesel_rate_per_litre: Optional[float] = None,
    diesel_total_cost: Optional[float] = None,
) -> PetrolResult:
    """Calculate mileage and running cost for a Diesel-only trip."""
    return calculate_liquid_fuel(
        distance_km=distance_km,
        litres=diesel_litres,
        rate_per_litre=diesel_rate_per_litre,
        total_cost=diesel_total_cost,
        fuel_label="Diesel",
    )


def calculate_mix(
    cng_kg: float,
    cng_km: Optional[float] = None,
    petrol_km: Optional[float] = None,
    total_km: Optional[float] = None,
    cng_rate_per_kg: Optional[float] = None,
    cng_total_cost: Optional[float] = None,
    petrol_litres: Optional[float] = None,
    petrol_rate_per_litre: Optional[float] = None,
    petrol_total_cost: Optional[float] = None,
    assumed_petrol_mileage: Optional[float] = 18.0,
    liquid_fuel_type: LiquidFuelType = "petrol",
) -> MixResult:
    """Calculate dual-fuel Mix trip stats without mixing petrol km into CNG mileage.

    Distance can be specified in any of these combinations:
      1) cng_km and petrol_km
      2) total_km and petrol_km (derives cng_km = total_km - petrol_km)
      3) total_km and cng_km (derives petrol_km = total_km - cng_km)

    Petrol consumption for petrol_km can be provided either via:
      - exact `petrol_litres` (or `petrol_total_cost` + `petrol_rate_per_litre`), OR
      - estimated from `assumed_petrol_mileage` (km/L) when petrol was not refilled.
    """
    if cng_km is not None and petrol_km is not None:
        d_cng = _require_positive(cng_km, "CNG distance (km)")
        d_petrol = _require_non_negative(petrol_km, "Petrol distance (km)")
        d_total = d_cng + d_petrol
    elif total_km is not None and petrol_km is not None:
        d_total = _require_positive(total_km, "Total distance (km)")
        d_petrol = _require_non_negative(petrol_km, "Petrol distance (km)")
        d_cng = d_total - d_petrol
        if d_cng <= 0:
            raise ValidationError("CNG distance (Total - Petrol) must be greater than 0.")
    elif total_km is not None and cng_km is not None:
        d_total = _require_positive(total_km, "Total distance (km)")
        d_cng = _require_positive(cng_km, "CNG distance (km)")
        d_petrol = d_total - d_cng
        if d_petrol < 0:
            raise ValidationError("CNG distance cannot exceed Total distance.")
    else:
        raise ValidationError("Provide CNG & Petrol distances, or Total distance with one fuel split.")

    qty_cng = _require_positive(cng_kg, "CNG filled (kg)")
    cng_rate, cng_cost = resolve_rate_and_cost(
        qty_cng,
        rate=cng_rate_per_kg,
        total_cost=cng_total_cost,
        qty_label="CNG filled (kg)",
        rate_label="CNG price (₹/kg)",
    )

    # Pure CNG mileage strictly divides ONLY CNG km by CNG kg.
    cng_mileage = d_cng / qty_cng
    cng_cost_per_km = cng_cost / d_cng

    # Resolve petrol side
    petrol_rate = float(petrol_rate_per_litre) if petrol_rate_per_litre is not None else 0.0
    if petrol_rate < 0:
        raise ValidationError("Petrol price (₹/L) cannot be negative.")

    petrol_is_estimated = False
    if d_petrol == 0:
        p_litres = 0.0
        p_cost = 0.0
        p_mileage = 0.0
        p_cost_per_km = 0.0
    elif petrol_litres is not None and petrol_litres > 0:
        p_litres = float(petrol_litres)
        p_rate, p_cost = resolve_rate_and_cost(
            p_litres,
            rate=petrol_rate,
            total_cost=petrol_total_cost,
            qty_label="Petrol used (L)",
            rate_label="Petrol price (₹/L)",
        )
        petrol_rate = p_rate
        p_mileage = d_petrol / p_litres
        p_cost_per_km = p_cost / d_petrol
    elif petrol_total_cost is not None and petrol_total_cost > 0 and petrol_rate > 0:
        p_cost = float(petrol_total_cost)
        p_litres = p_cost / petrol_rate
        p_mileage = d_petrol / p_litres
        p_cost_per_km = p_cost / d_petrol
    else:
        if assumed_petrol_mileage is None or assumed_petrol_mileage <= 0:
            raise ValidationError(
                "Provide exact Petrol litres used or a positive Petrol baseline mileage (km/L)."
            )
        petrol_is_estimated = True
        p_mileage = float(assumed_petrol_mileage)
        p_litres = d_petrol / p_mileage
        p_cost = p_litres * petrol_rate
        p_cost_per_km = p_cost / d_petrol

    total_cost = cng_cost + p_cost
    blended_cost_per_km = total_cost / d_total

    # Effective petrol-equivalent mileage (wallet perspective)
    petrol_equiv = None
    if petrol_rate > 0 and blended_cost_per_km > 0:
        petrol_equiv = petrol_rate / blended_cost_per_km

    # Savings vs driving the entire total_km on petrol
    pure_petrol_cost = None
    savings = None
    savings_pct = None
    comparison_mileage = p_mileage if p_mileage > 0 else (assumed_petrol_mileage or 0.0)
    if petrol_rate > 0 and comparison_mileage > 0:
        pure_petrol_cost = (d_total / comparison_mileage) * petrol_rate
        savings = pure_petrol_cost - total_cost
        if pure_petrol_cost > 0:
            savings_pct = (savings / pure_petrol_cost) * 100.0

    return MixResult(
        cng_km=round(d_cng, 2),
        petrol_km=round(d_petrol, 2),
        total_km=round(d_total, 2),
        cng_share_pct=round((d_cng / d_total) * 100.0, 1),
        petrol_share_pct=round((d_petrol / d_total) * 100.0, 1),
        cng_kg=round(qty_cng, 3),
        cng_rate_per_kg=round(cng_rate, 2),
        cng_cost=round(cng_cost, 2),
        cng_mileage_km_per_kg=round(cng_mileage, 2),
        cng_cost_per_km=round(cng_cost_per_km, 2),
        petrol_litres=round(p_litres, 3),
        petrol_rate_per_litre=round(petrol_rate, 2),
        petrol_cost=round(p_cost, 2),
        petrol_mileage_km_per_litre=round(p_mileage, 2),
        petrol_cost_per_km=round(p_cost_per_km, 2),
        petrol_is_estimated=petrol_is_estimated,
        total_cost=round(total_cost, 2),
        blended_cost_per_km=round(blended_cost_per_km, 2),
        petrol_equivalent_mileage=round(petrol_equiv, 2) if petrol_equiv is not None else None,
        pure_petrol_trip_cost=round(pure_petrol_cost, 2) if pure_petrol_cost is not None else None,
        savings_vs_pure_petrol=round(savings, 2) if savings is not None else None,
        savings_pct=round(savings_pct, 1) if savings_pct is not None else None,
        liquid_fuel_type=liquid_fuel_type,
    )
