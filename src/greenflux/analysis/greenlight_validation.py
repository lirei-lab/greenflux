"""Validate the greenhouse unit model against the GreenLight LED/HPS dataset."""

from __future__ import annotations

import csv
import json
import os
from dataclasses import dataclass, replace
from math import radians, sqrt
from pathlib import Path
from statistics import mean

from greenflux.analysis.metrics import DynamicRegressionMetrics, RegressionMetrics
from greenflux.analysis.optimization import BoundedOptimizationOptions, BoundedParameter, minimize_bounded_parameters
from greenflux.components.air import GreenhouseAirParameters
from greenflux.equations.psychrometrics import (
    relative_humidity_from_vapour_pressure,
    saturated_vapour_pressure,
    water_vapour_pressure,
)
from greenflux.equipment.co2 import CO2DosingMemory
from greenflux.equipment.heating import PipeHeatingNetwork
from greenflux.flows.mass_transfer import vapour_condensation_flow
from greenflux.io.calibration_data import CalibrationClimateRecord
from greenflux.projects.builder import build_greenhouse_unit, initial_greenhouse_unit_state
from greenflux.projects.schema import (
    CO2SourceDefinition,
    CropDefinition,
    EquipmentDefinition,
    GreenhouseGeometryDefinition,
    GreenhouseProject,
    LightingDefinition,
    ScreenDefinition,
    SimulationCaseDefinition,
    SiteDefinition,
    VentilationDefinition,
)
from greenflux.systems.greenhouse_unit import GreenhouseUnitFluxes, GreenhouseUnitInputs, GreenhouseUnitState


GREENLIGHT_FLOOR_AREA_M2 = 144.0
GREENLIGHT_CO2_CAPACITY_MG_M2_S = 720.0 / GREENLIGHT_FLOOR_AREA_M2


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
    crop_lai: float = 0.0
    crop_buffer_g_m2: float = 0.0
    crop_leaf_g_m2: float = 0.0
    crop_stem_g_m2: float = 0.0
    crop_fruit_g_m2: float = 0.0
    crop_harvested_g_m2: float = 0.0
    crop_transpiration_kg_m2_s: float = 0.0
    crop_co2_exchange_mg_m2_s: float = 0.0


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
    co2_injection_duty_factor: float
    condensation_multiplier: float
    samples: tuple[GreenLightSimulationSample, ...]
    metrics: dict[str, RegressionMetrics]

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
    co2_capacity_multiplier: float = 1.0
    co2_ventilation_loss_multiplier: float = 1.0
    co2_injection_timing_blend: float = 0.0
    co2_pulse_gain: float = 0.0
    co2_pulse_time_constant_s: float = 300.0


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


def build_greenlight_project(installation: str = "HPS") -> GreenhouseProject:
    installation_key = installation.upper()
    if installation_key == "HPS":
        lighting = LightingDefinition(
            fixture_type="hps",
            installed_power_w_m2=110.0,
            par_efficiency_umol_j=1.8,
            heat_fraction=0.70,
        )
    elif installation_key == "LED":
        lighting = LightingDefinition(
            fixture_type="led",
            installed_power_w_m2=116.0,
            par_efficiency_umol_j=1.6,
            heat_fraction=0.45,
        )
    else:
        raise ValueError("installation must be HPS or LED")

    return GreenhouseProject(
        project_id=f"greenlight_{installation_key.lower()}_bleiswijk",
        name=f"GreenLight {installation_key} Bleiswijk compartment",
        site=SiteDefinition(
            name="WUR Bleiswijk",
            latitude_deg=52.03,
            longitude_deg=4.53,
            timezone="Europe/Amsterdam",
            weather_source="greenlight_led_hps",
        ),
        geometry=GreenhouseGeometryDefinition(
            floor_area_m2=GREENLIGHT_FLOOR_AREA_M2,
            gutter_height_m=5.7,
            roof_height_m=6.7,
            zone_count=1,
            cover_slope_rad=radians(23.0),
            span_count=2,
        ),
        equipment=EquipmentDefinition(
            lighting=lighting,
            screens=(
                ScreenDefinition(name="thermal_screen", screen_type="thermal"),
                ScreenDefinition(name="blackout_screen", screen_type="blackout"),
            ),
            ventilation=VentilationDefinition(roof_to_floor_area_ratio=0.12),
            co2=CO2SourceDefinition(source_type="tank", capacity_mg_m2_s=GREENLIGHT_CO2_CAPACITY_MG_M2_S, purity=1.0),
        ),
        crop=CropDefinition(crop_type="tomato", cultivar="Sunstream"),
        simulations=(
            SimulationCaseDefinition(
                name="measured_open_loop",
                stop_s=86400.0,
                dt_s=300.0,
                model="greenhouse_unit",
                forcing_source=f"greenlight:{installation_key}",
            ),
        ),
        metadata={
            "source": "GreenLight LED/HPS 2009-2010 dataset",
            "trial": "Bleiswijk tomato Sunstream",
        },
    )


def simulate_greenlight_open_loop(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    installation: str = "HPS",
    project: GreenhouseProject | None = None,
    pipe_heat_transfer_multiplier: float = 1.0,
    effective_envelope_u_w_m2_k: float | None = None,
    ventilation_opening_scale: float = 1.0,
    vent_area_multiplier: float = 1.0,
    vent_discharge_coefficient: float | None = None,
    vent_flow_resistance_coefficient: float = 0.0,
    co2_capacity_multiplier: float = 1.0,
    co2_ventilation_loss_multiplier: float = 1.0,
    co2_injection_timing_blend: float = 0.0,
    co2_pulse_gain: float = 0.0,
    co2_pulse_time_constant_s: float = 300.0,
    co2_injection_duty_factor: float = 1.0,
    condensation_multiplier: float = 1.0,
) -> GreenLightValidationResult:
    if len(records) < 2:
        raise ValueError("at least two records are required")
    project = project or build_greenlight_project(installation)
    project = _project_with_greenlight_calibration(
        project,
        effective_envelope_u_w_m2_k=effective_envelope_u_w_m2_k,
        vent_area_multiplier=vent_area_multiplier,
        vent_discharge_coefficient=vent_discharge_coefficient,
        vent_flow_resistance_coefficient=vent_flow_resistance_coefficient,
        co2_capacity_multiplier=co2_capacity_multiplier,
        co2_ventilation_loss_multiplier=co2_ventilation_loss_multiplier,
    )
    unit = build_greenhouse_unit(project)
    state = initial_greenhouse_unit_state(
        project,
        air_temperature_c=_required(records[0].indoor_temperature_c, "indoor temperature"),
        relative_humidity_percent=_required(records[0].indoor_relative_humidity_percent, "indoor RH"),
        co2_ppm=_required(records[0].indoor_co2_ppm, "indoor CO2"),
    )

    samples: list[GreenLightSimulationSample] = []
    co2_memory = CO2DosingMemory(pulse_gain=co2_pulse_gain, time_constant_s=co2_pulse_time_constant_s)
    co2_memory_control = 0.0
    for index, record in enumerate(records[:-1]):
        next_record = records[index + 1]
        dt_s = next_record.time_s - record.time_s
        if dt_s <= 0.0:
            continue
        co2_base_signal = _co2_replay_signal(
            record,
            next_record,
            co2_injection_timing_blend=co2_injection_timing_blend,
        )
        co2_memory_output = co2_memory.step(
            control=co2_base_signal,
            memory_control=co2_memory_control,
            dt_s=dt_s,
        )
        co2_memory_control = co2_memory_output.memory_control
        inputs = _inputs_from_record(
            project,
            record,
            state,
            pipe_heat_transfer_multiplier=pipe_heat_transfer_multiplier,
            ventilation_opening_scale=ventilation_opening_scale,
            co2_injection_duty_factor=co2_injection_duty_factor,
            co2_effective_signal=co2_memory_output.effective_control,
            condensation_multiplier=condensation_multiplier,
        )
        step = unit.step(state, inputs, dt_s=dt_s, time_s=record.time_s)
        state = step.state
        samples.append(
            _sample_from_state(
                next_record,
                state,
                inputs,
                step.fluxes,
                crop_lai=unit.crop_model.lai(state.crop),
            )
        )

    metrics = _metrics(samples)
    return GreenLightValidationResult(
        project=project,
        installation=installation.upper(),
        pipe_heat_transfer_multiplier=pipe_heat_transfer_multiplier,
        effective_envelope_u_w_m2_k=project.envelope.effective_cover_u_w_m2_k(floor_area_m2=project.geometry.floor_area_m2),
        ventilation_opening_scale=ventilation_opening_scale,
        vent_area_multiplier=vent_area_multiplier,
        vent_discharge_coefficient=project.equipment.ventilation.discharge_coefficient,
        vent_flow_resistance_coefficient=project.equipment.ventilation.flow_resistance_coefficient,
        co2_capacity_multiplier=project.equipment.co2.capacity_multiplier,
        co2_ventilation_loss_multiplier=project.equipment.co2.ventilation_loss_multiplier,
        co2_injection_timing_blend=co2_injection_timing_blend,
        co2_pulse_gain=co2_pulse_gain,
        co2_pulse_time_constant_s=co2_pulse_time_constant_s,
        co2_injection_duty_factor=co2_injection_duty_factor,
        condensation_multiplier=condensation_multiplier,
        samples=tuple(samples),
        metrics=metrics,
    )


