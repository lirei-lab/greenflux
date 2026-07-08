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
from greenflux.constants import (
    DEFAULT_LATENT_HUMIDITY_CAPACITY_KG_M2_S,
    STANDARD_OUTDOOR_CO2_PPM,
    co2_mg_m3_to_ppm,
    co2_ppm_to_mg_m3,
    celsius_to_kelvin,
    kelvin_to_celsius,
)
from greenflux.equations.psychrometrics import (
    relative_humidity_from_vapour_pressure,
    saturated_vapour_pressure,
    water_vapour_pressure,
)
from greenflux.equipment.co2 import CO2DosingMemory
from greenflux.equipment.heating import PipeHeatingNetwork
from greenflux.equipment.sizing import capacity_per_floor_area
from greenflux.flows.mass_transfer import vapour_condensation_flow
from greenflux.io.calibration_data import CalibrationClimateRecord
from greenflux.projects.builder import build_greenhouse_unit, initial_greenhouse_unit_state
from greenflux.projects.schema import (
    CO2MixingDefinition,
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
from greenflux.simulators.scipy import ScipyIVPOptions
from greenflux.systems.greenhouse_unit import GreenhouseUnitFluxes, GreenhouseUnitInputs, GreenhouseUnitState
from greenflux.systems.greenhouse_unit_ode import simulate_greenhouse_unit_ivp


GREENLIGHT_FLOOR_AREA_M2 = 144.0
GREENLIGHT_CO2_TANK_CAPACITY_MG_S = 720.0
GREENLIGHT_CO2_CAPACITY_MG_M2_S = capacity_per_floor_area(
    GREENLIGHT_CO2_TANK_CAPACITY_MG_S,
    GREENLIGHT_FLOOR_AREA_M2,
)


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
    # tuned rather than left at the stale guess. See docs/model_structural_review.md.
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
    # loss. See docs/heat_balance_milestone.md (mechanism #3).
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


def _co2_setpoint_dose_mg_m2_s(
    *,
    gain_mg_m2_s_per_ppm: float,
    setpoint_co2_ppm: float,
    current_co2_mg_m3: float,
    capacity_mg_m2_s: float | None,
) -> float:
    """Controller-output floor on the CO2 injection INPUT (not a state-derivative clip).

    Single source of truth for the setpoint-tracking dose law shared by the explicit
    replay substep loop and the IVP input-schedule closure: a proportional dose toward
    the measured CO2 setpoint, floored at zero (never demand removal) and optionally
    clamped to the equipment capacity.
    """
    dose = gain_mg_m2_s_per_ppm * (setpoint_co2_ppm - co2_mg_m3_to_ppm(current_co2_mg_m3))
    dose = max(0.0, dose)
    if capacity_mg_m2_s is not None:
        dose = min(dose, capacity_mg_m2_s)
    return dose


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
    wind_pressure_coefficient: float = 0.09,
    co2_capacity_multiplier: float = 1.0,
    co2_ventilation_loss_multiplier: float = 1.0,
    co2_injection_timing_blend: float = 0.0,
    co2_pulse_gain: float = 0.0,
    co2_pulse_time_constant_s: float = 300.0,
    co2_local_volume_fraction: float = 1.0,
    co2_local_exchange_rate_s: float = 0.0,
    co2_local_injection_capture_fraction: float = 0.0,
    co2_sensor_global_weight: float = 1.0,
    dynamic_condensation_enabled: bool = False,
    cover_condensation_area_fraction: float = 1.0,
    cover_condensation_air_temperature_weight: float = 0.35,
    cover_condensation_time_constant_s: float = 1800.0,
    cover_condensation_heat_exchange_base_w_m2_k: float = 2.8,
    cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s: float = 1.2,
    co2_injection_duty_factor: float = 1.0,
    condensation_multiplier: float = 1.0,
    humidity_control_schedule: tuple[GreenLightHumidityControlCommand, ...] = (),
    dehumidifier_capacity_kg_m2_s: float = 0.0,
    fogging_capacity_kg_m2_s: float = 0.0,
    integration_substeps: int = 4,
    co2_injection_override_mg_m2_s: tuple[float, ...] | None = None,
    co2_setpoint_gain_mg_m2_s_per_ppm: float = 0.0,
    co2_setpoint_capacity_mg_m2_s: float | None = None,
    envelope_screen_insulation_factor: float = 0.0,
    ivp_options: ScipyIVPOptions | None = None,
) -> GreenLightValidationResult:
    if len(records) < 2:
        raise ValueError("at least two records are required")
    if integration_substeps < 1:
        raise ValueError("integration_substeps must be >= 1")
    if co2_setpoint_gain_mg_m2_s_per_ppm < 0.0:
        raise ValueError("co2_setpoint_gain_mg_m2_s_per_ppm must be non-negative")
    if not 0.0 <= envelope_screen_insulation_factor <= 1.0:
        raise ValueError("envelope_screen_insulation_factor must be in [0, 1]")
    project = project or build_greenlight_project(installation)
    project = _project_with_greenlight_calibration(
        project,
        effective_envelope_u_w_m2_k=effective_envelope_u_w_m2_k,
        vent_area_multiplier=vent_area_multiplier,
        vent_discharge_coefficient=vent_discharge_coefficient,
        vent_flow_resistance_coefficient=vent_flow_resistance_coefficient,
        wind_pressure_coefficient=wind_pressure_coefficient,
        co2_capacity_multiplier=co2_capacity_multiplier,
        co2_ventilation_loss_multiplier=co2_ventilation_loss_multiplier,
        co2_local_volume_fraction=co2_local_volume_fraction,
        co2_local_exchange_rate_s=co2_local_exchange_rate_s,
        co2_local_injection_capture_fraction=co2_local_injection_capture_fraction,
        co2_sensor_global_weight=co2_sensor_global_weight,
        dynamic_condensation_enabled=dynamic_condensation_enabled,
        cover_condensation_area_fraction=cover_condensation_area_fraction,
        cover_condensation_air_temperature_weight=cover_condensation_air_temperature_weight,
        cover_condensation_time_constant_s=cover_condensation_time_constant_s,
        cover_condensation_heat_exchange_base_w_m2_k=cover_condensation_heat_exchange_base_w_m2_k,
        cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s=cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s,
        dehumidifier_capacity_kg_m2_s=dehumidifier_capacity_kg_m2_s,
        fogging_capacity_kg_m2_s=fogging_capacity_kg_m2_s,
    )
    unit = build_greenhouse_unit(project)
    # Screen-dependent envelope loss (mechanism #3). Injected after the unit is
    # built so factor 0.0 leaves the unit byte-identical; step() reads
    # self.parameters afresh each step and no __init__ precompute depends on the
    # envelope loss, so reassigning parameters here is correct.
    if envelope_screen_insulation_factor:
        unit.parameters = replace(
            unit.parameters, envelope_screen_insulation_factor=envelope_screen_insulation_factor
        )
    state = initial_greenhouse_unit_state(
        project,
        air_temperature_c=_required(records[0].indoor_temperature_c, "indoor temperature"),
        relative_humidity_percent=_required(records[0].indoor_relative_humidity_percent, "indoor RH"),
        co2_ppm=_required(records[0].indoor_co2_ppm, "indoor CO2"),
    )

    samples: list[GreenLightSimulationSample] = []
    co2_memory = CO2DosingMemory(pulse_gain=co2_pulse_gain, time_constant_s=co2_pulse_time_constant_s)
    co2_memory_control = 0.0
    # WR-04: commands are keyed by exact float ``time_s`` and looked up below via
    # ``humidity_controls_by_time.get(next_record.time_s)``. This relies on a command's
    # ``time_s`` matching a record's ``time_s`` bit-for-bit; a non-matching float or a
    # duplicate record timestamp silently yields no command for that step. It is safe in
    # this codebase because schedule commands are deduped/validated (``_humidity_controls_by_time``
    # raises on duplicate ``time_s``) and replay record timestamps are unique per period.
    # Keying is left on exact time deliberately: switching to a step-index/tolerance match
    # would change which command applies on edge cases and perturb committed validation
    # numbers.
    humidity_controls_by_time = _humidity_controls_by_time(humidity_control_schedule)
    # Setpoint-tracking CO2 dosing (default off): the dataset only carries a
    # coarse binary dosing status, not the dosing flux, so binary replay produces
    # a structurally inverted CO2 (it is governed by photosynthesis + a 400 ppm
    # ventilation sink and falls when the sun is up, opposite to the controlled
    # greenhouse). When a gain is supplied, dose toward the measured CO2 setpoint
    # instead, bounded by the equipment capacity. CO2 is then a controlled-tracking
    # state, not a blind prediction.
    setpoint_dose_cap_mg_m2_s = co2_setpoint_capacity_mg_m2_s
    if co2_setpoint_gain_mg_m2_s_per_ppm > 0.0 and setpoint_dose_cap_mg_m2_s is None:
        setpoint_dose_cap_mg_m2_s = project.equipment_inventory().co2_source.dose(1.0).co2_flow_mg_m2_s
    # Per-interval IVP accumulators (stay zero/empty on the explicit path).
    ivp_solve_statuses: list[int] = []
    ivp_vapour_clips = 0
    ivp_co2_clips = 0
    ivp_local_co2_clips = 0
    ivp_moisture_buffer_clips = 0
    # Explicit-path supersaturation diagnostic (stays 0 on the IVP path, which absorbs
    # supersaturation through the smooth saturation-relaxation sink rather than a hard
    # clip). This sums the per-step ``vapour_pressure_supersaturation_clipping_pa`` flux
    # the explicit fixed-step path had to remove — a reported *_clipping_* diagnostic
    # (NOT a new clamp), exposed so the CAL-03 audit can read the explicit arm's
    # condensation-ringing magnitude symmetrically against the IVP arm.
    explicit_supersaturation_clip_total_pa = 0.0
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
        # Sub-step the interval so the stiff, state-dependent condensation and
        # pipe-heating terms re-evaluate against the evolving state instead of
        # being held at the start-of-interval value for the full 300 s. The
        # forcing (weather, actuator positions, CO2 dosing rate) is constant over
        # the record interval, so inputs are recomputed per sub-step but the only
        # things that move are the state-driven flows. With integration_substeps=1
        # this is identical to a single dt_s Euler step.
        # Per-interval forcing is piecewise-constant; only state-driven flows move.
        # The dose is computed from the LIVE state the integrator passes in, so the
        # CO2 setpoint controller is continuous and open-loop to the derivative —
        # set in the input schedule, never inside _greenhouse_unit_derivative_context
        # (WIRE-02, D-01). Both the explicit substep loop and the IVP closure build
        # inputs identically through this one function.
        def _interval_inputs(time_s: float, current_state: GreenhouseUnitState) -> GreenhouseUnitInputs:
            inputs = _inputs_from_record(
                project,
                record,
                current_state,
                pipe_heat_transfer_multiplier=pipe_heat_transfer_multiplier,
                ventilation_opening_scale=ventilation_opening_scale,
                co2_injection_duty_factor=co2_injection_duty_factor,
                co2_effective_signal=co2_memory_output.effective_control,
                condensation_multiplier=condensation_multiplier,
                humidity_control=humidity_controls_by_time.get(next_record.time_s),
            )
            # Experimental CO2 dosing-forcing overrides (diagnostic for the
            # measured-CO2 inversion). #2: replay a reconstructed injection flux;
            # #3: dose toward the measured CO2 setpoint with a proportional
            # controller, re-evaluated against the live state via the shared helper.
            if co2_injection_override_mg_m2_s is not None:
                inputs = replace(inputs, co2_injection_mg_m2_s=max(0.0, co2_injection_override_mg_m2_s[index]))
            elif co2_setpoint_gain_mg_m2_s_per_ppm > 0.0 and next_record.indoor_co2_ppm is not None:
                dose = _co2_setpoint_dose_mg_m2_s(
                    gain_mg_m2_s_per_ppm=co2_setpoint_gain_mg_m2_s_per_ppm,
                    setpoint_co2_ppm=next_record.indoor_co2_ppm,
                    current_co2_mg_m3=current_state.co2_mg_m3,
                    capacity_mg_m2_s=setpoint_dose_cap_mg_m2_s,
                )
                inputs = replace(inputs, co2_injection_mg_m2_s=dose)
            return inputs

        if ivp_options is not None:
            # WIRE-01 / D-02: one solve_ivp call per record interval, forcing held
            # constant per interval, full nine-state derivative. max_step_s = dt_s
            # keeps the step controller honest within the interval. Sample at the
            # interval end so the cadence (one sample per record) matches the
            # explicit path and the metrics format is identical (SC-1).
            prev_state = state
            ivp = simulate_greenhouse_unit_ivp(
                unit,
                initial_state=state,
                input_schedule=_interval_inputs,
                start_s=record.time_s,
                stop_s=next_record.time_s,
                t_eval_s=(next_record.time_s,),
                options=replace(ivp_options, max_step_s=dt_s),
            )
            state = ivp.final_state
            ivp_solve_statuses.append(ivp.ivp_result.status)
            ivp_vapour_clips += ivp.vapour_pressure_clipping_event_count
            ivp_co2_clips += ivp.co2_clipping_event_count
            ivp_local_co2_clips += ivp.local_co2_clipping_event_count
            ivp_moisture_buffer_clips += ivp.moisture_buffer_clipping_event_count
            # Recompute interval fluxes via one diagnostic unit.step (builder.py
            # pattern) so _sample_from_state is called unchanged (SC-1).
            inputs = _interval_inputs(record.time_s, prev_state)
            step = unit.step(prev_state, inputs, dt_s=dt_s, time_s=record.time_s)
        else:
            # Explicit fixed-step path (the deterministic dataset generator —
            # byte-for-byte unchanged, Pitfall 6). Sub-step the interval so the
            # stiff, state-dependent condensation and pipe-heating terms re-evaluate
            # against the evolving state. With integration_substeps=1 this is a
            # single dt_s Euler step.
            sub_dt_s = dt_s / integration_substeps
            inputs = None
            step = None
            for sub_index in range(integration_substeps):
                inputs = _interval_inputs(record.time_s + sub_index * sub_dt_s, state)
                step = unit.step(state, inputs, dt_s=sub_dt_s, time_s=record.time_s + sub_index * sub_dt_s)
                state = step.state
                explicit_supersaturation_clip_total_pa += step.fluxes.vapour_pressure_supersaturation_clipping_pa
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
        co2_local_volume_fraction=project.equipment.co2_mixing.local_volume_fraction,
        co2_local_exchange_rate_s=project.equipment.co2_mixing.exchange_rate_s,
        co2_local_injection_capture_fraction=project.equipment.co2_mixing.injection_capture_fraction,
        co2_sensor_global_weight=project.equipment.co2_mixing.sensor_global_weight,
        dynamic_condensation_enabled=project.envelope.cover_condensation_enabled,
        cover_condensation_area_fraction=project.envelope.cover_condensation_area_fraction,
        cover_condensation_air_temperature_weight=project.envelope.cover_condensation_air_temperature_weight,
        cover_condensation_time_constant_s=project.envelope.cover_condensation_time_constant_s,
        cover_condensation_heat_exchange_base_w_m2_k=project.envelope.cover_condensation_heat_exchange_base_w_m2_k,
        cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s=project.envelope.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s,
        co2_injection_duty_factor=co2_injection_duty_factor,
        condensation_multiplier=condensation_multiplier,
        samples=tuple(samples),
        metrics=metrics,
        ivp_solve_statuses=tuple(ivp_solve_statuses),
        ivp_vapour_pressure_clipping_event_count=ivp_vapour_clips,
        ivp_co2_clipping_event_count=ivp_co2_clips,
        ivp_local_co2_clipping_event_count=ivp_local_co2_clips,
        ivp_moisture_buffer_clipping_event_count=ivp_moisture_buffer_clips,
        explicit_vapour_pressure_supersaturation_clipping_total_pa=explicit_supersaturation_clip_total_pa,
    )


