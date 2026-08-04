"""Result, parameter and sample types for the GreenLight validation path.

Extracted from greenlight_validation.py, which had grown to 2702 lines across four
responsibilities. These types are imported by the replay, calibration, metrics and reporting
modules, and re-exported by greenlight_validation so the 103 files that import from there keep
working unchanged.

The functions that derive one result type from another (residual attribution, the residual
summary and the inferred humidity-control schedule) live here with the types they build rather
than in greenlight_metrics: the result classes expose them as methods, so putting them the other
side of the boundary would make greenlight_types and greenlight_metrics import each other.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from math import sqrt
from pathlib import Path
from statistics import mean

from greenflux.analysis.greenlight_metrics import (
    _regime_objective_score,
    _residual_objective_score,
    greenlight_dynamic_metrics,
    greenlight_regime_metrics,
)
from greenflux.analysis.metrics import DynamicRegressionMetrics, RegressionMetrics
from greenflux.components.air import GreenhouseAirParameters
from greenflux.constants import DEFAULT_LATENT_HUMIDITY_CAPACITY_KG_M2_S, co2_ppm_to_mg_m3
from greenflux.projects.schema import GreenhouseProject


@dataclass(frozen=True)
class GreenLightSimulationSample:
    time_s: float
    measured_air_temperature_c: float
    simulated_air_temperature_c: float
    measured_relative_humidity_percent: float
    simulated_relative_humidity_percent: float
    measured_vapour_pressure_pa: float
    simulated_vapour_pressure_pa: float
    measured_co2_ppm: float
    simulated_co2_ppm: float
    roof_opening: float
    screen_closure: float
    lighting_power_w_m2: float
    heating_power_w_m2: float
    measured_co2_injection_signal: float
    co2_injection_mg_m2_s: float
    vapour_condensation_kg_m2_s: float
    simulated_global_co2_ppm: float = 0.0
    crop_lai: float = 0.0
    crop_buffer_g_m2: float = 0.0
    crop_leaf_g_m2: float = 0.0
    crop_stem_g_m2: float = 0.0
    crop_fruit_g_m2: float = 0.0
    crop_harvested_g_m2: float = 0.0
    crop_transpiration_kg_m2_s: float = 0.0
    crop_co2_exchange_mg_m2_s: float = 0.0
    dehumidifier_control: float = 0.0
    fogging_control: float = 0.0
    dehumidifier_vapour_removed_kg_m2_s: float = 0.0
    fogging_vapour_added_kg_m2_s: float = 0.0

    @property
    def balance_co2_ppm(self) -> float:
        return self.simulated_global_co2_ppm or self.simulated_co2_ppm


@dataclass(frozen=True)
class GreenLightResidualAttributionSample:
    """Equivalent hidden forcing inferred from consecutive replay increments."""

    time_s: float
    dt_s: float
    temperature_increment_error_c: float
    vapour_pressure_increment_error_pa: float
    co2_increment_error_ppm: float
    inferred_heat_correction_w_m2: float
    inferred_vapour_source_kg_m2_s: float
    inferred_vapour_sink_kg_m2_s: float
    inferred_co2_source_mg_m2_s: float
    inferred_co2_sink_mg_m2_s: float
    roof_opening: float
    screen_closure: float
    lighting_power_w_m2: float
    heating_power_w_m2: float
    crop_transpiration_kg_m2_s: float
    crop_co2_exchange_mg_m2_s: float


@dataclass(frozen=True)
class GreenLightHumidityControlInferenceSample:
    """Equivalent humidity-control action inferred from vapour residuals."""

    time_s: float
    dt_s: float
    inferred_dehumidification_kg_m2_s: float
    inferred_fogging_kg_m2_s: float
    dehumidifier_control: float
    fogging_control: float
    unexplained_vapour_source_kg_m2_s: float
    unexplained_vapour_sink_kg_m2_s: float
    roof_opening: float
    screen_closure: float
    lighting_power_w_m2: float
    heating_power_w_m2: float
    crop_transpiration_kg_m2_s: float


@dataclass(frozen=True)
class GreenLightHumidityControlCommand:
    """External humidity-control command applied during a replay step."""

    time_s: float
    dehumidifier_control: float = 0.0
    fogging_control: float = 0.0

    def __post_init__(self) -> None:
        if self.time_s < 0.0:
            raise ValueError("time_s must be non-negative")
        if not 0.0 <= self.dehumidifier_control <= 1.0:
            raise ValueError("dehumidifier_control must be in [0, 1]")
        if not 0.0 <= self.fogging_control <= 1.0:
            raise ValueError("fogging_control must be in [0, 1]")


@dataclass(frozen=True)
class GreenLightResidualStats:
    count: int
    mean: float
    mean_abs: float
    rms: float
    minimum: float
    maximum: float

    @classmethod
    def from_series(cls, values: tuple[float, ...]) -> "GreenLightResidualStats":
        if not values:
            return cls(count=0, mean=0.0, mean_abs=0.0, rms=0.0, minimum=0.0, maximum=0.0)
        return cls(
            count=len(values),
            mean=mean(values),
            mean_abs=mean(abs(value) for value in values),
            rms=sqrt(mean(value * value for value in values)),
            minimum=min(values),
            maximum=max(values),
        )


@dataclass(frozen=True)
class GreenLightResidualSummary:
    sample_count: int
    heat_correction_w_m2: GreenLightResidualStats
    vapour_source_kg_m2_s: GreenLightResidualStats
    co2_source_mg_m2_s: GreenLightResidualStats

    def as_dict(self) -> dict[str, object]:
        return {
            "sample_count": self.sample_count,
            "heat_correction_w_m2": self.heat_correction_w_m2.__dict__,
            "vapour_source_kg_m2_s": self.vapour_source_kg_m2_s.__dict__,
            "co2_source_mg_m2_s": self.co2_source_mg_m2_s.__dict__,
        }


@dataclass(frozen=True)
class GreenLightValidationResult:
    project: GreenhouseProject
    installation: str
    pipe_heat_transfer_multiplier: float
    effective_envelope_u_w_m2_k: float
    ventilation_opening_scale: float
    vent_area_multiplier: float
    vent_discharge_coefficient: float
    vent_flow_resistance_coefficient: float
    co2_capacity_multiplier: float
    co2_ventilation_loss_multiplier: float
    co2_injection_timing_blend: float
    co2_pulse_gain: float
    co2_pulse_time_constant_s: float
    co2_local_volume_fraction: float
    co2_local_exchange_rate_s: float
    co2_local_injection_capture_fraction: float
    co2_sensor_global_weight: float
    dynamic_condensation_enabled: bool
    cover_condensation_area_fraction: float
    cover_condensation_air_temperature_weight: float
    cover_condensation_time_constant_s: float
    cover_condensation_heat_exchange_base_w_m2_k: float
    cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s: float
    co2_injection_duty_factor: float
    condensation_multiplier: float
    samples: tuple[GreenLightSimulationSample, ...]
    metrics: dict[str, RegressionMetrics]
    # IVP-path diagnostics (empty/zero on the explicit fixed-step path). Per-interval
    # solve_ivp statuses (status == -1 means a solver step failed, SC-2) and the
    # accumulated non-negativity clip-event counts from each interval's unpack_*
    # accumulator (D-03/D-04; the moisture-buffer count comes from Plan 04-02).
    ivp_solve_statuses: tuple[int, ...] = ()
    ivp_vapour_pressure_clipping_event_count: int = 0
    ivp_co2_clipping_event_count: int = 0
    ivp_local_co2_clipping_event_count: int = 0
    ivp_moisture_buffer_clipping_event_count: int = 0
    # Explicit fixed-step supersaturation clip magnitude summed over the replay (Pa);
    # 0 on the IVP path (smooth saturation-relaxation sink, no hard clip). Reported
    # *_clipping_* diagnostic for the CAL-03 condensation-ringing audit (Plan 05-04).
    explicit_vapour_pressure_supersaturation_clipping_total_pa: float = 0.0

    def assessment(self) -> str:
        temp = self.metrics["air_temperature_c"].rmse
        rh = self.metrics["relative_humidity_percent"].rmse
        vapour = self.metrics["vapour_pressure_pa"].rmse
        co2 = self.metrics["co2_ppm"].rmse
        if temp <= 2.0 and rh <= 8.0 and vapour <= 300.0 and co2 <= 180.0:
            return "close"
        if temp <= 5.0 and rh <= 20.0 and vapour <= 500.0 and co2 <= 350.0:
            return "usable but needs calibration"
        return "not close enough yet"

    def regime_metrics(self, *, min_samples: int = 2) -> dict[str, dict[str, RegressionMetrics]]:
        """Return validation metrics split by physical operating regime."""

        return greenlight_regime_metrics(self.samples, min_samples=min_samples)

    def dynamic_metrics(self, *, window_s: float | None = 86400.0) -> dict[str, DynamicRegressionMetrics]:
        """Return layered dynamic validation metrics for each climate state."""

        return greenlight_dynamic_metrics(self.samples, window_s=window_s)

    def residual_attribution(self) -> tuple[GreenLightResidualAttributionSample, ...]:
        """Return equivalent hidden heat, vapour and CO2 sources by replay step."""

        return greenlight_residual_attribution(self)

    def residual_summary(self) -> GreenLightResidualSummary:
        """Return aggregate hidden-source diagnostics for the replay."""

        return greenlight_residual_summary(self.residual_attribution())

    def humidity_control_inference(
        self,
        *,
        dehumidifier_capacity_kg_m2_s: float = DEFAULT_LATENT_HUMIDITY_CAPACITY_KG_M2_S,
        fogging_capacity_kg_m2_s: float = DEFAULT_LATENT_HUMIDITY_CAPACITY_KG_M2_S,
        deadband_kg_m2_s: float = 2.5e-7,
    ) -> tuple[GreenLightHumidityControlInferenceSample, ...]:
        """Return equivalent hidden dehumidifier/fogging action from vapour residuals."""

        return infer_greenlight_humidity_control_schedule(
            self.residual_attribution(),
            dehumidifier_capacity_kg_m2_s=dehumidifier_capacity_kg_m2_s,
            fogging_capacity_kg_m2_s=fogging_capacity_kg_m2_s,
            deadband_kg_m2_s=deadband_kg_m2_s,
        )


@dataclass(frozen=True)
class GreenLightFidelityTargets:
    """Benchmark targets for GreenLight-style post-calibration validation."""

    temperature_rmse_c: float = 2.0
    relative_humidity_rmse_percent: float = 8.0
    vapour_pressure_rmse_pa: float = 250.0
    co2_rmse_ppm: float = 150.0

    def passed(self, metrics: dict[str, RegressionMetrics]) -> bool:
        return (
            metrics["air_temperature_c"].rmse <= self.temperature_rmse_c
            and metrics["relative_humidity_percent"].rmse <= self.relative_humidity_rmse_percent
            and metrics["vapour_pressure_pa"].rmse <= self.vapour_pressure_rmse_pa
            and metrics["co2_ppm"].rmse <= self.co2_rmse_ppm
        )


@dataclass(frozen=True)
class GreenLightCalibrationParameters:
    pipe_heat_transfer_multiplier: float
    effective_envelope_u_w_m2_k: float
    ventilation_opening_scale: float
    co2_injection_duty_factor: float
    condensation_multiplier: float
    vent_area_multiplier: float = 1.0
    vent_discharge_coefficient: float = 0.75
    vent_flow_resistance_coefficient: float = 0.0
    # Boulard-Baille wind-pressure coefficient (driving = buoyancy + coef*wind^2).
    # 0.09 reproduces the fixed default; calibratable so the wind-driven venting is
    # tuned rather than left at the stale guess. See the structural model review (internal).
    wind_pressure_coefficient: float = 0.09
    co2_capacity_multiplier: float = 1.0
    co2_ventilation_loss_multiplier: float = 1.0
    co2_injection_timing_blend: float = 0.0
    co2_pulse_gain: float = 0.0
    co2_pulse_time_constant_s: float = 300.0
    co2_local_volume_fraction: float = 1.0
    co2_local_exchange_rate_s: float = 0.0
    co2_local_injection_capture_fraction: float = 0.0
    co2_sensor_global_weight: float = 1.0
    dynamic_condensation_enabled: bool = False
    cover_condensation_area_fraction: float = 1.0
    cover_condensation_air_temperature_weight: float = 0.35
    cover_condensation_time_constant_s: float = 1800.0
    cover_condensation_heat_exchange_base_w_m2_k: float = 2.8
    cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s: float = 1.2
    # Credits the thermal screen's insulation in the lumped envelope loss
    # (U_eff = U*(1 - factor*screen_closure)); 0.0 = today's screen-independent
    # loss. See the heat-balance milestone notes (internal) (mechanism #3).
    envelope_screen_insulation_factor: float = 0.0


@dataclass(frozen=True)
class GreenLightCalibrationSplitResult:
    installation: str
    parameters: GreenLightCalibrationParameters
    train: GreenLightValidationResult
    validation: GreenLightValidationResult


@dataclass(frozen=True)
class GreenLightCalibrationObjective:
    temperature_weight: float = 1.0
    humidity_weight: float = 1.0
    vapour_pressure_weight: float = 0.0
    co2_weight: float = 1.0
    heat_residual_weight: float = 0.0
    vapour_residual_weight: float = 0.0
    co2_residual_weight: float = 0.0
    temperature_scale_c: float = 5.0
    humidity_scale_percent: float = 20.0
    vapour_pressure_scale_pa: float = 500.0
    co2_scale_ppm: float = 350.0
    heat_residual_scale_w_m2: float = 10.0
    vapour_residual_scale_kg_m2_s: float = 3.0e-6
    co2_residual_scale_mg_m2_s: float = 0.75
    regime_weight: float = 0.0

    def __post_init__(self) -> None:
        scales = (
            ("temperature_scale_c", self.temperature_scale_c),
            ("humidity_scale_percent", self.humidity_scale_percent),
            ("vapour_pressure_scale_pa", self.vapour_pressure_scale_pa),
            ("co2_scale_ppm", self.co2_scale_ppm),
            ("heat_residual_scale_w_m2", self.heat_residual_scale_w_m2),
            ("vapour_residual_scale_kg_m2_s", self.vapour_residual_scale_kg_m2_s),
            ("co2_residual_scale_mg_m2_s", self.co2_residual_scale_mg_m2_s),
        )
        for name, value in scales:
            if value <= 0.0:
                raise ValueError(f"{name} must be positive")

    def score(self, result: GreenLightValidationResult) -> float:
        metrics = result.metrics
        global_score = (
            self.temperature_weight * metrics["air_temperature_c"].rmse / self.temperature_scale_c
            + self.humidity_weight * metrics["relative_humidity_percent"].rmse / self.humidity_scale_percent
            + self.vapour_pressure_weight * metrics["vapour_pressure_pa"].rmse / self.vapour_pressure_scale_pa
            + self.co2_weight * metrics["co2_ppm"].rmse / self.co2_scale_ppm
        )
        residual_score = _residual_objective_score(result.residual_summary(), self)
        regime_score = self.regime_weight * _regime_objective_score(result.regime_metrics(), self) if self.regime_weight > 0.0 else 0.0
        return global_score + residual_score + regime_score


@dataclass(frozen=True)
class GreenLightReplayCalibrationResult:
    installation: str
    parameters: GreenLightCalibrationParameters
    objective: GreenLightCalibrationObjective
    score: float
    valid_record_count: int
    dropped_record_count: int
    validation: GreenLightValidationResult
    score_history: tuple[tuple[str, float, GreenLightCalibrationParameters], ...] = ()
    optimizer_backend: str | None = None
    optimizer_message: str | None = None
    optimizer_evaluations: int = 0


@dataclass(frozen=True)
class GreenLightIVPDriftCheck:
    """OOS mean-RMSE comparison of the explicit vs IVP replay arms (CAL-02)."""

    explicit_oos_rmse: dict[str, float]
    ivp_oos_rmse: dict[str, float]
    ratio: dict[str, float]
    within_115pct: bool


def greenlight_residual_attribution(result: GreenLightValidationResult) -> tuple[GreenLightResidualAttributionSample, ...]:
    """Infer hidden balance corrections from measured/simulated increments."""

    if len(result.samples) < 2:
        return ()
    parameters = result.project.to_greenhouse_unit_parameters()
    air_capacity_j_k = GreenhouseAirParameters(
        floor_area_m2=parameters.floor_area_m2,
        height_m=parameters.height_m,
    ).heat_capacity_j_k
    residuals: list[GreenLightResidualAttributionSample] = []
    for previous, current in zip(result.samples[:-1], result.samples[1:], strict=True):
        dt_s = current.time_s - previous.time_s
        if dt_s <= 0.0:
            continue
        measured_temperature_increment = current.measured_air_temperature_c - previous.measured_air_temperature_c
        simulated_temperature_increment = current.simulated_air_temperature_c - previous.simulated_air_temperature_c
        temperature_increment_error = measured_temperature_increment - simulated_temperature_increment
        measured_vapour_increment = current.measured_vapour_pressure_pa - previous.measured_vapour_pressure_pa
        simulated_vapour_increment = current.simulated_vapour_pressure_pa - previous.simulated_vapour_pressure_pa
        vapour_increment_error = measured_vapour_increment - simulated_vapour_increment
        measured_co2_increment = current.measured_co2_ppm - previous.measured_co2_ppm
        simulated_co2_increment = current.balance_co2_ppm - previous.balance_co2_ppm
        co2_increment_error = measured_co2_increment - simulated_co2_increment
        vapour_source_kg_m2_s = vapour_increment_error / dt_s / parameters.vapour_capacity_pa_s_kg
        co2_source_mg_m2_s = co2_ppm_to_mg_m3(co2_increment_error) * parameters.co2_capacity_m / dt_s
        residuals.append(
            GreenLightResidualAttributionSample(
                time_s=current.time_s,
                dt_s=dt_s,
                temperature_increment_error_c=temperature_increment_error,
                vapour_pressure_increment_error_pa=vapour_increment_error,
                co2_increment_error_ppm=co2_increment_error,
                inferred_heat_correction_w_m2=temperature_increment_error * air_capacity_j_k / dt_s / parameters.floor_area_m2,
                inferred_vapour_source_kg_m2_s=vapour_source_kg_m2_s,
                inferred_vapour_sink_kg_m2_s=max(0.0, -vapour_source_kg_m2_s),
                inferred_co2_source_mg_m2_s=co2_source_mg_m2_s,
                inferred_co2_sink_mg_m2_s=max(0.0, -co2_source_mg_m2_s),
                roof_opening=current.roof_opening,
                screen_closure=current.screen_closure,
                lighting_power_w_m2=current.lighting_power_w_m2,
                heating_power_w_m2=current.heating_power_w_m2,
                crop_transpiration_kg_m2_s=current.crop_transpiration_kg_m2_s,
                crop_co2_exchange_mg_m2_s=current.crop_co2_exchange_mg_m2_s,
            )
        )
    return tuple(residuals)


def greenlight_residual_summary(
    residuals: tuple[GreenLightResidualAttributionSample, ...] | list[GreenLightResidualAttributionSample],
) -> GreenLightResidualSummary:
    """Summarize hidden forcing residuals for one GreenLight validation."""

    return GreenLightResidualSummary(
        sample_count=len(residuals),
        heat_correction_w_m2=GreenLightResidualStats.from_series(
            tuple(residual.inferred_heat_correction_w_m2 for residual in residuals)
        ),
        vapour_source_kg_m2_s=GreenLightResidualStats.from_series(
            tuple(residual.inferred_vapour_source_kg_m2_s for residual in residuals)
        ),
        co2_source_mg_m2_s=GreenLightResidualStats.from_series(
            tuple(residual.inferred_co2_source_mg_m2_s for residual in residuals)
        ),
    )


def infer_greenlight_humidity_control_schedule(
    residuals: tuple[GreenLightResidualAttributionSample, ...] | list[GreenLightResidualAttributionSample],
    *,
    dehumidifier_capacity_kg_m2_s: float = 5.0e-6,
    fogging_capacity_kg_m2_s: float = 5.0e-6,
    deadband_kg_m2_s: float = 2.5e-7,
) -> tuple[GreenLightHumidityControlInferenceSample, ...]:
    """Convert vapour residuals into equivalent dehumidifier/fogging controls.

    Negative vapour residuals mean the model needed an extra sink, so they are
    mapped to dehumidification. Positive residuals mean the model needed an
    extra source, so they are mapped to fogging/misting.
    """

    if dehumidifier_capacity_kg_m2_s <= 0.0:
        raise ValueError("dehumidifier_capacity_kg_m2_s must be positive")
    if fogging_capacity_kg_m2_s <= 0.0:
        raise ValueError("fogging_capacity_kg_m2_s must be positive")
    if deadband_kg_m2_s < 0.0:
        raise ValueError("deadband_kg_m2_s must be non-negative")

    schedule: list[GreenLightHumidityControlInferenceSample] = []
    for residual in residuals:
        vapour_source = residual.inferred_vapour_source_kg_m2_s
        missing_sink = max(0.0, -vapour_source - deadband_kg_m2_s)
        missing_source = max(0.0, vapour_source - deadband_kg_m2_s)
        dehumidification = min(missing_sink, dehumidifier_capacity_kg_m2_s)
        fogging = min(missing_source, fogging_capacity_kg_m2_s)
        schedule.append(
            GreenLightHumidityControlInferenceSample(
                time_s=residual.time_s,
                dt_s=residual.dt_s,
                inferred_dehumidification_kg_m2_s=dehumidification,
                inferred_fogging_kg_m2_s=fogging,
                dehumidifier_control=dehumidification / dehumidifier_capacity_kg_m2_s,
                fogging_control=fogging / fogging_capacity_kg_m2_s,
                unexplained_vapour_source_kg_m2_s=max(0.0, missing_source - fogging),
                unexplained_vapour_sink_kg_m2_s=max(0.0, missing_sink - dehumidification),
                roof_opening=residual.roof_opening,
                screen_closure=residual.screen_closure,
                lighting_power_w_m2=residual.lighting_power_w_m2,
                heating_power_w_m2=residual.heating_power_w_m2,
                crop_transpiration_kg_m2_s=residual.crop_transpiration_kg_m2_s,
            )
        )
    return tuple(schedule)


def load_greenlight_humidity_control_schedule(path: str | Path) -> tuple[GreenLightHumidityControlCommand, ...]:
    """Load dehumidifier/fogging controls from a validation inference CSV."""

    commands: list[GreenLightHumidityControlCommand] = []
    with Path(path).open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"time_s", "dehumidifier_control", "fogging_control"}
        missing = required.difference(reader.fieldnames or ())
        if missing:
            raise ValueError(f"humidity control schedule is missing columns: {', '.join(sorted(missing))}")
        for row in reader:
            commands.append(
                GreenLightHumidityControlCommand(
                    time_s=float(row["time_s"]),
                    dehumidifier_control=float(row["dehumidifier_control"]),
                    fogging_control=float(row["fogging_control"]),
                )
            )
    _humidity_controls_by_time(tuple(commands))
    return tuple(commands)


def _defined(*values: float | None) -> tuple[float, ...]:
    return tuple(value for value in values if value is not None)


def _humidity_controls_by_time(
    schedule: tuple[GreenLightHumidityControlCommand, ...],
) -> dict[float, GreenLightHumidityControlCommand]:
    by_time: dict[float, GreenLightHumidityControlCommand] = {}
    for command in schedule:
        if command.time_s in by_time:
            raise ValueError(f"duplicate humidity control command at time_s={command.time_s:g}")
        by_time[command.time_s] = command
    return by_time


def _required(value: float | None, name: str) -> float:
    if value is None:
        raise ValueError(f"record is missing {name}")
    return value


def _fraction(value: float) -> float:
    return max(0.0, min(1.0, value))