def _project_with_greenlight_calibration(
    project: GreenhouseProject,
    *,
    effective_envelope_u_w_m2_k: float | None,
    vent_area_multiplier: float,
    vent_discharge_coefficient: float | None,
    vent_flow_resistance_coefficient: float,
    co2_capacity_multiplier: float,
    co2_ventilation_loss_multiplier: float,
) -> GreenhouseProject:
    if vent_area_multiplier <= 0.0:
        raise ValueError("vent_area_multiplier must be positive")
    if vent_flow_resistance_coefficient < 0.0:
        raise ValueError("vent_flow_resistance_coefficient must be non-negative")
    if co2_capacity_multiplier < 0.0:
        raise ValueError("co2_capacity_multiplier must be non-negative")
    if co2_ventilation_loss_multiplier < 0.0:
        raise ValueError("co2_ventilation_loss_multiplier must be non-negative")
    ventilation = project.equipment.ventilation
    calibrated_roof_ratio = ventilation.effective_roof_to_floor_area_ratio(
        floor_area_m2=project.geometry.floor_area_m2,
    ) * vent_area_multiplier
    calibrated_project = replace(
        project,
        equipment=replace(
            project.equipment,
            ventilation=replace(
                ventilation,
                roof_to_floor_area_ratio=calibrated_roof_ratio,
                roof_vent_area_m2=None,
                discharge_coefficient=(
                    ventilation.discharge_coefficient
                    if vent_discharge_coefficient is None
                    else vent_discharge_coefficient
                ),
                flow_resistance_coefficient=vent_flow_resistance_coefficient,
            ),
            co2=replace(
                project.equipment.co2,
                capacity_multiplier=co2_capacity_multiplier,
                ventilation_loss_multiplier=co2_ventilation_loss_multiplier,
            ),
        ),
    )
    if effective_envelope_u_w_m2_k is None:
        return calibrated_project
    return replace(
        calibrated_project,
        envelope=replace(
            calibrated_project.envelope,
            cover_u_w_m2_k=effective_envelope_u_w_m2_k,
            boundaries=(),
        ),
    )


def choose_pipe_heat_transfer_multiplier(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    installation: str = "HPS",
    effective_envelope_u_w_m2_k: float | None = None,
    ventilation_opening_scale: float = 1.0,
    candidate_multipliers: tuple[float, ...] = (0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0, 6.0, 8.0),
) -> float:
    if not candidate_multipliers:
        raise ValueError("candidate multipliers must not be empty")
    scored = []
    for multiplier in candidate_multipliers:
        result = simulate_greenlight_open_loop(
            records,
            installation=installation,
            pipe_heat_transfer_multiplier=multiplier,
            effective_envelope_u_w_m2_k=effective_envelope_u_w_m2_k,
            ventilation_opening_scale=ventilation_opening_scale,
        )
        scored.append((result.metrics["air_temperature_c"].rmse, multiplier))
    return min(scored)[1]


def choose_effective_envelope_u(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    installation: str = "HPS",
    pipe_heat_transfer_multiplier: float = 1.0,
    ventilation_opening_scale: float = 1.0,
    candidate_u_w_m2_k: tuple[float, ...] = (1.0, 1.5, 2.0, 2.5, 3.0, 4.0, 5.5),
) -> float:
    if not candidate_u_w_m2_k:
        raise ValueError("candidate envelope U values must not be empty")
    scored = []
    for value in candidate_u_w_m2_k:
        result = simulate_greenlight_open_loop(
            records,
            installation=installation,
            pipe_heat_transfer_multiplier=pipe_heat_transfer_multiplier,
            effective_envelope_u_w_m2_k=value,
            ventilation_opening_scale=ventilation_opening_scale,
        )
        scored.append((result.metrics["air_temperature_c"].rmse, value))
    return min(scored)[1]


def choose_climate_parameters(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    installation: str = "HPS",
    candidate_pipe_multipliers: tuple[float, ...] = (1.0, 1.5, 2.0, 2.5, 3.0),
    candidate_u_w_m2_k: tuple[float, ...] = (1.5, 2.0, 2.5, 3.0, 4.0, 5.5),
    candidate_ventilation_scales: tuple[float, ...] = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5),
) -> tuple[float, float, float]:
    if not candidate_pipe_multipliers:
        raise ValueError("candidate pipe multipliers must not be empty")
    if not candidate_u_w_m2_k:
        raise ValueError("candidate envelope U values must not be empty")
    if not candidate_ventilation_scales:
        raise ValueError("candidate ventilation scales must not be empty")
    scored = []
    for pipe_multiplier in candidate_pipe_multipliers:
        for envelope_u in candidate_u_w_m2_k:
            for ventilation_scale in candidate_ventilation_scales:
                result = simulate_greenlight_open_loop(
                    records,
                    installation=installation,
                    pipe_heat_transfer_multiplier=pipe_multiplier,
                    effective_envelope_u_w_m2_k=envelope_u,
                    ventilation_opening_scale=ventilation_scale,
                    condensation_multiplier=0.0,
                )
                metrics = result.metrics
                score = (
                    metrics["air_temperature_c"].rmse / 5.0
                    + metrics["relative_humidity_percent"].rmse / 20.0
                    + metrics["co2_ppm"].rmse / 350.0
                )
                scored.append((score, pipe_multiplier, envelope_u, ventilation_scale))
    _score, pipe_multiplier, envelope_u, ventilation_scale = min(scored)
    return pipe_multiplier, envelope_u, ventilation_scale


def choose_co2_injection_duty_factor(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    installation: str = "HPS",
    pipe_heat_transfer_multiplier: float = 1.0,
    effective_envelope_u_w_m2_k: float | None = None,
    ventilation_opening_scale: float = 1.0,
    candidate_duty_factors: tuple[float, ...] = (0.0, 0.05, 0.1, 0.2, 0.35, 0.5, 0.75, 1.0),
) -> float:
    if not candidate_duty_factors:
        raise ValueError("candidate duty factors must not be empty")
    scored = []
    for duty in candidate_duty_factors:
        result = simulate_greenlight_open_loop(
            records,
            installation=installation,
            pipe_heat_transfer_multiplier=pipe_heat_transfer_multiplier,
            effective_envelope_u_w_m2_k=effective_envelope_u_w_m2_k,
            ventilation_opening_scale=ventilation_opening_scale,
            co2_injection_duty_factor=duty,
        )
        scored.append((result.metrics["co2_ppm"].rmse, duty))
    return min(scored)[1]


def choose_condensation_multiplier(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    installation: str = "HPS",
    pipe_heat_transfer_multiplier: float = 1.0,
    effective_envelope_u_w_m2_k: float | None = None,
    ventilation_opening_scale: float = 1.0,
    co2_injection_duty_factor: float = 1.0,
    candidate_multipliers: tuple[float, ...] = (0.0, 0.25, 0.5, 1.0, 2.0, 4.0, 8.0),
) -> float:
    if not candidate_multipliers:
        raise ValueError("candidate multipliers must not be empty")
    scored = []
    for multiplier in candidate_multipliers:
        result = simulate_greenlight_open_loop(
            records,
            installation=installation,
            pipe_heat_transfer_multiplier=pipe_heat_transfer_multiplier,
            effective_envelope_u_w_m2_k=effective_envelope_u_w_m2_k,
            ventilation_opening_scale=ventilation_opening_scale,
            co2_injection_duty_factor=co2_injection_duty_factor,
            condensation_multiplier=multiplier,
        )
        scored.append((result.metrics["relative_humidity_percent"].rmse, multiplier))
    return min(scored)[1]