#: CAL-02 documented drift threshold: the IVP arm's OOS mean RMSE must stay within
#: 115% of the explicit arm's OOS mean RMSE (per Phase 5 success criterion 1).
IVP_DRIFT_RMSE_REL_TOL = 1.15

_DRIFT_VARIABLES = ("air_temperature_c", "relative_humidity_percent", "vapour_pressure_pa", "co2_ppm")


@dataclass(frozen=True)
class GreenLightIVPDriftCheck:
    """OOS mean-RMSE comparison of the explicit vs IVP replay arms (CAL-02)."""

    explicit_oos_rmse: dict[str, float]
    ivp_oos_rmse: dict[str, float]
    ratio: dict[str, float]
    within_115pct: bool


def _greenlight_open_loop_param_kwargs(
    parameters: GreenLightCalibrationParameters,
) -> dict[str, float | bool]:
    """Map calibration parameters onto simulate_greenlight_open_loop kwargs (names match)."""

    return {field: getattr(parameters, field) for field in GreenLightCalibrationParameters.__dataclass_fields__}


def _greenlight_oos_mean_rmse(
    oos_periods: tuple[tuple[CalibrationClimateRecord, ...], ...],
    parameters: GreenLightCalibrationParameters,
    *,
    installation: str,
    project: GreenhouseProject | None,
    ivp_options: ScipyIVPOptions | None,
) -> dict[str, float]:
    """Mean reported RMSE per variable over the OOS periods for a single arm."""

    series: dict[str, list[float]] = {name: [] for name in _DRIFT_VARIABLES}
    for period in oos_periods:
        result = simulate_greenlight_open_loop(
            period,
            installation=installation,
            project=project,
            ivp_options=ivp_options,
            **_greenlight_open_loop_param_kwargs(parameters),
        )
        for name in _DRIFT_VARIABLES:
            if name in result.metrics:
                series[name].append(result.metrics[name].rmse)
    return {name: mean(values) for name, values in series.items() if values}


