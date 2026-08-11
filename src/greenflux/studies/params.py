"""Typed, validated parameter bags for each study type."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from greenflux.analysis.economics import CropContract, offtake_schedule

_ANOMALY_FAULT_TYPES = (
    "sensor_drift",
    "equipment_degradation",
    "ventilation_overexchange",
)


def _offtake_contracts(block: dict[str, Any]) -> tuple[CropContract, ...]:
    """Expand a declarative off-take agreement into its schedule of cumulative targets.

    A study declares the agreement the way a contract states it — a per-date quantity delivered
    every ``interval_days`` from ``first_delivery_day``, with an asymmetric penalty around a
    tolerance band — rather than enumerating one contract entry per delivery date.
    """

    n_deliveries = int(block["n_deliveries"])
    if n_deliveries <= 0:
        raise ValueError("offtake.n_deliveries must be positive")
    interval = int(block["interval_days"])
    if interval <= 0:
        raise ValueError("offtake.interval_days must be positive")
    first = int(block["first_delivery_day"])
    return offtake_schedule(
        due_periods=[first + interval * i for i in range(n_deliveries)],
        quantity_kg_m2=float(block["quantity_kg_m2"]),
        price_per_kg=float(block["price_per_kg"]),
        shortfall_penalty_per_kg=float(block["shortfall_penalty_per_kg"]),
        surplus_penalty_per_kg=float(block.get("surplus_penalty_per_kg", 0.0)),
        tolerance_fraction=float(block.get("tolerance_fraction", 0.0)),
    )


@dataclass(frozen=True)
class PlanningStudyParams:
    """Everything the stochastic-planning runner needs.

    Dynamics run at **daily** resolution over ``horizon_days`` days; committed setpoints are
    piecewise-constant over ``regime_length_days``-day regimes. ``calibration_window_days`` is
    the length of each calibration forward run (decoupled from the daily dynamics step).
    """

    horizon_days: int
    regime_length_days: int
    calibration_window_days: float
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
    n_scenarios: int
    temperature_season_sigma_c: float
    temperature_ar1_rho: float
    solar_season_sigma: float
    gas_price_mean: float
    gas_price_sigma_log: float
    seed: int
    contracts: tuple[CropContract, ...]
    n_realized_paths: int = 1
    n_physics_paths: int = 0
    calibration_windows: int = 1
    start_day_offset: int = 0
    forcing_source: str | None = None
    evaluation_forcing_source: str | None = None
    evaluation_start_day_offset: int = 0
    optimize_contract_quantity: bool = False
    cvar_alpha: float = 0.2
    cvar_weight: float = 0.0
    spot_price_sigma_log: float = 0.0
    forecast_skill_days: float = 0.0
    forecast_day1_sigma_c: float | None = None
    settlement: str = "incremental"
    objective: str = "profit"
    #: Lamp levels (W/m2) at which to MEASURE the yield response. Empty keeps the legacy linear
    #: `biomass = a * DLI` model, whose functional form the plant refutes.
    yield_response_lamp_levels: tuple[float, ...] = ()
    #: Draw the replan ensemble from the carried WeatherProcess (Phase 3) instead of
    #: sample_scenarios, so the committed plan reflects the observed season. Defaults off.
    use_weather_process: bool = False
    #: Solve the LP with affine decision rules (Plan 04-01). Defaults off.
    #:
    #: INDEPENDENT of ``use_weather_process``: the disturbance vectors are derived from whichever
    #: ensemble was drawn, so all four (sampler x planner) combinations are reachable.
    affine_rule: bool = False
    #: Restrict the affine rule to the last L regimes: regime ``r`` may react only to regimes
    #: ``max(0, r - L) <= j < r``. ``None`` means unrestricted (the full causal history).
    affine_lookback_regimes: int | None = None

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "PlanningStudyParams":
        m = dict(mapping)
        if ("contracts" in m) == ("offtake" in m):
            raise ValueError("supply exactly one of 'contracts' or 'offtake'")
        if "offtake" in m:
            contracts = _offtake_contracts(m["offtake"])
            settlement = "cumulative_offtake"
        else:
            contracts = tuple(
                CropContract(
                    quantity_kg_m2=float(c["quantity_kg_m2"]),
                    due_period=int(c["due_day"]),  # daily index within the horizon
                    price_per_kg=float(c["price_per_kg"]),
                    shortfall_penalty_per_kg=float(c["shortfall_penalty_per_kg"]),
                )
                for c in m["contracts"]
            )
            settlement = "incremental"
        params = cls(
            settlement=settlement,
            objective=str(m.get("objective", "profit")),
            yield_response_lamp_levels=tuple(
                float(x) for x in m.get("yield_response_lamp_levels", ())
            ),
            use_weather_process=bool(m.get("use_weather_process", False)),
            affine_rule=bool(m.get("affine_rule", False)),
            affine_lookback_regimes=(
                int(m["affine_lookback_regimes"])
                if m.get("affine_lookback_regimes") is not None
                else None
            ),
            horizon_days=int(m["horizon_days"]),
            regime_length_days=int(m["regime_length_days"]),
            calibration_window_days=float(m["calibration_window_days"]),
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
            n_scenarios=int(m["n_scenarios"]),
            temperature_season_sigma_c=float(m["temperature_season_sigma_c"]),
            temperature_ar1_rho=float(m["temperature_ar1_rho"]),
            solar_season_sigma=float(m["solar_season_sigma"]),
            gas_price_mean=float(m["gas_price_mean"]),
            gas_price_sigma_log=float(m["gas_price_sigma_log"]),
            seed=int(m["seed"]),
            contracts=contracts,
            n_realized_paths=int(m.get("n_realized_paths", 1)),
            n_physics_paths=int(m.get("n_physics_paths", 0)),
            calibration_windows=int(m.get("calibration_windows", 1)),
            start_day_offset=int(m.get("start_day_offset", 0)),
            forcing_source=m.get("forcing_source"),
            evaluation_forcing_source=m.get("evaluation_forcing_source"),
            evaluation_start_day_offset=int(m.get("evaluation_start_day_offset", 0)),
            optimize_contract_quantity=bool(m.get("optimize_contract_quantity", False)),
            cvar_alpha=float(m.get("cvar_alpha", 0.2)),
            cvar_weight=float(m.get("cvar_weight", 0.0)),
            spot_price_sigma_log=float(m.get("spot_price_sigma_log", 0.0)),
            forecast_skill_days=float(m.get("forecast_skill_days", 0.0)),
            forecast_day1_sigma_c=(
                float(m["forecast_day1_sigma_c"]) if m.get("forecast_day1_sigma_c") is not None else None
            ),
        )
        params.validate()
        return params

    def validate(self) -> None:
        if self.horizon_days <= 0:
            raise ValueError("horizon_days must be positive")
        if self.regime_length_days <= 0:
            raise ValueError("regime_length_days must be positive")
        if self.min_temperature_c >= self.max_temperature_c:
            raise ValueError("min_temperature_c must be below max_temperature_c")
        if len(self.calibration_setpoints_c) != len(self.calibration_light_w_m2):
            raise ValueError(
                "calibration_setpoints_c and calibration_light_w_m2 must match length"
            )
        if not self.calibration_setpoints_c:
            raise ValueError("need at least one calibration run")
        if self.n_scenarios <= 0:
            raise ValueError("n_scenarios must be positive")
        if self.n_realized_paths <= 0:
            raise ValueError("n_realized_paths must be positive")
        if self.start_day_offset < 0 or self.evaluation_start_day_offset < 0:
            raise ValueError("day offsets must be non-negative")
        if self.calibration_windows < 1:
            raise ValueError("calibration_windows must be at least 1")
        if not (0.0 < self.cvar_alpha <= 1.0):
            raise ValueError("cvar_alpha must be in (0, 1]")
        if not (0.0 <= self.cvar_weight <= 1.0):
            raise ValueError("cvar_weight must be in [0, 1]")
        if self.n_physics_paths < 0:
            raise ValueError("n_physics_paths must be non-negative")
        if self.n_physics_paths > self.n_realized_paths:
            raise ValueError("n_physics_paths cannot exceed n_realized_paths")
        if self.affine_lookback_regimes is not None and self.affine_lookback_regimes <= 0:
            raise ValueError(
                "affine_lookback_regimes must be a positive integer or null (unrestricted)"
            )
        if not (0.0 <= self.temperature_ar1_rho < 1.0):
            raise ValueError("temperature_ar1_rho must be in [0, 1)")
        if not self.contracts:
            raise ValueError("at least one contract is required")
        for contract in self.contracts:
            if not (1 <= contract.due_period <= self.horizon_days):
                raise ValueError("contract due_day must be within [1, horizon_days]")
        if self.settlement == "cumulative_offtake":
            # the closed loop reads the cumulative position off a weekly ledger, so every
            # delivery date must land on a regime boundary
            for contract in self.contracts:
                if contract.due_period % self.regime_length_days != 0:
                    raise ValueError(
                        f"delivery day {contract.due_period} is not a multiple of "
                        f"regime_length_days ({self.regime_length_days})"
                    )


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