def calibrate_greenlight_parameters(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    installation: str = "HPS",
) -> GreenLightCalibrationParameters:
    pipe_multiplier, envelope_u, ventilation_scale = choose_climate_parameters(records, installation=installation)
    co2_duty = choose_co2_injection_duty_factor(
        records,
        installation=installation,
        pipe_heat_transfer_multiplier=pipe_multiplier,
        effective_envelope_u_w_m2_k=envelope_u,
        ventilation_opening_scale=ventilation_scale,
    )
    condensation = choose_condensation_multiplier(
        records,
        installation=installation,
        pipe_heat_transfer_multiplier=pipe_multiplier,
        effective_envelope_u_w_m2_k=envelope_u,
        ventilation_opening_scale=ventilation_scale,
        co2_injection_duty_factor=co2_duty,
    )
    return GreenLightCalibrationParameters(
        pipe_heat_transfer_multiplier=pipe_multiplier,
        effective_envelope_u_w_m2_k=envelope_u,
        ventilation_opening_scale=ventilation_scale,
        co2_injection_duty_factor=co2_duty,
        condensation_multiplier=condensation,
    )


def calibrate_greenlight_replay(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    installation: str = "HPS",
    objective: GreenLightCalibrationObjective | None = None,
) -> GreenLightReplayCalibrationResult:
    valid_records, dropped_count = filter_greenlight_replay_records(records)
    if len(valid_records) < 3:
        raise ValueError("at least three valid GreenLight replay records are required")
    objective = objective or GreenLightCalibrationObjective()
    parameters = calibrate_greenlight_parameters(valid_records, installation=installation)
    validation = validate_greenlight_with_parameters(valid_records, parameters, installation=installation)
    return GreenLightReplayCalibrationResult(
        installation=installation.upper(),
        parameters=parameters,
        objective=objective,
        score=objective.score(validation),
        valid_record_count=len(valid_records),
        dropped_record_count=dropped_count,
        validation=validation,
    )


def calibrate_greenlight_environment(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    installation: str = "HPS",
    objective: GreenLightCalibrationObjective | None = None,
    initial_parameters: GreenLightCalibrationParameters | None = None,
    rounds: int = 2,
    candidate_pipe_multipliers: tuple[float, ...] = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0),
    candidate_u_w_m2_k: tuple[float, ...] = (1.0, 1.25, 1.5, 2.0, 2.5, 3.0, 3.5, 4.0),
    candidate_ventilation_scales: tuple[float, ...] = (0.25, 0.5, 0.75, 1.0, 1.25, 1.5),
    candidate_co2_duty_factors: tuple[float, ...] = (0.0, 0.25, 0.5, 0.75, 1.0),
    candidate_condensation_multipliers: tuple[float, ...] = (0.0, 0.25, 0.5, 1.0, 1.5, 2.0, 3.0, 4.0),
    use_scipy: bool = True,
    scipy_max_evaluations: int = 240,
) -> GreenLightReplayCalibrationResult:
    """Fit environmental replay parameters with a joint physical objective."""

    if rounds < 1:
        raise ValueError("rounds must be at least one")
    _require_candidates("candidate pipe multipliers", candidate_pipe_multipliers)
    _require_candidates("candidate envelope U values", candidate_u_w_m2_k)
    _require_candidates("candidate ventilation scales", candidate_ventilation_scales)
    _require_candidates("candidate CO2 duty factors", candidate_co2_duty_factors)
    _require_candidates("candidate condensation multipliers", candidate_condensation_multipliers)

    valid_records, dropped_count = filter_greenlight_replay_records(records)
    if len(valid_records) < 3:
        raise ValueError("at least three valid GreenLight replay records are required")

    objective = objective or GreenLightCalibrationObjective(
        vapour_pressure_weight=1.0,
        heat_residual_weight=0.15,
        vapour_residual_weight=0.15,
        co2_residual_weight=0.15,
    )
    parameters = initial_parameters or calibrate_greenlight_parameters(valid_records, installation=installation)
    validation = validate_greenlight_with_parameters(valid_records, parameters, installation=installation)
    best_score = objective.score(validation)
    history: list[tuple[str, float, GreenLightCalibrationParameters]] = [("initial", best_score, parameters)]

    grids = (
        ("pipe_heat_transfer_multiplier", candidate_pipe_multipliers),
        ("effective_envelope_u_w_m2_k", candidate_u_w_m2_k),
        ("ventilation_opening_scale", candidate_ventilation_scales),
        ("co2_injection_duty_factor", candidate_co2_duty_factors),
        ("condensation_multiplier", candidate_condensation_multipliers),
    )
    for round_index in range(rounds):
        for field_name, candidates in grids:
            selected_parameters = parameters
            selected_validation = validation
            selected_score = best_score
            for candidate in candidates:
                trial_parameters = replace(parameters, **{field_name: candidate})
                trial_validation = validate_greenlight_with_parameters(
                    valid_records,
                    trial_parameters,
                    installation=installation,
                )
                trial_score = objective.score(trial_validation)
                if trial_score < selected_score:
                    selected_parameters = trial_parameters
                    selected_validation = trial_validation
                    selected_score = trial_score
            if selected_score < best_score:
                parameters = selected_parameters
                validation = selected_validation
                best_score = selected_score
                history.append((f"round_{round_index + 1}.{field_name}", best_score, parameters))

    optimizer_backend = None
    optimizer_message = None
    optimizer_evaluations = 0
    if use_scipy:
        try:
            optimizer_result = _refine_environment_parameters_with_scipy(
                valid_records,
                parameters,
                objective,
                installation=installation,
                max_evaluations=scipy_max_evaluations,
            )
        except ModuleNotFoundError as exc:
            optimizer_backend = "coordinate_search"
            optimizer_message = str(exc)
        else:
            optimizer_backend = optimizer_result.backend
            optimizer_message = optimizer_result.message
            optimizer_evaluations = optimizer_result.evaluations
            if optimizer_result.score < best_score:
                parameters = _greenlight_parameters_from_dict(optimizer_result.parameters)
                validation = validate_greenlight_with_parameters(valid_records, parameters, installation=installation)
                best_score = optimizer_result.score
                history.append(("scipy_refine", best_score, parameters))

    return GreenLightReplayCalibrationResult(
        installation=installation.upper(),
        parameters=parameters,
        objective=objective,
        score=best_score,
        valid_record_count=len(valid_records),
        dropped_record_count=dropped_count,
        validation=validation,
        score_history=tuple(history),
        optimizer_backend=optimizer_backend,
        optimizer_message=optimizer_message,
        optimizer_evaluations=optimizer_evaluations,
    )


def filter_greenlight_replay_records(
    records: tuple[CalibrationClimateRecord, ...],
) -> tuple[tuple[CalibrationClimateRecord, ...], int]:
    """Keep records that can drive measured-control GreenLight replay."""

    valid = tuple(record for record in records if _record_has_replay_fields(record))
    return valid, len(records) - len(valid)


def validate_greenlight_with_parameters(
    records: tuple[CalibrationClimateRecord, ...],
    parameters: GreenLightCalibrationParameters,
    *,
    installation: str = "HPS",
) -> GreenLightValidationResult:
    return simulate_greenlight_open_loop(
        records,
        installation=installation,
        pipe_heat_transfer_multiplier=parameters.pipe_heat_transfer_multiplier,
        effective_envelope_u_w_m2_k=parameters.effective_envelope_u_w_m2_k,
        ventilation_opening_scale=parameters.ventilation_opening_scale,
        vent_area_multiplier=parameters.vent_area_multiplier,
        vent_discharge_coefficient=parameters.vent_discharge_coefficient,
        vent_flow_resistance_coefficient=parameters.vent_flow_resistance_coefficient,
        co2_capacity_multiplier=parameters.co2_capacity_multiplier,
        co2_ventilation_loss_multiplier=parameters.co2_ventilation_loss_multiplier,
        co2_injection_timing_blend=parameters.co2_injection_timing_blend,
        co2_pulse_gain=parameters.co2_pulse_gain,
        co2_pulse_time_constant_s=parameters.co2_pulse_time_constant_s,
        co2_injection_duty_factor=parameters.co2_injection_duty_factor,
        condensation_multiplier=parameters.condensation_multiplier,
    )