def greenlight_ivp_drift_check(
    records: tuple[CalibrationClimateRecord, ...],
    parameters: GreenLightCalibrationParameters,
    *,
    installation: str,
    ivp_options: ScipyIVPOptions | None,
    period_days: float = 1.0,
    stride_days: float = 8.0,
    max_periods: int = 14,
    project: GreenhouseProject | None = None,
) -> GreenLightIVPDriftCheck:
    """Compare explicit vs IVP OOS mean RMSE and gate the 115% drift threshold (CAL-02).

    ``period[0]`` is treated as in-sample and ``period[1:]`` as out-of-sample (the
    ``audit_calibration_out_of_sample`` precedent). Two replay passes run over the same
    OOS split: one explicit (``ivp_options=None``) and one with the passed ``ivp_options``.
    The comparator only reads reported ``result.metrics[var].rmse`` values — no clipping
    guards are introduced here.
    """

    from greenflux.analysis.greenlight_period_windows import split_greenlight_records_into_periods

    periods = split_greenlight_records_into_periods(
        records,
        period_days=period_days,
        stride_days=stride_days,
        max_periods=max_periods,
    )
    oos_periods = periods[1:]
    explicit_oos_rmse = _greenlight_oos_mean_rmse(
        oos_periods, parameters, installation=installation, project=project, ivp_options=None
    )
    ivp_oos_rmse = _greenlight_oos_mean_rmse(
        oos_periods, parameters, installation=installation, project=project, ivp_options=ivp_options
    )
    ratio = {
        name: (ivp_oos_rmse[name] / explicit_oos_rmse[name]) if explicit_oos_rmse[name] > 0.0 else 0.0
        for name in explicit_oos_rmse
        if name in ivp_oos_rmse
    }
    within_115pct = all(
        ivp_oos_rmse[name] <= IVP_DRIFT_RMSE_REL_TOL * explicit_oos_rmse[name]
        for name in explicit_oos_rmse
        if name in ivp_oos_rmse
    )
    return GreenLightIVPDriftCheck(
        explicit_oos_rmse=explicit_oos_rmse,
        ivp_oos_rmse=ivp_oos_rmse,
        ratio=ratio,
        within_115pct=within_115pct,
    )


