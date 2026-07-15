"""Typed, validated parameter bags for each study type."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from greenflux.analysis.economics import CropContract

_ANOMALY_FAULT_TYPES = (
    "sensor_drift",
    "equipment_degradation",
    "ventilation_overexchange",
)


@dataclass(frozen=True)
class PlanningStudyParams:
    """Everything the stochastic-planning runner needs (was hardcoded in the example)."""

    n_periods: int
    period_days: float
    base_temperature_c: float
    boiler_efficiency: float
    rated_heat_w_m2: float
    calibration_dt_s: float
    calibration_setpoints_c: tuple[float, ...]
    calibration_light_w_m2: tuple[float, ...]
    min_temperature_c: float
    max_temperature_c: float
    max_light_w_m2: float
    light_w_to_mol_m2_day: float
    max_co2_ppm: float
    electricity_price_per_kwh: float
    co2_price_per_kg: float
    spot_price_per_kg: float
    light_kwh_per_w: float
    co2_kg_per_ppm: float
    cdd_required: float
    temperature_offsets_c: tuple[float, ...]
    solar_scales: tuple[float, ...]
    gas_prices_per_kwh: tuple[float, ...]
    seed: int
    contracts: tuple[CropContract, ...]

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "PlanningStudyParams":
        m = dict(mapping)
        contracts = tuple(
            CropContract(
                quantity_kg_m2=float(c["quantity_kg_m2"]),
                due_period=int(c["due_period"]),
                price_per_kg=float(c["price_per_kg"]),
                shortfall_penalty_per_kg=float(c["shortfall_penalty_per_kg"]),
            )
            for c in m["contracts"]
        )
        params = cls(
            n_periods=int(m["n_periods"]),
            period_days=float(m["period_days"]),
            base_temperature_c=float(m["base_temperature_c"]),
            boiler_efficiency=float(m["boiler_efficiency"]),
            rated_heat_w_m2=float(m["rated_heat_w_m2"]),
            calibration_dt_s=float(m["calibration_dt_s"]),
            calibration_setpoints_c=tuple(float(x) for x in m["calibration_setpoints_c"]),
            calibration_light_w_m2=tuple(float(x) for x in m["calibration_light_w_m2"]),
            min_temperature_c=float(m["min_temperature_c"]),
            max_temperature_c=float(m["max_temperature_c"]),
            max_light_w_m2=float(m["max_light_w_m2"]),
            light_w_to_mol_m2_day=float(m["light_w_to_mol_m2_day"]),
            max_co2_ppm=float(m["max_co2_ppm"]),
            electricity_price_per_kwh=float(m["electricity_price_per_kwh"]),
            co2_price_per_kg=float(m["co2_price_per_kg"]),
            spot_price_per_kg=float(m["spot_price_per_kg"]),
            light_kwh_per_w=float(m["light_kwh_per_w"]),
            co2_kg_per_ppm=float(m["co2_kg_per_ppm"]),
            cdd_required=float(m["cdd_required"]),
            temperature_offsets_c=tuple(float(x) for x in m["temperature_offsets_c"]),
            solar_scales=tuple(float(x) for x in m["solar_scales"]),
            gas_prices_per_kwh=tuple(float(x) for x in m["gas_prices_per_kwh"]),
            seed=int(m["seed"]),
            contracts=contracts,
        )
        params.validate()
        return params

    def validate(self) -> None:
        if self.n_periods <= 0:
            raise ValueError("n_periods must be positive")
        if self.min_temperature_c >= self.max_temperature_c:
            raise ValueError("min_temperature_c must be below max_temperature_c")
        if len(self.calibration_setpoints_c) != len(self.calibration_light_w_m2):
            raise ValueError(
                "calibration_setpoints_c and calibration_light_w_m2 must match length"
            )
        if not self.calibration_setpoints_c:
            raise ValueError("need at least one calibration run")
        if not (self.temperature_offsets_c and self.solar_scales and self.gas_prices_per_kwh):
            raise ValueError("scenario grid axes must be non-empty")
        if not self.contracts:
            raise ValueError("at least one contract is required")


@dataclass(frozen=True)
class AnomalyFault:
    """One entry from the study's fault list (kept as a raw typed record)."""

    type: str
    fields: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AnomalyStudyParams:
    """Everything the anomaly-detection runner needs."""

    window_start_day: int
    window_days: float
    dt_s: float
    rated_heat_w_m2: float
    setpoint_c: float
    cusum_slack: float
    cusum_threshold: float
    faults: tuple[AnomalyFault, ...]

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "AnomalyStudyParams":
        m = dict(mapping)
        faults = tuple(
            AnomalyFault(type=f["type"], fields={k: v for k, v in f.items() if k != "type"})
            for f in m["faults"]
        )
        params = cls(
            window_start_day=int(m["window_start_day"]),
            window_days=float(m["window_days"]),
            dt_s=float(m["dt_s"]),
            rated_heat_w_m2=float(m["rated_heat_w_m2"]),
            setpoint_c=float(m["setpoint_c"]),
            cusum_slack=float(m["cusum_slack"]),
            cusum_threshold=float(m["cusum_threshold"]),
            faults=faults,
        )
        params.validate()
        return params

    def validate(self) -> None:
        if self.window_days <= 0 or self.dt_s <= 0:
            raise ValueError("window_days and dt_s must be positive")
        for fault in self.faults:
            if fault.type not in _ANOMALY_FAULT_TYPES:
                raise ValueError(f"unknown fault type '{fault.type}'")