def _refine_environment_parameters_with_scipy(
    records: tuple[CalibrationClimateRecord, ...],
    parameters: GreenLightCalibrationParameters,
    objective: GreenLightCalibrationObjective,
    *,
    installation: str,
    max_evaluations: int,
):
    optimizer_parameters = (
        BoundedParameter(
            "pipe_heat_transfer_multiplier",
            parameters.pipe_heat_transfer_multiplier,
            lower_bound=0.35,
            upper_bound=2.5,
        ),
        BoundedParameter(
            "effective_envelope_u_w_m2_k",
            parameters.effective_envelope_u_w_m2_k,
            lower_bound=0.8,
            upper_bound=4.5,
        ),
        BoundedParameter(
            "ventilation_opening_scale",
            parameters.ventilation_opening_scale,
            lower_bound=0.1,
            upper_bound=1.5,
        ),
        BoundedParameter(
            "vent_area_multiplier",
            parameters.vent_area_multiplier,
            lower_bound=0.75,
            upper_bound=3.0,
        ),
        BoundedParameter(
            "vent_discharge_coefficient",
            parameters.vent_discharge_coefficient,
            lower_bound=0.5,
            upper_bound=1.2,
        ),
        BoundedParameter(
            "vent_flow_resistance_coefficient",
            parameters.vent_flow_resistance_coefficient,
            lower_bound=0.0,
            upper_bound=120.0,
        ),
        BoundedParameter(
            "co2_injection_duty_factor",
            parameters.co2_injection_duty_factor,
            lower_bound=0.0,
            upper_bound=1.0,
        ),
        BoundedParameter(
            "co2_capacity_multiplier",
            parameters.co2_capacity_multiplier,
            lower_bound=0.5,
            upper_bound=2.0,
        ),
        BoundedParameter(
            "co2_ventilation_loss_multiplier",
            parameters.co2_ventilation_loss_multiplier,
            lower_bound=0.25,
            upper_bound=1.5,
        ),
        BoundedParameter(
            "co2_injection_timing_blend",
            parameters.co2_injection_timing_blend,
            lower_bound=0.0,
            upper_bound=1.0,
        ),
        BoundedParameter(
            "co2_pulse_gain",
            parameters.co2_pulse_gain,
            lower_bound=0.0,
            upper_bound=3.0,
        ),
        BoundedParameter(
            "co2_pulse_time_constant_s",
            parameters.co2_pulse_time_constant_s,
            lower_bound=60.0,
            upper_bound=1800.0,
        ),
        BoundedParameter(
            "condensation_multiplier",
            parameters.condensation_multiplier,
            lower_bound=0.0,
            upper_bound=4.0,
        ),
    )

    def score(values: dict[str, float]) -> float:
        trial_parameters = _greenlight_parameters_from_dict(values)
        trial_validation = validate_greenlight_with_parameters(records, trial_parameters, installation=installation)
        return objective.score(trial_validation)

    return minimize_bounded_parameters(
        score,
        optimizer_parameters,
        options=BoundedOptimizationOptions(max_evaluations=max_evaluations, tolerance=5.0e-3),
    )


def _greenlight_parameters_from_dict(values: dict[str, float]) -> GreenLightCalibrationParameters:
    return GreenLightCalibrationParameters(
        pipe_heat_transfer_multiplier=values["pipe_heat_transfer_multiplier"],
        effective_envelope_u_w_m2_k=values["effective_envelope_u_w_m2_k"],
        ventilation_opening_scale=values["ventilation_opening_scale"],
        co2_injection_duty_factor=values["co2_injection_duty_factor"],
        condensation_multiplier=values["condensation_multiplier"],
        vent_area_multiplier=values.get("vent_area_multiplier", 1.0),
        vent_discharge_coefficient=values.get("vent_discharge_coefficient", 0.75),
        vent_flow_resistance_coefficient=values.get("vent_flow_resistance_coefficient", 0.0),
        co2_capacity_multiplier=values.get("co2_capacity_multiplier", 1.0),
        co2_ventilation_loss_multiplier=values.get("co2_ventilation_loss_multiplier", 1.0),
        co2_injection_timing_blend=values.get("co2_injection_timing_blend", 0.0),
        co2_pulse_gain=values.get("co2_pulse_gain", 0.0),
        co2_pulse_time_constant_s=values.get("co2_pulse_time_constant_s", 300.0),
    )