def _project_with_greenlight_calibration(
    project: GreenhouseProject,
    *,
    effective_envelope_u_w_m2_k: float | None,
    vent_area_multiplier: float,
    vent_discharge_coefficient: float | None,
    vent_flow_resistance_coefficient: float,
    wind_pressure_coefficient: float,
    co2_capacity_multiplier: float,
    co2_ventilation_loss_multiplier: float,
    co2_local_volume_fraction: float,
    co2_local_exchange_rate_s: float,
    co2_local_injection_capture_fraction: float,
    co2_sensor_global_weight: float,
    dynamic_condensation_enabled: bool,
    cover_condensation_area_fraction: float,
    cover_condensation_air_temperature_weight: float,
    cover_condensation_time_constant_s: float,
    cover_condensation_heat_exchange_base_w_m2_k: float,
    cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s: float,
    dehumidifier_capacity_kg_m2_s: float,
    fogging_capacity_kg_m2_s: float,
) -> GreenhouseProject:
    if vent_area_multiplier <= 0.0:
        raise ValueError("vent_area_multiplier must be positive")
    if vent_flow_resistance_coefficient < 0.0:
        raise ValueError("vent_flow_resistance_coefficient must be non-negative")
    if co2_capacity_multiplier < 0.0:
        raise ValueError("co2_capacity_multiplier must be non-negative")
    if co2_ventilation_loss_multiplier < 0.0:
        raise ValueError("co2_ventilation_loss_multiplier must be non-negative")
    if dehumidifier_capacity_kg_m2_s < 0.0:
        raise ValueError("dehumidifier_capacity_kg_m2_s must be non-negative")
    if fogging_capacity_kg_m2_s < 0.0:
        raise ValueError("fogging_capacity_kg_m2_s must be non-negative")
    co2_mixing = CO2MixingDefinition(
        local_volume_fraction=co2_local_volume_fraction,
        exchange_rate_s=co2_local_exchange_rate_s,
        injection_capture_fraction=co2_local_injection_capture_fraction,
        sensor_global_weight=co2_sensor_global_weight,
    )
    co2_mixing.validate()
    calibrated_envelope = replace(
        project.envelope,
        cover_condensation_enabled=dynamic_condensation_enabled,
        cover_condensation_area_fraction=cover_condensation_area_fraction,
        cover_condensation_air_temperature_weight=cover_condensation_air_temperature_weight,
        cover_condensation_time_constant_s=cover_condensation_time_constant_s,
        cover_condensation_heat_exchange_base_w_m2_k=cover_condensation_heat_exchange_base_w_m2_k,
        cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s=cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s,
    )
    calibrated_envelope.validate()
    ventilation = project.equipment.ventilation
    calibrated_roof_ratio = ventilation.effective_roof_to_floor_area_ratio(
        floor_area_m2=project.geometry.floor_area_m2,
    ) * vent_area_multiplier
    calibrated_project = replace(
        project,
        envelope=calibrated_envelope,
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
                wind_pressure_coefficient=wind_pressure_coefficient,
            ),
            co2=replace(
                project.equipment.co2,
                capacity_multiplier=co2_capacity_multiplier,
                ventilation_loss_multiplier=co2_ventilation_loss_multiplier,
            ),
            co2_mixing=co2_mixing,
            humidity=replace(
                project.equipment.humidity,
                dehumidifier_capacity_kg_m2_s=dehumidifier_capacity_kg_m2_s,
                fogging_capacity_kg_m2_s=fogging_capacity_kg_m2_s,
            ),
        ),
    )
    if effective_envelope_u_w_m2_k is None:
        return calibrated_project
    return replace(
        calibrated_project,
        envelope=replace(
            calibrated_envelope,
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
    project: GreenhouseProject | None = None,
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
                    project=project,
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
    project: GreenhouseProject | None = None,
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
            project=project,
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
    project: GreenhouseProject | None = None,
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
            project=project,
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
    project: GreenhouseProject | None = None,
) -> GreenLightCalibrationParameters:
    pipe_multiplier, envelope_u, ventilation_scale = choose_climate_parameters(
        records, installation=installation, project=project
    )
    co2_duty = choose_co2_injection_duty_factor(
        records,
        installation=installation,
        project=project,
        pipe_heat_transfer_multiplier=pipe_multiplier,
        effective_envelope_u_w_m2_k=envelope_u,
        ventilation_opening_scale=ventilation_scale,
    )
    condensation = choose_condensation_multiplier(
        records,
        installation=installation,
        project=project,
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
    candidate_co2_mixing_parameters: tuple[tuple[float, float, float, float], ...] = (
        (1.0, 0.0, 0.0, 1.0),
        (0.25, 0.001, 0.3, 0.0),
        (0.5, 0.001, 0.3, 0.0),
        (0.25, 0.003, 0.3, 0.25),
        (0.25, 0.01, 0.1, 0.75),
    ),
    candidate_cover_condensation_parameters: tuple[tuple[bool, float, float, float, float, float], ...] = (
        (False, 1.0, 0.35, 1800.0, 2.8, 1.2),
        (True, 0.6, 0.25, 900.0, 2.8, 1.2),
        (True, 1.0, 0.35, 1800.0, 2.8, 1.2),
        (True, 1.0, 0.2, 3600.0, 3.5, 1.6),
    ),
    use_scipy: bool = True,
    scipy_max_evaluations: int = 240,
    project: GreenhouseProject | None = None,
) -> GreenLightReplayCalibrationResult:
    """Fit environmental replay parameters with a joint physical objective.

    ``project`` lets the caller drive every trial simulation with a specific
    project (e.g. one with the canopy energy node enabled), so the heat budget is
    re-fitted around that structural change rather than the default model.
    """

    if rounds < 1:
        raise ValueError("rounds must be at least one")
    _require_candidates("candidate pipe multipliers", candidate_pipe_multipliers)
    _require_candidates("candidate envelope U values", candidate_u_w_m2_k)
    _require_candidates("candidate ventilation scales", candidate_ventilation_scales)
    _require_candidates("candidate CO2 duty factors", candidate_co2_duty_factors)
    _require_candidates("candidate condensation multipliers", candidate_condensation_multipliers)
    _require_co2_mixing_candidates(candidate_co2_mixing_parameters)
    _require_cover_condensation_candidates(candidate_cover_condensation_parameters)

    valid_records, dropped_count = filter_greenlight_replay_records(records)
    if len(valid_records) < 3:
        raise ValueError("at least three valid GreenLight replay records are required")

    objective = objective or GreenLightCalibrationObjective(
        vapour_pressure_weight=1.0,
        heat_residual_weight=0.15,
        vapour_residual_weight=0.15,
        co2_residual_weight=0.15,
    )
    parameters = initial_parameters or calibrate_greenlight_parameters(
        valid_records, installation=installation, project=project
    )
    validation = validate_greenlight_with_parameters(
        valid_records, parameters, installation=installation, project=project
    )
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
                    project=project,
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
        selected_parameters = parameters
        selected_validation = validation
        selected_score = best_score
        for candidate in candidate_co2_mixing_parameters:
            trial_parameters = replace(parameters, **_co2_mixing_candidate_fields(candidate))
            trial_validation = validate_greenlight_with_parameters(
                valid_records,
                trial_parameters,
                installation=installation,
                project=project,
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
            history.append((f"round_{round_index + 1}.co2_local_mixing", best_score, parameters))
        selected_parameters = parameters
        selected_validation = validation
        selected_score = best_score
        for candidate in candidate_cover_condensation_parameters:
            trial_parameters = replace(parameters, **_cover_condensation_candidate_fields(candidate))
            trial_validation = validate_greenlight_with_parameters(
                valid_records,
                trial_parameters,
                installation=installation,
                project=project,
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
            history.append((f"round_{round_index + 1}.cover_condensation", best_score, parameters))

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
                project=project,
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
                validation = validate_greenlight_with_parameters(
                    valid_records, parameters, installation=installation, project=project
                )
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
    project: GreenhouseProject | None = None,
) -> GreenLightValidationResult:
    return simulate_greenlight_open_loop(
        records,
        installation=installation,
        project=project,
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
        co2_local_volume_fraction=parameters.co2_local_volume_fraction,
        co2_local_exchange_rate_s=parameters.co2_local_exchange_rate_s,
        co2_local_injection_capture_fraction=parameters.co2_local_injection_capture_fraction,
        co2_sensor_global_weight=parameters.co2_sensor_global_weight,
        dynamic_condensation_enabled=parameters.dynamic_condensation_enabled,
        cover_condensation_area_fraction=parameters.cover_condensation_area_fraction,
        cover_condensation_air_temperature_weight=parameters.cover_condensation_air_temperature_weight,
        cover_condensation_time_constant_s=parameters.cover_condensation_time_constant_s,
        cover_condensation_heat_exchange_base_w_m2_k=parameters.cover_condensation_heat_exchange_base_w_m2_k,
        cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s=parameters.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s,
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
    project: GreenhouseProject | None = None,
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
            "co2_local_volume_fraction",
            parameters.co2_local_volume_fraction,
            lower_bound=0.05,
            upper_bound=1.0,
        ),
        BoundedParameter(
            "co2_local_exchange_rate_s",
            parameters.co2_local_exchange_rate_s,
            lower_bound=0.0,
            upper_bound=0.03,
        ),
        BoundedParameter(
            "co2_local_injection_capture_fraction",
            parameters.co2_local_injection_capture_fraction,
            lower_bound=0.0,
            upper_bound=1.0,
        ),
        BoundedParameter(
            "co2_sensor_global_weight",
            parameters.co2_sensor_global_weight,
            lower_bound=0.0,
            upper_bound=1.0,
        ),
        BoundedParameter(
            "condensation_multiplier",
            parameters.condensation_multiplier,
            lower_bound=0.0,
            upper_bound=4.0,
        ),
        BoundedParameter(
            "dynamic_condensation_enabled",
            1.0 if parameters.dynamic_condensation_enabled else 0.0,
            lower_bound=0.0,
            upper_bound=1.0,
        ),
        BoundedParameter(
            "cover_condensation_area_fraction",
            parameters.cover_condensation_area_fraction,
            lower_bound=0.05,
            upper_bound=1.0,
        ),
        BoundedParameter(
            "cover_condensation_air_temperature_weight",
            parameters.cover_condensation_air_temperature_weight,
            lower_bound=0.0,
            upper_bound=0.8,
        ),
        BoundedParameter(
            "cover_condensation_time_constant_s",
            parameters.cover_condensation_time_constant_s,
            lower_bound=300.0,
            upper_bound=7200.0,
        ),
        BoundedParameter(
            "cover_condensation_heat_exchange_base_w_m2_k",
            parameters.cover_condensation_heat_exchange_base_w_m2_k,
            lower_bound=0.5,
            upper_bound=8.0,
        ),
        BoundedParameter(
            "cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s",
            parameters.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s,
            lower_bound=0.0,
            upper_bound=3.5,
        ),
    )

    def score(values: dict[str, float]) -> float:
        trial_parameters = _greenlight_parameters_from_dict(values)
        trial_validation = validate_greenlight_with_parameters(
            records, trial_parameters, installation=installation, project=project
        )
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
        co2_local_volume_fraction=values.get("co2_local_volume_fraction", 1.0),
        co2_local_exchange_rate_s=values.get("co2_local_exchange_rate_s", 0.0),
        co2_local_injection_capture_fraction=values.get("co2_local_injection_capture_fraction", 0.0),
        co2_sensor_global_weight=values.get("co2_sensor_global_weight", 1.0),
        dynamic_condensation_enabled=values.get("dynamic_condensation_enabled", 0.0) >= 0.5,
        cover_condensation_area_fraction=values.get("cover_condensation_area_fraction", 1.0),
        cover_condensation_air_temperature_weight=values.get("cover_condensation_air_temperature_weight", 0.35),
        cover_condensation_time_constant_s=values.get("cover_condensation_time_constant_s", 1800.0),
        cover_condensation_heat_exchange_base_w_m2_k=values.get("cover_condensation_heat_exchange_base_w_m2_k", 2.8),
        cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s=values.get(
            "cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s",
            1.2,
        ),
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
        "parameters": _greenlight_parameters_payload(result.parameters),
        "score_history": [
            {
                "step": step,
                "score": score,
                "parameters": _greenlight_parameters_payload(parameters),
            }
            for step, score, parameters in result.score_history
        ],
        "regime_metrics": _metrics_payload(result.validation.regime_metrics()),
        "residual_attribution": result.validation.residual_summary().as_dict(),
    }
    parameters_path.write_text(json.dumps(parameters_payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    _write_replay_calibration_report(result, report_path, validation_csv=csv_path)
    return parameters_path, report_path, csv_path


def _greenlight_parameters_payload(parameters: GreenLightCalibrationParameters) -> dict[str, float | bool | None]:
    return {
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
        "co2_local_volume_fraction": parameters.co2_local_volume_fraction,
        "co2_local_exchange_rate_s": parameters.co2_local_exchange_rate_s,
        "co2_local_injection_capture_fraction": parameters.co2_local_injection_capture_fraction,
        "co2_sensor_global_weight": parameters.co2_sensor_global_weight,
        "dynamic_condensation_enabled": parameters.dynamic_condensation_enabled,
        "cover_condensation_area_fraction": parameters.cover_condensation_area_fraction,
        "cover_condensation_air_temperature_weight": parameters.cover_condensation_air_temperature_weight,
        "cover_condensation_time_constant_s": parameters.cover_condensation_time_constant_s,
        "cover_condensation_heat_exchange_base_w_m2_k": parameters.cover_condensation_heat_exchange_base_w_m2_k,
        "cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s": (
            parameters.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s
        ),
        "co2_injection_duty_factor": parameters.co2_injection_duty_factor,
        "condensation_multiplier": parameters.condensation_multiplier,
    }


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
    humidity_controls_path = output_path / "humidity_control_inference.csv"
    report_path = output_path / "report.md"
    plot_path = output_path / "comparison.png"
    _write_samples_csv(result.samples, csv_path)
    _write_residuals_csv(result.residual_attribution(), residuals_path)
    _write_humidity_control_inference_csv(result.humidity_control_inference(), humidity_controls_path)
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
    humidity_control: GreenLightHumidityControlCommand | None = None,
) -> GreenhouseUnitInputs:
    if co2_effective_signal < 0.0:
        raise ValueError("co2_effective_signal must be non-negative")
    inventory = project.equipment_inventory()
    roof_opening = _fraction(ventilation_opening_scale * mean(_defined(record.vent_lee_percent, record.vent_wind_percent)) / 100.0)
    screen_closure = _fraction(max(_defined(record.energy_screen_percent, record.blackout_screen_percent), default=0.0) / 100.0)
    lighting_fraction = _fraction((_required(record.lighting_percent, "lighting percent")) / 100.0)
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
        outside_temperature_k=celsius_to_kelvin(_required(record.outside_temperature_c, "outside temperature")),
        outside_relative_humidity_percent=_required(record.outside_relative_humidity_percent, "outside RH"),
        outside_co2_mg_m3=co2_ppm_to_mg_m3(STANDARD_OUTDOOR_CO2_PPM),
        wind_speed_m_s=max(0.0, record.wind_speed_m_s or 0.0),
        global_radiation_w_m2=max(0.0, record.global_radiation_w_m2 or 0.0),
        roof_opening=roof_opening,
        screen_closure=screen_closure,
        heating_power_w_m2=heating_power,
        lighting_power_w_m2=project.equipment.lighting.installed_power_w_m2 * lighting_fraction,
        co2_injection_mg_m2_s=co2_injection,
        vapour_sink_kg_m2_s=vapour_condensation,
        cover_condensation_exposure_fraction=1.0 - screen_closure * project.envelope.screen_heat_loss_reduction,
        dehumidifier_control=humidity_control.dehumidifier_control if humidity_control is not None else 0.0,
        fogging_control=humidity_control.fogging_control if humidity_control is not None else 0.0,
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
    air_temperature_c = kelvin_to_celsius(state.air_temperature_k)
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
            pipe_temperature_k=celsius_to_kelvin(record.pipe_low_temperature_c),
            air_temperature_k=air_temperature_k,
        ).heat_flux_w_m2
    if record.pipe_grow_temperature_c is not None:
        grow = PipeHeatingNetwork.greenlight_grow_pipe(
            floor_area_m2=floor_area_m2,
            heat_transfer_multiplier=pipe_heat_transfer_multiplier,
        )
        heat_flux += grow.heat_output(
            pipe_temperature_k=celsius_to_kelvin(record.pipe_grow_temperature_c),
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
    simulated_temperature_c = kelvin_to_celsius(state.air_temperature_k)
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
        simulated_co2_ppm=co2_mg_m3_to_ppm(fluxes.sensor_co2_mg_m3),
        roof_opening=inputs.roof_opening,
        screen_closure=inputs.screen_closure,
        lighting_power_w_m2=inputs.lighting_power_w_m2,
        heating_power_w_m2=inputs.heating_power_w_m2,
        measured_co2_injection_signal=1.0 if record.co2_injection == 1.0 else 0.0,
        co2_injection_mg_m2_s=inputs.co2_injection_mg_m2_s,
        vapour_condensation_kg_m2_s=(
            inputs.vapour_sink_kg_m2_s
            + fluxes.dehumidifier_vapour_removed_kg_m2_s
            + fluxes.cover_condensation_kg_m2_s
            + fluxes.screen_condensation_kg_m2_s
            + fluxes.floor_condensation_kg_m2_s
        ),
        simulated_global_co2_ppm=co2_mg_m3_to_ppm(state.co2_mg_m3),
        crop_lai=crop_lai,
        crop_buffer_g_m2=state.crop.buffer_mg_m2 / 1000.0,
        crop_leaf_g_m2=state.crop.leaf_mg_m2 / 1000.0,
        crop_stem_g_m2=state.crop.stem_mg_m2 / 1000.0,
        crop_fruit_g_m2=float(state.crop.fruit.fruit_biomass_mg_m2.sum()) / 1000.0,
        crop_harvested_g_m2=state.crop.harvested_mg_m2 / 1000.0,
        crop_transpiration_kg_m2_s=fluxes.crop_transpiration_kg_m2_s,
        crop_co2_exchange_mg_m2_s=fluxes.crop_co2_exchange_mg_m2_s,
        dehumidifier_control=inputs.dehumidifier_control,
        fogging_control=inputs.fogging_control,
        dehumidifier_vapour_removed_kg_m2_s=fluxes.dehumidifier_vapour_removed_kg_m2_s,
        fogging_vapour_added_kg_m2_s=fluxes.fogging_vapour_added_kg_m2_s,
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


def _write_humidity_control_inference_csv(samples: tuple[GreenLightHumidityControlInferenceSample, ...], path: Path) -> None:
    fieldnames = tuple(GreenLightHumidityControlInferenceSample.__dataclass_fields__)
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
        f"- CO2 local volume fraction: {result.co2_local_volume_fraction:.3g}",
        f"- CO2 local exchange rate: {result.co2_local_exchange_rate_s:.3g} s-1",
        f"- CO2 local injection capture fraction: {result.co2_local_injection_capture_fraction:.3g}",
        f"- CO2 sensor global weight: {result.co2_sensor_global_weight:.3g}",
        f"- Dynamic cover condensation enabled: {result.dynamic_condensation_enabled}",
        f"- Cover condensation area fraction: {result.cover_condensation_area_fraction:.3g}",
        f"- Cover condensation air temperature weight: {result.cover_condensation_air_temperature_weight:.3g}",
        f"- Cover condensation time constant: {result.cover_condensation_time_constant_s:.3g} s",
        f"- Cover condensation base heat exchange: {result.cover_condensation_heat_exchange_base_w_m2_k:.3g} W m-2 K-1",
        f"- Cover condensation wind heat exchange gain: {result.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s:.3g} W m-2 K-1 per m s-1",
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
    _append_humidity_control_inference_table(lines, result.humidity_control_inference())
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
        f"- CO2 local volume fraction: {result.parameters.co2_local_volume_fraction:.3g}",
        f"- CO2 local exchange rate: {result.parameters.co2_local_exchange_rate_s:.3g} s-1",
        f"- CO2 local injection capture fraction: {result.parameters.co2_local_injection_capture_fraction:.3g}",
        f"- CO2 sensor global weight: {result.parameters.co2_sensor_global_weight:.3g}",
        f"- Dynamic cover condensation enabled: {result.parameters.dynamic_condensation_enabled}",
        f"- Cover condensation area fraction: {result.parameters.cover_condensation_area_fraction:.3g}",
        f"- Cover condensation air temperature weight: {result.parameters.cover_condensation_air_temperature_weight:.3g}",
        f"- Cover condensation time constant: {result.parameters.cover_condensation_time_constant_s:.3g} s",
        f"- Cover condensation base heat exchange: {result.parameters.cover_condensation_heat_exchange_base_w_m2_k:.3g} W m-2 K-1",
        f"- Cover condensation wind heat exchange gain: {result.parameters.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s:.3g} W m-2 K-1 per m s-1",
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


def _require_co2_mixing_candidates(candidates: tuple[tuple[float, float, float, float], ...]) -> None:
    if not candidates:
        raise ValueError("candidate CO2 mixing parameters must not be empty")
    for candidate in candidates:
        CO2MixingDefinition(
            local_volume_fraction=candidate[0],
            exchange_rate_s=candidate[1],
            injection_capture_fraction=candidate[2],
            sensor_global_weight=candidate[3],
        ).validate()


def _require_cover_condensation_candidates(candidates: tuple[tuple[bool, float, float, float, float, float], ...]) -> None:
    if not candidates:
        raise ValueError("candidate cover condensation parameters must not be empty")
    for candidate in candidates:
        envelope = build_greenlight_project("HPS").envelope
        replace(envelope, **_cover_condensation_envelope_candidate_fields(candidate)).validate()


def _humidity_controls_by_time(
    schedule: tuple[GreenLightHumidityControlCommand, ...],
) -> dict[float, GreenLightHumidityControlCommand]:
    by_time: dict[float, GreenLightHumidityControlCommand] = {}
    for command in schedule:
        if command.time_s in by_time:
            raise ValueError(f"duplicate humidity control command at time_s={command.time_s:g}")
        by_time[command.time_s] = command
    return by_time


def _co2_mixing_candidate_fields(candidate: tuple[float, float, float, float]) -> dict[str, float]:
    return {
        "co2_local_volume_fraction": candidate[0],
        "co2_local_exchange_rate_s": candidate[1],
        "co2_local_injection_capture_fraction": candidate[2],
        "co2_sensor_global_weight": candidate[3],
    }


def _cover_condensation_candidate_fields(candidate: tuple[bool, float, float, float, float, float]) -> dict[str, float | bool]:
    return {
        "dynamic_condensation_enabled": candidate[0],
        "cover_condensation_area_fraction": candidate[1],
        "cover_condensation_air_temperature_weight": candidate[2],
        "cover_condensation_time_constant_s": candidate[3],
        "cover_condensation_heat_exchange_base_w_m2_k": candidate[4],
        "cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s": candidate[5],
    }


def _cover_condensation_envelope_candidate_fields(candidate: tuple[bool, float, float, float, float, float]) -> dict[str, float | bool]:
    return {
        "cover_condensation_enabled": candidate[0],
        "cover_condensation_area_fraction": candidate[1],
        "cover_condensation_air_temperature_weight": candidate[2],
        "cover_condensation_time_constant_s": candidate[3],
        "cover_condensation_heat_exchange_base_w_m2_k": candidate[4],
        "cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s": candidate[5],
    }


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
            f"- CO2 local volume fraction: {result.parameters.co2_local_volume_fraction:.3g}",
            f"- CO2 local exchange rate: {result.parameters.co2_local_exchange_rate_s:.3g} s-1",
            f"- CO2 local injection capture fraction: {result.parameters.co2_local_injection_capture_fraction:.3g}",
            f"- CO2 sensor global weight: {result.parameters.co2_sensor_global_weight:.3g}",
            f"- Dynamic cover condensation enabled: {result.parameters.dynamic_condensation_enabled}",
            f"- Cover condensation area fraction: {result.parameters.cover_condensation_area_fraction:.3g}",
            f"- Cover condensation air temperature weight: {result.parameters.cover_condensation_air_temperature_weight:.3g}",
            f"- Cover condensation time constant: {result.parameters.cover_condensation_time_constant_s:.3g} s",
            f"- Cover condensation base heat exchange: {result.parameters.cover_condensation_heat_exchange_base_w_m2_k:.3g} W m-2 K-1",
            f"- Cover condensation wind heat exchange gain: {result.parameters.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s:.3g} W m-2 K-1 per m s-1",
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
                "| Step | Score | Pipe multiplier | Effective U | Opening gain | Area multiplier | Cd | Flow resistance | CO2 capacity | CO2 vent loss | CO2 timing | CO2 pulse gain | CO2 pulse tau | CO2 local volume | CO2 local exchange | CO2 local capture | CO2 sensor global | Dynamic condensation | Cover area | Cover air weight | Cover tau | Cover h base | Cover h wind | CO2 duty | Condensation |",
                "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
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
                f"{parameters.co2_local_volume_fraction:.3g} | {parameters.co2_local_exchange_rate_s:.3g} | "
                f"{parameters.co2_local_injection_capture_fraction:.3g} | {parameters.co2_sensor_global_weight:.3g} | "
                f"{parameters.dynamic_condensation_enabled} | {parameters.cover_condensation_area_fraction:.3g} | "
                f"{parameters.cover_condensation_air_temperature_weight:.3g} | "
                f"{parameters.cover_condensation_time_constant_s:.3g} | "
                f"{parameters.cover_condensation_heat_exchange_base_w_m2_k:.3g} | "
                f"{parameters.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s:.3g} | "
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


def greenlight_regime_sample_counts(
    samples: tuple[GreenLightSimulationSample, ...],
) -> dict[str, int]:
    """Return sample counts for each operating regime."""

    return {regime: len(regime_samples) for regime, regime_samples in _regime_samples(samples).items()}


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


def _append_humidity_control_inference_table(
    lines: list[str],
    schedule: tuple[GreenLightHumidityControlInferenceSample, ...],
) -> None:
    if not schedule:
        return
    dehumidification = tuple(sample.inferred_dehumidification_kg_m2_s for sample in schedule)
    fogging = tuple(sample.inferred_fogging_kg_m2_s for sample in schedule)
    unexplained_sink = tuple(sample.unexplained_vapour_sink_kg_m2_s for sample in schedule)
    unexplained_source = tuple(sample.unexplained_vapour_source_kg_m2_s for sample in schedule)
    dehumidifier_steps = sum(1 for value in dehumidification if value > 0.0)
    fogging_steps = sum(1 for value in fogging if value > 0.0)
    lines.extend(
        [
            "",
            "## Hidden Humidity-Control Inference",
            "",
            "Equivalent controls inferred from vapour residuals using bounded nominal equipment capacity.",
            "This is a diagnostic schedule, not an input used by the open-loop replay.",
            "",
            "| Signal | Active steps | Mean kg m-2 s-1 | Max kg m-2 s-1 | Unexplained mean kg m-2 s-1 |",
            "| --- | ---: | ---: | ---: | ---: |",
            (
                f"| Dehumidification | {dehumidifier_steps} | {mean(dehumidification):.3g} | "
                f"{max(dehumidification):.3g} | {mean(unexplained_sink):.3g} |"
            ),
            (
                f"| Fogging/misting | {fogging_steps} | {mean(fogging):.3g} | "
                f"{max(fogging):.3g} | {mean(unexplained_source):.3g} |"
            ),
        ]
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
    "IVP_DRIFT_RMSE_REL_TOL",
    "GreenLightCalibrationParameters",
    "GreenLightCalibrationSplitResult",
    "GreenLightCalibrationObjective",
    "GreenLightIVPDriftCheck",
    "GreenLightReplayCalibrationResult",
    "GreenLightHumidityControlCommand",
    "GreenLightHumidityControlInferenceSample",
    "GreenLightResidualAttributionSample",
    "GreenLightResidualStats",
    "GreenLightResidualSummary",
    "GreenLightSimulationSample",
    "GreenLightValidationResult",
    "GreenLightFidelityTargets",
    "build_greenlight_project",
    "greenlight_ivp_drift_check",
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
    "greenlight_regime_sample_counts",
    "infer_greenlight_humidity_control_schedule",
    "load_greenlight_humidity_control_schedule",
    "greenlight_residual_attribution",
    "greenlight_residual_summary",
    "simulate_greenlight_open_loop",
    "split_calibration_records",
    "validate_greenlight_with_parameters",
    "write_greenlight_calibration_split_report",
    "write_greenlight_replay_calibration_outputs",
    "write_greenlight_validation_outputs",
]