def write_greenlight_replay_calibration_outputs(
    result: GreenLightReplayCalibrationResult,
    output_dir: str | Path,
) -> tuple[Path, Path, Path]:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    parameters_path = output_path / "parameters.json"
    report_path = output_path / "calibration_report.md"
    csv_path, _validation_report = write_greenlight_validation_outputs(result.validation, output_path / "validation")
    parameters_payload = {
        "installation": result.installation,
        "score": result.score,
        "valid_record_count": result.valid_record_count,
        "dropped_record_count": result.dropped_record_count,
        "optimizer": {
            "backend": result.optimizer_backend,
            "message": result.optimizer_message,
            "evaluations": result.optimizer_evaluations,
        },
        "objective": {
            "temperature_weight": result.objective.temperature_weight,
            "humidity_weight": result.objective.humidity_weight,
            "vapour_pressure_weight": result.objective.vapour_pressure_weight,
            "co2_weight": result.objective.co2_weight,
            "heat_residual_weight": result.objective.heat_residual_weight,
            "vapour_residual_weight": result.objective.vapour_residual_weight,
            "co2_residual_weight": result.objective.co2_residual_weight,
            "temperature_scale_c": result.objective.temperature_scale_c,
            "humidity_scale_percent": result.objective.humidity_scale_percent,
            "vapour_pressure_scale_pa": result.objective.vapour_pressure_scale_pa,
            "co2_scale_ppm": result.objective.co2_scale_ppm,
            "heat_residual_scale_w_m2": result.objective.heat_residual_scale_w_m2,
            "vapour_residual_scale_kg_m2_s": result.objective.vapour_residual_scale_kg_m2_s,
            "co2_residual_scale_mg_m2_s": result.objective.co2_residual_scale_mg_m2_s,
            "regime_weight": result.objective.regime_weight,
        },
        "parameters": {
            "pipe_heat_transfer_multiplier": result.parameters.pipe_heat_transfer_multiplier,
            "effective_envelope_u_w_m2_k": result.parameters.effective_envelope_u_w_m2_k,
            "ventilation_opening_scale": result.parameters.ventilation_opening_scale,
            "vent_area_multiplier": result.parameters.vent_area_multiplier,
            "vent_discharge_coefficient": result.parameters.vent_discharge_coefficient,
            "vent_flow_resistance_coefficient": result.parameters.vent_flow_resistance_coefficient,
            "co2_capacity_multiplier": result.parameters.co2_capacity_multiplier,
            "co2_ventilation_loss_multiplier": result.parameters.co2_ventilation_loss_multiplier,
            "co2_injection_timing_blend": result.parameters.co2_injection_timing_blend,
            "co2_pulse_gain": result.parameters.co2_pulse_gain,
            "co2_pulse_time_constant_s": result.parameters.co2_pulse_time_constant_s,
            "co2_injection_duty_factor": result.parameters.co2_injection_duty_factor,
            "condensation_multiplier": result.parameters.condensation_multiplier,
        },
        "score_history": [
            {
                "step": step,
                "score": score,
                "parameters": {
                    "pipe_heat_transfer_multiplier": parameters.pipe_heat_transfer_multiplier,
                    "effective_envelope_u_w_m2_k": parameters.effective_envelope_u_w_m2_k,
                    "ventilation_opening_scale": parameters.ventilation_opening_scale,
                    "vent_area_multiplier": parameters.vent_area_multiplier,
                    "vent_discharge_coefficient": parameters.vent_discharge_coefficient,
                    "vent_flow_resistance_coefficient": parameters.vent_flow_resistance_coefficient,
                    "co2_capacity_multiplier": parameters.co2_capacity_multiplier,
                    "co2_ventilation_loss_multiplier": parameters.co2_ventilation_loss_multiplier,
                    "co2_injection_timing_blend": parameters.co2_injection_timing_blend,
                    "co2_pulse_gain": parameters.co2_pulse_gain,
                    "co2_pulse_time_constant_s": parameters.co2_pulse_time_constant_s,
                    "co2_injection_duty_factor": parameters.co2_injection_duty_factor,
                    "condensation_multiplier": parameters.condensation_multiplier,
                },
            }
            for step, score, parameters in result.score_history
        ],
        "regime_metrics": _metrics_payload(result.validation.regime_metrics()),
        "residual_attribution": result.validation.residual_summary().as_dict(),
    }
    parameters_path.write_text(json.dumps(parameters_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _write_replay_calibration_report(result, report_path, validation_csv=csv_path)
    return parameters_path, report_path, csv_path


def calibrate_and_validate_greenlight(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    installation: str = "HPS",
    train_hours: float = 24.0,
    validation_hours: float = 24.0,
) -> GreenLightCalibrationSplitResult:
    train_records, validation_records = split_calibration_records(
        records,
        train_hours=train_hours,
        validation_hours=validation_hours,
    )
    parameters = calibrate_greenlight_parameters(train_records, installation=installation)
    return GreenLightCalibrationSplitResult(
        installation=installation.upper(),
        parameters=parameters,
        train=validate_greenlight_with_parameters(train_records, parameters, installation=installation),
        validation=validate_greenlight_with_parameters(validation_records, parameters, installation=installation),
    )


def split_calibration_records(
    records: tuple[CalibrationClimateRecord, ...],
    *,
    train_hours: float,
    validation_hours: float,
) -> tuple[tuple[CalibrationClimateRecord, ...], tuple[CalibrationClimateRecord, ...]]:
    if train_hours <= 0.0:
        raise ValueError("train_hours must be positive")
    if validation_hours <= 0.0:
        raise ValueError("validation_hours must be positive")
    if len(records) < 3:
        raise ValueError("at least three records are required")
    train_stop_s = records[0].time_s + train_hours * 3600.0
    validation_stop_s = train_stop_s + validation_hours * 3600.0
    train = tuple(record for record in records if record.time_s <= train_stop_s)
    validation = tuple(record for record in records if train_stop_s <= record.time_s <= validation_stop_s)
    if len(train) < 2:
        raise ValueError("train split must contain at least two records")
    if len(validation) < 2:
        raise ValueError("validation split must contain at least two records")
    return train, validation


def write_greenlight_validation_outputs(result: GreenLightValidationResult, output_dir: str | Path) -> tuple[Path, Path]:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    csv_path = output_path / "timeseries.csv"
    residuals_path = output_path / "residuals.csv"
    report_path = output_path / "report.md"
    plot_path = output_path / "comparison.png"
    _write_samples_csv(result.samples, csv_path)
    _write_residuals_csv(result.residual_attribution(), residuals_path)
    plot_written = _write_comparison_plot(result.samples, plot_path)
    _write_report(result, report_path, plot_written=plot_written)
    return csv_path, report_path


def _inputs_from_record(
    project: GreenhouseProject,
    record: CalibrationClimateRecord,
    state: GreenhouseUnitState,
    *,
    pipe_heat_transfer_multiplier: float,
    ventilation_opening_scale: float,
    co2_injection_duty_factor: float,
    co2_effective_signal: float,
    condensation_multiplier: float,
) -> GreenhouseUnitInputs:
    if co2_effective_signal < 0.0:
        raise ValueError("co2_effective_signal must be non-negative")
    inventory = project.equipment_inventory()
    roof_opening = _fraction(ventilation_opening_scale * mean(_defined(record.vent_lee_percent, record.vent_wind_percent)) / 100.0)
    screen_closure = _fraction(max(_defined(record.energy_screen_percent, record.blackout_screen_percent), default=0.0) / 100.0)
    lighting_fraction = _fraction((_required(record.lighting_percent, "lighting percent")) / 100.0)
    air_temperature_c = state.air_temperature_k - 273.15
    heating_power = _greenlight_pipe_heating_w_m2(
        record,
        floor_area_m2=project.geometry.floor_area_m2,
        air_temperature_k=state.air_temperature_k,
        pipe_heat_transfer_multiplier=pipe_heat_transfer_multiplier,
    )
    co2_injection = co2_injection_duty_factor * inventory.co2_source.dose(1.0).co2_flow_mg_m2_s * co2_effective_signal
    vapour_condensation = _cover_condensation_kg_m2_s(
        project,
        record,
        state,
        multiplier=condensation_multiplier,
    )
    return GreenhouseUnitInputs(
        outside_temperature_k=_required(record.outside_temperature_c, "outside temperature") + 273.15,
        outside_relative_humidity_percent=_required(record.outside_relative_humidity_percent, "outside RH"),
        outside_co2_mg_m3=400.0 * 1.94,
        wind_speed_m_s=max(0.0, record.wind_speed_m_s or 0.0),
        global_radiation_w_m2=max(0.0, record.global_radiation_w_m2 or 0.0),
        roof_opening=roof_opening,
        screen_closure=screen_closure,
        heating_power_w_m2=heating_power,
        lighting_power_w_m2=project.equipment.lighting.installed_power_w_m2 * lighting_fraction,
        co2_injection_mg_m2_s=co2_injection,
        vapour_sink_kg_m2_s=vapour_condensation,
    )


def _co2_replay_signal(
    record: CalibrationClimateRecord,
    next_record: CalibrationClimateRecord,
    *,
    co2_injection_timing_blend: float,
) -> float:
    if not 0.0 <= co2_injection_timing_blend <= 1.0:
        raise ValueError("co2_injection_timing_blend must be in [0, 1]")
    current_signal = 1.0 if record.co2_injection == 1.0 else 0.0
    next_signal = 1.0 if next_record.co2_injection == 1.0 else 0.0
    return (1.0 - co2_injection_timing_blend) * current_signal + co2_injection_timing_blend * next_signal


def _cover_condensation_kg_m2_s(
    project: GreenhouseProject,
    record: CalibrationClimateRecord,
    state: GreenhouseUnitState,
    *,
    multiplier: float,
) -> float:
    if multiplier <= 0.0:
        return 0.0
    outside_temperature_c = _required(record.outside_temperature_c, "outside temperature")
    air_temperature_c = state.air_temperature_k - 273.15
    cover_temperature_c = 0.65 * outside_temperature_c + 0.35 * air_temperature_c
    surface_vapour_pressure_pa = saturated_vapour_pressure(cover_temperature_c)
    heat_exchange_coefficient_w_m2_k = 2.8 + 1.2 * max(0.0, record.wind_speed_m_s or 0.0)
    flow_kg_s = vapour_condensation_flow(
        floor_area_m2=project.geometry.floor_area_m2,
        vapour_pressure_air_pa=state.vapour_pressure_pa,
        vapour_pressure_surface_pa=surface_vapour_pressure_pa,
        heat_exchange_coefficient_w_m2_k=heat_exchange_coefficient_w_m2_k,
    )
    return multiplier * flow_kg_s / project.geometry.floor_area_m2


def _greenlight_pipe_heating_w_m2(
    record: CalibrationClimateRecord,
    *,
    floor_area_m2: float,
    air_temperature_k: float,
    pipe_heat_transfer_multiplier: float,
) -> float:
    heat_flux = 0.0
    if record.pipe_low_temperature_c is not None:
        rail = PipeHeatingNetwork.greenlight_pipe_rail(
            floor_area_m2=floor_area_m2,
            heat_transfer_multiplier=pipe_heat_transfer_multiplier,
        )
        heat_flux += rail.heat_output(
            pipe_temperature_k=record.pipe_low_temperature_c + 273.15,
            air_temperature_k=air_temperature_k,
        ).heat_flux_w_m2
    if record.pipe_grow_temperature_c is not None:
        grow = PipeHeatingNetwork.greenlight_grow_pipe(
            floor_area_m2=floor_area_m2,
            heat_transfer_multiplier=pipe_heat_transfer_multiplier,
        )
        heat_flux += grow.heat_output(
            pipe_temperature_k=record.pipe_grow_temperature_c + 273.15,
            air_temperature_k=air_temperature_k,
        ).heat_flux_w_m2
    return max(0.0, heat_flux)


def _sample_from_state(
    record: CalibrationClimateRecord,
    state: GreenhouseUnitState,
    inputs: GreenhouseUnitInputs,
    fluxes: GreenhouseUnitFluxes,
    *,
    crop_lai: float,
) -> GreenLightSimulationSample:
    simulated_temperature_c = state.air_temperature_k - 273.15
    simulated_rh_percent = 100.0 * relative_humidity_from_vapour_pressure(simulated_temperature_c, state.vapour_pressure_pa)
    measured_temperature_c = _required(record.indoor_temperature_c, "indoor temperature")
    measured_rh_percent = _required(record.indoor_relative_humidity_percent, "indoor RH")
    measured_vapour_pressure_pa = water_vapour_pressure(measured_temperature_c, measured_rh_percent)
    return GreenLightSimulationSample(
        time_s=record.time_s,
        measured_air_temperature_c=measured_temperature_c,
        simulated_air_temperature_c=simulated_temperature_c,
        measured_relative_humidity_percent=measured_rh_percent,
        simulated_relative_humidity_percent=simulated_rh_percent,
        measured_vapour_pressure_pa=measured_vapour_pressure_pa,
        simulated_vapour_pressure_pa=state.vapour_pressure_pa,
        measured_co2_ppm=_required(record.indoor_co2_ppm, "indoor CO2"),
        simulated_co2_ppm=state.co2_mg_m3 / 1.94,
        roof_opening=inputs.roof_opening,
        screen_closure=inputs.screen_closure,
        lighting_power_w_m2=inputs.lighting_power_w_m2,
        heating_power_w_m2=inputs.heating_power_w_m2,
        measured_co2_injection_signal=1.0 if record.co2_injection == 1.0 else 0.0,
        co2_injection_mg_m2_s=inputs.co2_injection_mg_m2_s,
        vapour_condensation_kg_m2_s=inputs.vapour_sink_kg_m2_s,
        crop_lai=crop_lai,
        crop_buffer_g_m2=state.crop.buffer_mg_m2 / 1000.0,
        crop_leaf_g_m2=state.crop.leaf_mg_m2 / 1000.0,
        crop_stem_g_m2=state.crop.stem_mg_m2 / 1000.0,
        crop_fruit_g_m2=float(state.crop.fruit.fruit_biomass_mg_m2.sum()) / 1000.0,
        crop_harvested_g_m2=state.crop.harvested_mg_m2 / 1000.0,
        crop_transpiration_kg_m2_s=fluxes.crop_transpiration_kg_m2_s,
        crop_co2_exchange_mg_m2_s=fluxes.crop_co2_exchange_mg_m2_s,
    )


def _metrics(
    samples: tuple[GreenLightSimulationSample, ...] | list[GreenLightSimulationSample],
) -> dict[str, RegressionMetrics]:
    return {
        "air_temperature_c": RegressionMetrics.from_series(
            (sample.measured_air_temperature_c for sample in samples),
            (sample.simulated_air_temperature_c for sample in samples),
        ),
        "relative_humidity_percent": RegressionMetrics.from_series(
            (sample.measured_relative_humidity_percent for sample in samples),
            (sample.simulated_relative_humidity_percent for sample in samples),
        ),
        "vapour_pressure_pa": RegressionMetrics.from_series(
            (sample.measured_vapour_pressure_pa for sample in samples),
            (sample.simulated_vapour_pressure_pa for sample in samples),
        ),
        "co2_ppm": RegressionMetrics.from_series(
            (sample.measured_co2_ppm for sample in samples),
            (sample.simulated_co2_ppm for sample in samples),
        ),
    }


def greenlight_dynamic_metrics(
    samples: tuple[GreenLightSimulationSample, ...] | list[GreenLightSimulationSample],
    *,
    window_s: float | None = 86400.0,
) -> dict[str, DynamicRegressionMetrics]:
    if len(samples) < 2:
        raise ValueError("dynamic GreenLight metrics require at least two samples")
    times = tuple(sample.time_s for sample in samples)
    return {
        "air_temperature_c": DynamicRegressionMetrics.from_time_series(
            times,
            (sample.measured_air_temperature_c for sample in samples),
            (sample.simulated_air_temperature_c for sample in samples),
            window_s=window_s,
        ),
        "relative_humidity_percent": DynamicRegressionMetrics.from_time_series(
            times,
            (sample.measured_relative_humidity_percent for sample in samples),
            (sample.simulated_relative_humidity_percent for sample in samples),
            window_s=window_s,
        ),
        "vapour_pressure_pa": DynamicRegressionMetrics.from_time_series(
            times,
            (sample.measured_vapour_pressure_pa for sample in samples),
            (sample.simulated_vapour_pressure_pa for sample in samples),
            window_s=window_s,
        ),
        "co2_ppm": DynamicRegressionMetrics.from_time_series(
            times,
            (sample.measured_co2_ppm for sample in samples),
            (sample.simulated_co2_ppm for sample in samples),
            window_s=window_s,
        ),
    }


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
        simulated_co2_increment = current.simulated_co2_ppm - previous.simulated_co2_ppm
        co2_increment_error = measured_co2_increment - simulated_co2_increment
        vapour_source_kg_m2_s = vapour_increment_error / dt_s / parameters.vapour_capacity_pa_s_kg
        co2_source_mg_m2_s = co2_increment_error * 1.94 * parameters.co2_capacity_m / dt_s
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


def _write_samples_csv(samples: tuple[GreenLightSimulationSample, ...], path: Path) -> None:
    fieldnames = tuple(GreenLightSimulationSample.__dataclass_fields__)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for sample in samples:
            writer.writerow({name: getattr(sample, name) for name in fieldnames})


def _write_residuals_csv(samples: tuple[GreenLightResidualAttributionSample, ...], path: Path) -> None:
    fieldnames = tuple(GreenLightResidualAttributionSample.__dataclass_fields__)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for sample in samples:
            writer.writerow({name: getattr(sample, name) for name in fieldnames})


def _write_report(result: GreenLightValidationResult, path: Path, *, plot_written: bool = False) -> None:
    lines = [
        "# GreenLight Real-Data Validation",
        "",
        f"- Installation: `{result.installation}`",
        f"- Project: `{result.project.project_id}`",
        f"- Samples: {len(result.samples)}",
        f"- Pipe heat transfer multiplier: {result.pipe_heat_transfer_multiplier:.3g}",
        f"- Effective envelope U: {result.effective_envelope_u_w_m2_k:.3g} W m-2 K-1",
        f"- Ventilation opening scale: {result.ventilation_opening_scale:.3g}",
        f"- Vent area multiplier: {result.vent_area_multiplier:.3g}",
        f"- Vent discharge coefficient: {result.vent_discharge_coefficient:.3g}",
        f"- Vent flow resistance coefficient: {result.vent_flow_resistance_coefficient:.3g}",
        f"- CO2 capacity multiplier: {result.co2_capacity_multiplier:.3g}",
        f"- CO2 ventilation loss multiplier: {result.co2_ventilation_loss_multiplier:.3g}",
        f"- CO2 injection timing blend: {result.co2_injection_timing_blend:.3g}",
        f"- CO2 pulse gain: {result.co2_pulse_gain:.3g}",
        f"- CO2 pulse time constant: {result.co2_pulse_time_constant_s:.3g} s",
        f"- CO2 injection duty factor: {result.co2_injection_duty_factor:.3g}",
        f"- Condensation multiplier: {result.condensation_multiplier:.3g}",
        f"- Assessment: **{result.assessment()}**",
        "",
        "| Variable | RMSE | MAE | Bias | Mean observed | Mean simulated |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for variable, metrics in result.metrics.items():
        lines.append(
            f"| `{variable}` | {metrics.rmse:.3g} | {metrics.mae:.3g} | {metrics.bias:.3g} | "
            f"{metrics.mean_observed:.3g} | {metrics.mean_predicted:.3g} |"
        )
    _append_dynamic_metrics_table(lines, result.dynamic_metrics())
    _append_residual_attribution_table(lines, result.residual_summary())
    _append_regime_metrics_table(lines, result.regime_metrics())
    if plot_written:
        lines.extend(["", "## Plot", "", "![Measured versus simulated comparison](comparison.png)"])
    lines.extend(
        [
            "",
            "## Interpretation",
            "",
            "This is an open-loop comparison driven by measured weather and measured actuator states.",
            "The heating input uses GreenLight pipe lengths and diameters with a calibrated heat-transfer multiplier.",
            "The envelope U is an effective compartment value that accounts for roof exposure and neighbouring indoor boundaries.",
            "Ventilation uses measured vent positions with a bounded effective-opening scale.",
            "CO2 injection uses the documented 720 mg/s per compartment capacity and a fitted duty factor for momentary on/off samples.",
            "Condensation is represented as a physically signed vapour sink to an estimated cover temperature.",
        ]
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_greenlight_calibration_split_report(result: GreenLightCalibrationSplitResult, output_dir: str | Path) -> Path:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    report_path = output_path / "calibration_report.md"
    lines = [
        "# GreenLight Train/Validation Calibration",
        "",
        f"- Installation: `{result.installation}`",
        f"- Pipe heat transfer multiplier: {result.parameters.pipe_heat_transfer_multiplier:.3g}",
        f"- Effective envelope U: {result.parameters.effective_envelope_u_w_m2_k:.3g} W m-2 K-1",
        f"- Ventilation opening scale: {result.parameters.ventilation_opening_scale:.3g}",
        f"- Vent area multiplier: {result.parameters.vent_area_multiplier:.3g}",
        f"- Vent discharge coefficient: {result.parameters.vent_discharge_coefficient:.3g}",
        f"- Vent flow resistance coefficient: {result.parameters.vent_flow_resistance_coefficient:.3g}",
        f"- CO2 capacity multiplier: {result.parameters.co2_capacity_multiplier:.3g}",
        f"- CO2 ventilation loss multiplier: {result.parameters.co2_ventilation_loss_multiplier:.3g}",
        f"- CO2 injection timing blend: {result.parameters.co2_injection_timing_blend:.3g}",
        f"- CO2 pulse gain: {result.parameters.co2_pulse_gain:.3g}",
        f"- CO2 pulse time constant: {result.parameters.co2_pulse_time_constant_s:.3g} s",
        f"- CO2 injection duty factor: {result.parameters.co2_injection_duty_factor:.3g}",
        f"- Condensation multiplier: {result.parameters.condensation_multiplier:.3g}",
        "",
        "| Split | Variable | RMSE | MAE | Bias | Mean observed | Mean simulated | Assessment |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | --- |",
    ]
    for split_name, split_result in (("train", result.train), ("validation", result.validation)):
        for variable, metrics in split_result.metrics.items():
            lines.append(
                f"| {split_name} | `{variable}` | {metrics.rmse:.3g} | {metrics.mae:.3g} | {metrics.bias:.3g} | "
                f"{metrics.mean_observed:.3g} | {metrics.mean_predicted:.3g} | {split_result.assessment()} |"
            )
    _append_regime_metrics_table(lines, result.validation.regime_metrics())
    lines.extend(
        [
            "",
            "## Notes",
            "",
            "Parameters are fitted only on the train split and reused unchanged on the validation split.",
            "This report is intended to expose overfitting and parameter identifiability issues before deeper model changes.",
        ]
    )
    report_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return report_path


def _write_comparison_plot(samples: tuple[GreenLightSimulationSample, ...], path: Path) -> bool:
    try:
        os.environ.setdefault("MPLCONFIGDIR", "/tmp/matplotlib-cache")
        import matplotlib

        matplotlib.use("Agg")
        from matplotlib import pyplot as plt
    except ModuleNotFoundError:
        return False

    hours = tuple(sample.time_s / 3600.0 for sample in samples)
    fig, axes = plt.subplots(4, 1, figsize=(10, 10), sharex=True)
    series = (
        (
            "Air temperature (C)",
            tuple(sample.measured_air_temperature_c for sample in samples),
            tuple(sample.simulated_air_temperature_c for sample in samples),
        ),
        (
            "Relative humidity (%)",
            tuple(sample.measured_relative_humidity_percent for sample in samples),
            tuple(sample.simulated_relative_humidity_percent for sample in samples),
        ),
        (
            "Vapour pressure (Pa)",
            tuple(sample.measured_vapour_pressure_pa for sample in samples),
            tuple(sample.simulated_vapour_pressure_pa for sample in samples),
        ),
        (
            "CO2 (ppm)",
            tuple(sample.measured_co2_ppm for sample in samples),
            tuple(sample.simulated_co2_ppm for sample in samples),
        ),
    )
    for axis, (label, measured, simulated) in zip(axes, series, strict=True):
        axis.plot(hours, measured, label="measured", color="#1f77b4", linewidth=1.4)
        axis.plot(hours, simulated, label="simulated", color="#d62728", linewidth=1.4)
        axis.set_ylabel(label)
        axis.grid(True, alpha=0.25)
    axes[-1].set_xlabel("Time (h)")
    axes[0].legend(loc="best")
    fig.tight_layout()
    fig.savefig(path, dpi=140)
    plt.close(fig)
    return True


def _defined(*values: float | None) -> tuple[float, ...]:
    return tuple(value for value in values if value is not None)


def _require_candidates(name: str, candidates: tuple[float, ...]) -> None:
    if not candidates:
        raise ValueError(f"{name} must not be empty")


def _record_has_replay_fields(record: CalibrationClimateRecord) -> bool:
    return (
        record.outside_temperature_c is not None
        and record.outside_relative_humidity_percent is not None
        and record.indoor_temperature_c is not None
        and record.indoor_relative_humidity_percent is not None
        and record.indoor_co2_ppm is not None
        and record.lighting_percent is not None
    )


def _required(value: float | None, name: str) -> float:
    if value is None:
        raise ValueError(f"record is missing {name}")
    return value


def _fraction(value: float) -> float:
    return max(0.0, min(1.0, value))


def _write_replay_calibration_report(
    result: GreenLightReplayCalibrationResult,
    path: Path,
    *,
    validation_csv: Path,
) -> None:
    lines = [
        "# GreenLight Measured-Replay Calibration",
        "",
        f"- Installation: `{result.installation}`",
        f"- Objective score: {result.score:.4g}",
        f"- Valid records: {result.valid_record_count}",
        f"- Dropped records: {result.dropped_record_count}",
        f"- Validation CSV: `{validation_csv}`",
    ]
    if result.optimizer_backend:
        lines.append(f"- Optimizer: `{result.optimizer_backend}`")
        lines.append(f"- Optimizer evaluations: {result.optimizer_evaluations}")
        if result.optimizer_message:
            lines.append(f"- Optimizer message: {result.optimizer_message}")
    lines.extend(
        [
            "",
            "## Objective",
            "",
            f"- Temperature weight: {result.objective.temperature_weight:.3g}",
            f"- Humidity weight: {result.objective.humidity_weight:.3g}",
            f"- Vapour pressure weight: {result.objective.vapour_pressure_weight:.3g}",
            f"- CO2 weight: {result.objective.co2_weight:.3g}",
            f"- Heat residual weight: {result.objective.heat_residual_weight:.3g}",
            f"- Vapour residual weight: {result.objective.vapour_residual_weight:.3g}",
            f"- CO2 residual weight: {result.objective.co2_residual_weight:.3g}",
            "",
            "## Parameters",
            "",
            f"- Pipe heat transfer multiplier: {result.parameters.pipe_heat_transfer_multiplier:.3g}",
            f"- Effective envelope U: {result.parameters.effective_envelope_u_w_m2_k:.3g} W m-2 K-1",
            f"- Ventilation opening scale: {result.parameters.ventilation_opening_scale:.3g}",
            f"- Vent area multiplier: {result.parameters.vent_area_multiplier:.3g}",
            f"- Vent discharge coefficient: {result.parameters.vent_discharge_coefficient:.3g}",
            f"- Vent flow resistance coefficient: {result.parameters.vent_flow_resistance_coefficient:.3g}",
            f"- CO2 capacity multiplier: {result.parameters.co2_capacity_multiplier:.3g}",
            f"- CO2 ventilation loss multiplier: {result.parameters.co2_ventilation_loss_multiplier:.3g}",
            f"- CO2 injection timing blend: {result.parameters.co2_injection_timing_blend:.3g}",
            f"- CO2 pulse gain: {result.parameters.co2_pulse_gain:.3g}",
            f"- CO2 pulse time constant: {result.parameters.co2_pulse_time_constant_s:.3g} s",
            f"- CO2 injection duty factor: {result.parameters.co2_injection_duty_factor:.3g}",
            f"- Condensation multiplier: {result.parameters.condensation_multiplier:.3g}",
            "",
            "## Metrics",
            "",
            "| Variable | RMSE | MAE | Bias | Mean observed | Mean simulated |",
            "| --- | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for variable, metrics in result.validation.metrics.items():
        lines.append(
            f"| `{variable}` | {metrics.rmse:.3g} | {metrics.mae:.3g} | {metrics.bias:.3g} | "
            f"{metrics.mean_observed:.3g} | {metrics.mean_predicted:.3g} |"
        )
    _append_regime_metrics_table(lines, result.validation.regime_metrics())
    if result.score_history:
        lines.extend(
            [
                "",
                "## Score History",
                "",
                "| Step | Score | Pipe multiplier | Effective U | Opening gain | Area multiplier | Cd | Flow resistance | CO2 capacity | CO2 vent loss | CO2 timing | CO2 pulse gain | CO2 pulse tau | CO2 duty | Condensation |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for step, score, parameters in result.score_history:
            lines.append(
                f"| `{step}` | {score:.4g} | {parameters.pipe_heat_transfer_multiplier:.3g} | "
                f"{parameters.effective_envelope_u_w_m2_k:.3g} | {parameters.ventilation_opening_scale:.3g} | "
                f"{parameters.vent_area_multiplier:.3g} | {parameters.vent_discharge_coefficient:.3g} | "
                f"{parameters.vent_flow_resistance_coefficient:.3g} | "
                f"{parameters.co2_capacity_multiplier:.3g} | {parameters.co2_ventilation_loss_multiplier:.3g} | "
                f"{parameters.co2_injection_timing_blend:.3g} | "
                f"{parameters.co2_pulse_gain:.3g} | {parameters.co2_pulse_time_constant_s:.3g} | "
                f"{parameters.co2_injection_duty_factor:.3g} | {parameters.condensation_multiplier:.3g} |"
            )
    lines.extend(
        [
            "",
            "## Replay Inputs",
            "",
            "The replay uses measured outdoor weather and measured actuator states from the GreenLight raw dataset:",
            "vent openings, screen positions, lighting fraction, pipe temperatures and CO2 injection state.",
            "Records missing required outdoor or indoor target variables are removed before calibration.",
        ]
    )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def greenlight_regime_metrics(
    samples: tuple[GreenLightSimulationSample, ...],
    *,
    min_samples: int = 2,
) -> dict[str, dict[str, RegressionMetrics]]:
    """Compute validation metrics by operating regime.

    Regime metrics are intentionally orthogonal to the global fit. They expose
    whether calibration only works in the average case or remains credible
    during heating, ventilation, screen, lighting and CO2 dosing transitions.
    """

    if min_samples < 1:
        raise ValueError("min_samples must be positive")
    result: dict[str, dict[str, RegressionMetrics]] = {}
    for regime_name, regime_samples in _regime_samples(samples).items():
        if len(regime_samples) < min_samples:
            continue
        result[regime_name] = _metrics(tuple(regime_samples))
    return result


def _regime_samples(
    samples: tuple[GreenLightSimulationSample, ...],
) -> dict[str, tuple[GreenLightSimulationSample, ...]]:
    return {
        "heating_on": tuple(sample for sample in samples if sample.heating_power_w_m2 > 1.0),
        "heating_off": tuple(sample for sample in samples if sample.heating_power_w_m2 <= 1.0),
        "roof_open": tuple(sample for sample in samples if sample.roof_opening > 0.01),
        "roof_closed": tuple(sample for sample in samples if sample.roof_opening <= 0.01),
        "screen_closed": tuple(sample for sample in samples if sample.screen_closure > 0.5),
        "screen_open": tuple(sample for sample in samples if sample.screen_closure <= 0.01),
        "lighting_on": tuple(sample for sample in samples if sample.lighting_power_w_m2 > 1.0),
        "lighting_off": tuple(sample for sample in samples if sample.lighting_power_w_m2 <= 1.0),
        "co2_injection_on": tuple(sample for sample in samples if sample.measured_co2_injection_signal > 0.0),
        "co2_injection_off": tuple(sample for sample in samples if sample.measured_co2_injection_signal == 0.0),
        "high_humidity": tuple(sample for sample in samples if sample.measured_relative_humidity_percent >= 85.0),
        "normal_humidity": tuple(sample for sample in samples if sample.measured_relative_humidity_percent < 85.0),
    }


def _regime_objective_score(
    regime_metrics: dict[str, dict[str, RegressionMetrics]],
    objective: GreenLightCalibrationObjective,
) -> float:
    if not regime_metrics:
        return 0.0
    scores = tuple(_metrics_objective_score(metrics, objective) for metrics in regime_metrics.values())
    return mean(scores)


def _residual_objective_score(
    summary: GreenLightResidualSummary,
    objective: GreenLightCalibrationObjective,
) -> float:
    if summary.sample_count == 0:
        return 0.0
    return (
        objective.heat_residual_weight * summary.heat_correction_w_m2.rms / objective.heat_residual_scale_w_m2
        + objective.vapour_residual_weight * summary.vapour_source_kg_m2_s.rms / objective.vapour_residual_scale_kg_m2_s
        + objective.co2_residual_weight * summary.co2_source_mg_m2_s.rms / objective.co2_residual_scale_mg_m2_s
    )


def _metrics_objective_score(
    metrics: dict[str, RegressionMetrics],
    objective: GreenLightCalibrationObjective,
) -> float:
    return (
        objective.temperature_weight * metrics["air_temperature_c"].rmse / objective.temperature_scale_c
        + objective.humidity_weight * metrics["relative_humidity_percent"].rmse / objective.humidity_scale_percent
        + objective.vapour_pressure_weight * metrics["vapour_pressure_pa"].rmse / objective.vapour_pressure_scale_pa
        + objective.co2_weight * metrics["co2_ppm"].rmse / objective.co2_scale_ppm
    )


def _append_regime_metrics_table(lines: list[str], regime_metrics: dict[str, dict[str, RegressionMetrics]]) -> None:
    if not regime_metrics:
        return
    lines.extend(
        [
            "",
            "## Operating Regime Diagnostics",
            "",
            "| Regime | Variable | Samples | RMSE | MAE | Bias | Mean observed | Mean simulated |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for regime_name, metrics_by_variable in regime_metrics.items():
        for variable, metrics in metrics_by_variable.items():
            lines.append(
                f"| `{regime_name}` | `{variable}` | {metrics.count} | {metrics.rmse:.3g} | "
                f"{metrics.mae:.3g} | {metrics.bias:.3g} | {metrics.mean_observed:.3g} | "
                f"{metrics.mean_predicted:.3g} |"
            )


def _append_dynamic_metrics_table(lines: list[str], dynamic_metrics: dict[str, DynamicRegressionMetrics]) -> None:
    if not dynamic_metrics:
        return
    lines.extend(
        [
            "",
            "## Dynamic Diagnostics",
            "",
            "| Variable | Level RMSE | Increment RMSE | Increment-rate RMSE h-1 | Final error | Drift day-1 | Max abs error |",
            "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for variable, metrics in dynamic_metrics.items():
        lines.append(
            f"| `{variable}` | {metrics.level.rmse:.3g} | {metrics.increments.rmse:.3g} | "
            f"{metrics.increment_rates_per_s.rmse * 3600.0:.3g} | {metrics.drift.final_error:.3g} | "
            f"{metrics.drift.drift_per_hour * 24.0:.3g} | {metrics.drift.max_abs_error:.3g} |"
        )

    window_rows = [
        (variable, window)
        for variable, metrics in dynamic_metrics.items()
        for window in metrics.windows
    ]
    if not window_rows:
        return
    lines.extend(
        [
            "",
            "### Horizon Windows",
            "",
            "| Variable | Window | Samples | RMSE | MAE | Bias |",
            "| --- | --- | ---: | ---: | ---: | ---: |",
        ]
    )
    for variable, window in window_rows:
        metrics = window.metrics
        lines.append(
            f"| `{variable}` | `{window.label}` | {metrics.count} | {metrics.rmse:.3g} | "
            f"{metrics.mae:.3g} | {metrics.bias:.3g} |"
        )


def _append_residual_attribution_table(lines: list[str], summary: GreenLightResidualSummary) -> None:
    if summary.sample_count == 0:
        return
    rows = (
        ("Heat correction", "W m-2", summary.heat_correction_w_m2),
        ("Vapour source", "kg m-2 s-1", summary.vapour_source_kg_m2_s),
        ("CO2 source", "mg m-2 s-1", summary.co2_source_mg_m2_s),
    )
    lines.extend(
        [
            "",
            "## Residual Attribution",
            "",
            "Equivalent hidden source terms inferred from measured minus simulated increments.",
            "Positive means the model is missing a source or underestimating a gain; negative means the model is missing a sink or overestimating a gain.",
            "",
            "| Term | Unit | Samples | Mean | Mean abs | RMS | Min | Max |",
            "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |",
        ]
    )
    for label, unit, stats in rows:
        lines.append(
            f"| {label} | `{unit}` | {stats.count} | {stats.mean:.3g} | {stats.mean_abs:.3g} | "
            f"{stats.rms:.3g} | {stats.minimum:.3g} | {stats.maximum:.3g} |"
        )


def _metrics_payload(regime_metrics: dict[str, dict[str, RegressionMetrics]]) -> dict[str, dict[str, dict[str, float]]]:
    return {
        regime: {
            variable: {
                "count": metrics.count,
                "rmse": metrics.rmse,
                "mae": metrics.mae,
                "bias": metrics.bias,
                "mean_observed": metrics.mean_observed,
                "mean_predicted": metrics.mean_predicted,
                "nrmse_mean_percent": metrics.nrmse_mean_percent,
            }
            for variable, metrics in metrics_by_variable.items()
        }
        for regime, metrics_by_variable in regime_metrics.items()
    }


__all__ = [
    "GREENLIGHT_CO2_CAPACITY_MG_M2_S",
    "GREENLIGHT_FLOOR_AREA_M2",
    "GreenLightCalibrationParameters",
    "GreenLightCalibrationSplitResult",
    "GreenLightCalibrationObjective",
    "GreenLightReplayCalibrationResult",
    "GreenLightResidualAttributionSample",
    "GreenLightResidualStats",
    "GreenLightResidualSummary",
    "GreenLightSimulationSample",
    "GreenLightValidationResult",
    "GreenLightFidelityTargets",
    "build_greenlight_project",
    "calibrate_and_validate_greenlight",
    "calibrate_greenlight_environment",
    "calibrate_greenlight_parameters",
    "calibrate_greenlight_replay",
    "choose_climate_parameters",
    "choose_co2_injection_duty_factor",
    "choose_condensation_multiplier",
    "choose_effective_envelope_u",
    "choose_pipe_heat_transfer_multiplier",
    "filter_greenlight_replay_records",
    "greenlight_dynamic_metrics",
    "greenlight_regime_metrics",
    "greenlight_residual_attribution",
    "greenlight_residual_summary",
    "simulate_greenlight_open_loop",
    "split_calibration_records",
    "validate_greenlight_with_parameters",
    "write_greenlight_calibration_split_report",
    "write_greenlight_replay_calibration_outputs",
    "write_greenlight_validation_outputs",
]
