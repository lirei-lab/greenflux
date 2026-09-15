"""Project-level greenhouse definitions."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, fields, is_dataclass
from typing import Any

from greenflux.assets import Greenhouse, GreenhouseZone, Illumination, ThermalScreen
from greenflux.config import SimulationConfig
from greenflux.constants import (
    DEFAULT_DEHUMIDIFIER_ELECTRIC_POWER_W_PER_KG_S,
    DEFAULT_DEHUMIDIFIER_SENSIBLE_HEAT_FRACTION,
    DEFAULT_FOGGING_PUMP_POWER_W_PER_KG_S,
    WATER_VAPOUR_GAS_CONSTANT_J_KG_K,
    celsius_to_kelvin,
)
from greenflux.crop.fruit_development import FruitDevelopmentParameters
from greenflux.crop.parameters import TomatoCropParameters
from greenflux.equipment.co2 import CO2LocalMixing, CO2Tank, FlueGasCO2Source
from greenflux.equipment.envelope import EnvelopeAssembly, EnvelopeBoundary
from greenflux.equipment.humidity import CondensationSurface, Dehumidifier, FoggingSystem
from greenflux.equipment.irrigation import DripperLine, FertigationSolution
from greenflux.equipment.lighting import LampFixture
from greenflux.equipment.screens import MovableScreen, ScreenMaterial
from greenflux.equipment.ventilation import FanVentilator, InfiltrationLeakage, RoofVent
from greenflux.systems.greenhouse_1 import Greenhouse1EmpiricalCoefficients, Greenhouse1Parameters
from greenflux.systems.greenhouse_unit import (
    VAPOUR_CAPACITY_REFERENCE_TEMPERATURE_K,
    GreenhouseUnitParameters,
)


@dataclass(frozen=True)
class WeatherFileDefinition:
    path: str
    file_type: str = "epw"
    coerce_year: int | None = None

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "WeatherFileDefinition":
        return _dataclass_from_mapping(cls, mapping)

    def validate(self) -> None:
        if not self.path:
            raise ValueError("weather.path must not be empty")
        if self.file_type not in {"epw", "tmy3"}:
            raise ValueError("weather.file_type must be epw or tmy3")


@dataclass(frozen=True)
class SiteDefinition:
    name: str
    latitude_deg: float | None = None
    longitude_deg: float | None = None
    elevation_m: float | None = None
    timezone: str = "UTC"
    weather_source: str | None = None
    weather_file: WeatherFileDefinition | None = None

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "SiteDefinition":
        values = dict(mapping)
        weather_file = values.pop("weather_file", None)
        return cls(
            weather_file=WeatherFileDefinition.from_mapping(dict(weather_file)) if weather_file is not None else None,
            **_reject_unknown(cls, values),
        )

    def validate(self) -> None:
        if not self.name:
            raise ValueError("site.name must not be empty")
        if self.latitude_deg is not None and not -90.0 <= self.latitude_deg <= 90.0:
            raise ValueError("site.latitude_deg must be in [-90, 90]")
        if self.longitude_deg is not None and not -180.0 <= self.longitude_deg <= 180.0:
            raise ValueError("site.longitude_deg must be in [-180, 180]")
        if self.weather_file is not None:
            self.weather_file.validate()


@dataclass(frozen=True)
class GreenhouseGeometryDefinition:
    floor_area_m2: float
    gutter_height_m: float = 4.0
    roof_height_m: float | None = None
    zone_count: int = 1
    cover_slope_rad: float | None = None
    span_count: int | None = None
    bay_count: int | None = None

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "GreenhouseGeometryDefinition":
        return _dataclass_from_mapping(cls, mapping)

    @property
    def effective_height_m(self) -> float:
        if self.roof_height_m is None:
            return self.gutter_height_m
        return 0.5 * (self.gutter_height_m + self.roof_height_m)

    @property
    def volume_m3(self) -> float:
        return self.floor_area_m2 * self.effective_height_m

    @property
    def zone_floor_area_m2(self) -> float:
        return self.floor_area_m2 / self.zone_count

    def validate(self) -> None:
        if self.floor_area_m2 <= 0.0:
            raise ValueError("geometry.floor_area_m2 must be positive")
        if self.gutter_height_m <= 0.0:
            raise ValueError("geometry.gutter_height_m must be positive")
        if self.roof_height_m is not None and self.roof_height_m < self.gutter_height_m:
            raise ValueError("geometry.roof_height_m must be greater than or equal to gutter_height_m")
        if self.zone_count <= 0:
            raise ValueError("geometry.zone_count must be positive")
        if self.span_count is not None and self.span_count <= 0:
            raise ValueError("geometry.span_count must be positive")
        if self.bay_count is not None and self.bay_count <= 0:
            raise ValueError("geometry.bay_count must be positive")

    def to_greenhouse_asset(self, *, name: str = "greenhouse") -> Greenhouse:
        self.validate()
        zones = [
            GreenhouseZone(name=f"{name}_zone_{index + 1}", floor_area_m2=self.zone_floor_area_m2, height_m=self.effective_height_m)
            for index in range(self.zone_count)
        ]
        return Greenhouse(
            name=name,
            floor_area_m2=self.floor_area_m2,
            height_m=self.effective_height_m,
            zones=zones,
        )


@dataclass(frozen=True)
class EnvelopeBoundaryDefinition:
    name: str
    area_m2: float
    u_w_m2_k: float
    outdoor_exposure_fraction: float = 1.0

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "EnvelopeBoundaryDefinition":
        return _dataclass_from_mapping(cls, mapping)

    def validate(self) -> None:
        self.to_boundary()

    def to_boundary(self) -> EnvelopeBoundary:
        return EnvelopeBoundary(
            name=self.name,
            area_m2=self.area_m2,
            u_w_m2_k=self.u_w_m2_k,
            outdoor_exposure_fraction=self.outdoor_exposure_fraction,
        )


@dataclass(frozen=True)
class EnvelopeDefinition:
    cover_u_w_m2_k: float = 5.5
    screen_heat_loss_reduction: float = 0.35
    screen_solar_reduction: float = 0.45
    cover_condensation_enabled: bool = False
    cover_condensation_area_fraction: float = 1.0
    cover_condensation_air_temperature_weight: float = 0.35
    cover_condensation_time_constant_s: float = 1800.0
    cover_condensation_heat_exchange_base_w_m2_k: float = 2.8
    cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s: float = 1.2
    cover_condensation_max_vapour_removed_kg_m2_s: float | None = None
    screen_condensation_enabled: bool = False
    screen_condensation_area_fraction: float = 1.0
    screen_condensation_air_temperature_weight: float = 0.55
    screen_condensation_time_constant_s: float = 900.0
    screen_condensation_heat_exchange_base_w_m2_k: float = 1.8
    screen_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s: float = 0.3
    screen_condensation_max_vapour_removed_kg_m2_s: float | None = None
    floor_condensation_enabled: bool = False
    floor_condensation_area_fraction: float = 1.0
    floor_condensation_air_temperature_weight: float = 0.85
    floor_condensation_time_constant_s: float = 7200.0
    floor_condensation_heat_exchange_base_w_m2_k: float = 1.5
    floor_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s: float = 0.0
    floor_condensation_max_vapour_removed_kg_m2_s: float | None = None
    boundaries: tuple[EnvelopeBoundaryDefinition, ...] = field(default_factory=tuple)

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "EnvelopeDefinition":
        values = dict(mapping)
        boundaries = tuple(EnvelopeBoundaryDefinition.from_mapping(dict(item)) for item in values.pop("boundaries", ()))
        return cls(boundaries=boundaries, **_reject_unknown(cls, values))

    def validate(self) -> None:
        if self.cover_u_w_m2_k < 0.0:
            raise ValueError("envelope.cover_u_w_m2_k must be non-negative")
        if not 0.0 <= self.screen_heat_loss_reduction <= 1.0:
            raise ValueError("envelope.screen_heat_loss_reduction must be in [0, 1]")
        if not 0.0 <= self.screen_solar_reduction <= 1.0:
            raise ValueError("envelope.screen_solar_reduction must be in [0, 1]")
        self.to_cover_condensation_surface()
        self.to_screen_condensation_surface()
        self.to_floor_condensation_surface()
        for boundary in self.boundaries:
            boundary.validate()

    def to_assembly(self, *, floor_area_m2: float) -> EnvelopeAssembly | None:
        self.validate()
        if not self.boundaries:
            return None
        return EnvelopeAssembly(
            floor_area_m2=floor_area_m2,
            boundaries=tuple(boundary.to_boundary() for boundary in self.boundaries),
        )

    def effective_cover_u_w_m2_k(self, *, floor_area_m2: float) -> float:
        assembly = self.to_assembly(floor_area_m2=floor_area_m2)
        if assembly is None:
            return self.cover_u_w_m2_k
        return assembly.effective_u_w_m2_k

    def to_cover_condensation_surface(self) -> CondensationSurface:
        return CondensationSurface(
            enabled=self.cover_condensation_enabled,
            area_fraction=self.cover_condensation_area_fraction,
            air_temperature_weight=self.cover_condensation_air_temperature_weight,
            time_constant_s=self.cover_condensation_time_constant_s,
            heat_exchange_base_w_m2_k=self.cover_condensation_heat_exchange_base_w_m2_k,
            wind_heat_exchange_gain_w_m2_k_per_m_s=self.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s,
            max_vapour_removed_kg_m2_s=self.cover_condensation_max_vapour_removed_kg_m2_s,
        )

    def to_screen_condensation_surface(self) -> CondensationSurface:
        return CondensationSurface(
            enabled=self.screen_condensation_enabled,
            area_fraction=self.screen_condensation_area_fraction,
            air_temperature_weight=self.screen_condensation_air_temperature_weight,
            time_constant_s=self.screen_condensation_time_constant_s,
            heat_exchange_base_w_m2_k=self.screen_condensation_heat_exchange_base_w_m2_k,
            wind_heat_exchange_gain_w_m2_k_per_m_s=self.screen_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s,
            max_vapour_removed_kg_m2_s=self.screen_condensation_max_vapour_removed_kg_m2_s,
        )

    def to_floor_condensation_surface(self) -> CondensationSurface:
        return CondensationSurface(
            enabled=self.floor_condensation_enabled,
            area_fraction=self.floor_condensation_area_fraction,
            air_temperature_weight=self.floor_condensation_air_temperature_weight,
            time_constant_s=self.floor_condensation_time_constant_s,
            heat_exchange_base_w_m2_k=self.floor_condensation_heat_exchange_base_w_m2_k,
            wind_heat_exchange_gain_w_m2_k_per_m_s=self.floor_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s,
            max_vapour_removed_kg_m2_s=self.floor_condensation_max_vapour_removed_kg_m2_s,
        )


@dataclass(frozen=True)
class LightingDefinition:
    fixture_type: str = "led"
    installed_power_w_m2: float = 0.0
    par_efficiency_umol_j: float = 2.3
    heat_fraction: float = 0.58

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "LightingDefinition":
        return _dataclass_from_mapping(cls, mapping)

    def validate(self) -> None:
        if self.fixture_type not in {"hps", "led", "custom"}:
            raise ValueError("lighting.fixture_type must be hps, led or custom")
        if self.installed_power_w_m2 < 0.0:
            raise ValueError("lighting.installed_power_w_m2 must be non-negative")
        if self.par_efficiency_umol_j < 0.0:
            raise ValueError("lighting.par_efficiency_umol_j must be non-negative")
        if not 0.0 <= self.heat_fraction <= 1.0:
            raise ValueError("lighting.heat_fraction must be in [0, 1]")

    def to_fixture(self) -> LampFixture:
        self.validate()
        if self.fixture_type == "hps":
            return LampFixture.hps(self.installed_power_w_m2)
        if self.fixture_type == "led":
            return LampFixture.led(self.installed_power_w_m2)
        return LampFixture(
            installed_power_w_m2=self.installed_power_w_m2,
            par_fraction=0.0,
            nir_fraction=0.0,
            fir_fraction=0.0,
            convective_heat_fraction=self.heat_fraction,
        )

    def to_asset(self, *, name: str = "illumination") -> Illumination:
        self.validate()
        return Illumination(name=name, installed_power_w=self.installed_power_w_m2, par_efficiency_umol_j=self.par_efficiency_umol_j)


@dataclass(frozen=True)
class ScreenDefinition:
    name: str = "thermal_screen"
    screen_type: str = "thermal"
    shortwave_transmissivity_closed: float | None = None
    heat_loss_reduction_closed: float | None = None
    light_pollution_reduction_closed: float | None = None

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "ScreenDefinition":
        return _dataclass_from_mapping(cls, mapping)

    def validate(self) -> None:
        if not self.name:
            raise ValueError("screen.name must not be empty")
        if self.screen_type not in {"thermal", "blackout", "shade", "custom"}:
            raise ValueError("screen.screen_type must be thermal, blackout, shade or custom")
        for name, value in (
            ("screen.shortwave_transmissivity_closed", self.shortwave_transmissivity_closed),
            ("screen.heat_loss_reduction_closed", self.heat_loss_reduction_closed),
            ("screen.light_pollution_reduction_closed", self.light_pollution_reduction_closed),
        ):
            if value is not None and not 0.0 <= value <= 1.0:
                raise ValueError(f"{name} must be in [0, 1]")

    def to_material(self) -> ScreenMaterial:
        self.validate()
        if self.screen_type == "thermal":
            material = ScreenMaterial.thermal()
        elif self.screen_type == "blackout":
            material = ScreenMaterial.blackout()
        elif self.screen_type == "shade":
            material = ScreenMaterial.shade()
        else:
            material = ScreenMaterial()
        return ScreenMaterial(
            shortwave_transmissivity_open=material.shortwave_transmissivity_open,
            shortwave_transmissivity_closed=(
                material.shortwave_transmissivity_closed
                if self.shortwave_transmissivity_closed is None
                else self.shortwave_transmissivity_closed
            ),
            heat_loss_reduction_closed=(
                material.heat_loss_reduction_closed
                if self.heat_loss_reduction_closed is None
                else self.heat_loss_reduction_closed
            ),
            light_pollution_reduction_closed=(
                material.light_pollution_reduction_closed
                if self.light_pollution_reduction_closed is None
                else self.light_pollution_reduction_closed
            ),
        )

    def to_screen(self) -> MovableScreen:
        return MovableScreen(material=self.to_material(), name=self.name)


@dataclass(frozen=True)
class VentilationDefinition:
    roof_to_floor_area_ratio: float = 0.1
    roof_vent_area_m2: float | None = None
    discharge_coefficient: float = 0.75
    wind_pressure_coefficient: float = 0.09
    vent_height_m: float = 0.68
    leakage_coefficient: float = 1.5e-4
    flow_resistance_coefficient: float = 0.0
    screen_flow_resistance_coefficient: float = 0.0
    fan_max_flow_m3_s: float = 0.0
    fan_specific_power_w_per_m3_s: float = 600.0
    infiltration_base_exchange_m3_m2_s: float = 1.5e-4
    infiltration_wind_gain_m3_m2_s_per_m_s: float = 2.0e-5

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "VentilationDefinition":
        return _dataclass_from_mapping(cls, mapping)

    def validate(self) -> None:
        RoofVent(
            roof_to_floor_area_ratio=self.roof_to_floor_area_ratio,
            discharge_coefficient=self.discharge_coefficient,
            wind_pressure_coefficient=self.wind_pressure_coefficient,
            vent_height_m=self.vent_height_m,
            leakage_coefficient=self.leakage_coefficient,
            flow_resistance_coefficient=self.flow_resistance_coefficient,
            screen_flow_resistance_coefficient=self.screen_flow_resistance_coefficient,
        )
        if self.roof_vent_area_m2 is not None and self.roof_vent_area_m2 < 0.0:
            raise ValueError("ventilation.roof_vent_area_m2 must be non-negative")
        InfiltrationLeakage(
            base_exchange_m3_m2_s=self.infiltration_base_exchange_m3_m2_s,
            wind_gain_m3_m2_s_per_m_s=self.infiltration_wind_gain_m3_m2_s_per_m_s,
        )
        if self.fan_max_flow_m3_s < 0.0:
            raise ValueError("ventilation.fan_max_flow_m3_s must be non-negative")
        if self.fan_specific_power_w_per_m3_s < 0.0:
            raise ValueError("ventilation.fan_specific_power_w_per_m3_s must be non-negative")

    def effective_roof_to_floor_area_ratio(self, *, floor_area_m2: float | None = None) -> float:
        self.validate()
        if self.roof_vent_area_m2 is None:
            return self.roof_to_floor_area_ratio
        if floor_area_m2 is None:
            raise ValueError("floor_area_m2 is required when roof_vent_area_m2 is set")
        if floor_area_m2 <= 0.0:
            raise ValueError("floor_area_m2 must be positive")
        return self.roof_vent_area_m2 / floor_area_m2

    def to_roof_vent(self, *, floor_area_m2: float | None = None) -> RoofVent:
        self.validate()
        return RoofVent(
            roof_to_floor_area_ratio=self.effective_roof_to_floor_area_ratio(floor_area_m2=floor_area_m2),
            discharge_coefficient=self.discharge_coefficient,
            wind_pressure_coefficient=self.wind_pressure_coefficient,
            vent_height_m=self.vent_height_m,
            leakage_coefficient=self.leakage_coefficient,
            flow_resistance_coefficient=self.flow_resistance_coefficient,
            screen_flow_resistance_coefficient=self.screen_flow_resistance_coefficient,
        )

    def to_fan_ventilator(self, *, floor_area_m2: float) -> FanVentilator | None:
        self.validate()
        if self.fan_max_flow_m3_s == 0.0:
            return None
        return FanVentilator(
            max_flow_m3_s=self.fan_max_flow_m3_s,
            floor_area_m2=floor_area_m2,
            specific_power_w_per_m3_s=self.fan_specific_power_w_per_m3_s,
        )

    def to_infiltration(self) -> InfiltrationLeakage:
        self.validate()
        return InfiltrationLeakage(
            base_exchange_m3_m2_s=self.infiltration_base_exchange_m3_m2_s,
            wind_gain_m3_m2_s_per_m_s=self.infiltration_wind_gain_m3_m2_s_per_m_s,
        )


@dataclass(frozen=True)
class HumidityControlDefinition:
    dehumidifier_capacity_kg_m2_s: float = 0.0
    dehumidifier_electric_power_w_per_kg_s: float = DEFAULT_DEHUMIDIFIER_ELECTRIC_POWER_W_PER_KG_S
    dehumidifier_sensible_heat_fraction: float = DEFAULT_DEHUMIDIFIER_SENSIBLE_HEAT_FRACTION
    fogging_capacity_kg_m2_s: float = 0.0
    fogging_pump_power_w_per_kg_s: float = DEFAULT_FOGGING_PUMP_POWER_W_PER_KG_S

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "HumidityControlDefinition":
        return _dataclass_from_mapping(cls, mapping)

    def validate(self) -> None:
        Dehumidifier(
            capacity_kg_m2_s=self.dehumidifier_capacity_kg_m2_s,
            electric_power_w_per_kg_s=self.dehumidifier_electric_power_w_per_kg_s,
            sensible_heat_fraction=self.dehumidifier_sensible_heat_fraction,
        )
        FoggingSystem(
            capacity_kg_m2_s=self.fogging_capacity_kg_m2_s,
            pump_power_w_per_kg_s=self.fogging_pump_power_w_per_kg_s,
        )

    def to_dehumidifier(self) -> Dehumidifier | None:
        self.validate()
        if self.dehumidifier_capacity_kg_m2_s == 0.0:
            return None
        return Dehumidifier(
            capacity_kg_m2_s=self.dehumidifier_capacity_kg_m2_s,
            electric_power_w_per_kg_s=self.dehumidifier_electric_power_w_per_kg_s,
            sensible_heat_fraction=self.dehumidifier_sensible_heat_fraction,
        )

    def to_fogging_system(self) -> FoggingSystem | None:
        self.validate()
        if self.fogging_capacity_kg_m2_s == 0.0:
            return None
        return FoggingSystem(
            capacity_kg_m2_s=self.fogging_capacity_kg_m2_s,
            pump_power_w_per_kg_s=self.fogging_pump_power_w_per_kg_s,
        )


@dataclass(frozen=True)
class CO2SourceDefinition:
    source_type: str = "tank"
    capacity_mg_m2_s: float = 27.0
    capacity_multiplier: float = 1.0
    ventilation_loss_multiplier: float = 1.0
    purity: float = 0.999
    co2_yield_mg_j: float = 0.05
    max_fuel_power_w_m2: float = 0.0
    capture_efficiency: float = 0.85
    contaminant_fraction: float = 0.0

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "CO2SourceDefinition":
        return _dataclass_from_mapping(cls, mapping)

    def validate(self) -> None:
        if self.source_type not in {"tank", "flue_gas"}:
            raise ValueError("co2.source_type must be tank or flue_gas")
        if self.capacity_multiplier < 0.0:
            raise ValueError("co2.capacity_multiplier must be non-negative")
        if self.ventilation_loss_multiplier < 0.0:
            raise ValueError("co2.ventilation_loss_multiplier must be non-negative")
        if self.source_type == "tank":
            CO2Tank(capacity_mg_m2_s=self.capacity_mg_m2_s * self.capacity_multiplier, purity=self.purity)
        else:
            FlueGasCO2Source(
                co2_yield_mg_j=self.co2_yield_mg_j,
                max_fuel_power_w_m2=self.max_fuel_power_w_m2 * self.capacity_multiplier,
                capture_efficiency=self.capture_efficiency,
                contaminant_fraction=self.contaminant_fraction,
            )

    def to_source(self) -> CO2Tank | FlueGasCO2Source:
        self.validate()
        if self.source_type == "tank":
            return CO2Tank(capacity_mg_m2_s=self.capacity_mg_m2_s * self.capacity_multiplier, purity=self.purity)
        return FlueGasCO2Source(
            co2_yield_mg_j=self.co2_yield_mg_j,
            max_fuel_power_w_m2=self.max_fuel_power_w_m2 * self.capacity_multiplier,
            capture_efficiency=self.capture_efficiency,
            contaminant_fraction=self.contaminant_fraction,
        )


@dataclass(frozen=True)
class CO2MixingDefinition:
    local_volume_fraction: float = 1.0
    exchange_rate_s: float = 0.0
    injection_capture_fraction: float = 0.0
    sensor_global_weight: float = 1.0

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "CO2MixingDefinition":
        return _dataclass_from_mapping(cls, mapping)

    def validate(self) -> None:
        self.to_local_mixing()

    def to_local_mixing(self) -> CO2LocalMixing:
        return CO2LocalMixing(
            local_volume_fraction=self.local_volume_fraction,
            exchange_rate_s=self.exchange_rate_s,
            injection_capture_fraction=self.injection_capture_fraction,
            sensor_global_weight=self.sensor_global_weight,
        )


@dataclass(frozen=True)
class IrrigationDefinition:
    emitter_flow_l_h: float = 2.0
    emitters_per_m2: float = 2.5
    uniformity: float = 0.9
    ec_ds_m: float | None = None
    ph: float | None = None
    nutrient_concentration_mg_l: dict[str, float] | None = None

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "IrrigationDefinition":
        values = dict(mapping)
        nutrients = values.pop("nutrient_concentration_mg_l", None)
        return cls(
            nutrient_concentration_mg_l=dict(nutrients) if nutrients is not None else None,
            **_reject_unknown(cls, values),
        )

    def validate(self) -> None:
        DripperLine(
            emitter_flow_l_h=self.emitter_flow_l_h,
            emitters_per_m2=self.emitters_per_m2,
            uniformity=self.uniformity,
        )
        self.to_solution()

    def to_dripper_line(self) -> DripperLine:
        self.validate()
        return DripperLine(
            emitter_flow_l_h=self.emitter_flow_l_h,
            emitters_per_m2=self.emitters_per_m2,
            uniformity=self.uniformity,
        )

    def to_solution(self) -> FertigationSolution:
        return FertigationSolution(
            ec_ds_m=self.ec_ds_m,
            ph=self.ph,
            nutrient_concentration_mg_l=self.nutrient_concentration_mg_l,
        )


@dataclass(frozen=True)
class HeatingActuatorDefinition:
    """Declarative heating actuator: rated boiler capacity, efficiency and PI gains."""

    rated_capacity_w_m2: float = 0.0
    efficiency: float = 0.9
    proportional_gain: float = 0.0
    integral_gain: float = 0.0
    ramp_limit_w_m2_s: float | None = None

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "HeatingActuatorDefinition":
        return _dataclass_from_mapping(cls, mapping)

    def validate(self) -> None:
        if self.rated_capacity_w_m2 < 0.0:
            raise ValueError("heating.rated_capacity_w_m2 must be non-negative")
        if not 0.0 < self.efficiency <= 1.0:
            raise ValueError("heating.efficiency must be in (0, 1]")
        if self.proportional_gain < 0.0:
            raise ValueError("heating.proportional_gain must be non-negative")
        if self.integral_gain < 0.0:
            raise ValueError("heating.integral_gain must be non-negative")
        if self.ramp_limit_w_m2_s is not None and self.ramp_limit_w_m2_s < 0.0:
            raise ValueError("heating.ramp_limit_w_m2_s must be non-negative")

    def to_actuator(self) -> "HeatingActuator":
        self.validate()
        from greenflux.control.heating_actuator import HeatingActuator
        from greenflux.control.pi_controller import PIControllerParameters

        return HeatingActuator(
            rated_capacity_w_m2=self.rated_capacity_w_m2,
            efficiency=self.efficiency,
            controller=PIControllerParameters(
                proportional_gain=self.proportional_gain,
                integral_gain=self.integral_gain,
                output_max=self.rated_capacity_w_m2,
            ),
            ramp_limit_w_m2_s=self.ramp_limit_w_m2_s,
        )


@dataclass(frozen=True)
class EquipmentInventory:
    lighting: LampFixture
    screens: tuple[MovableScreen, ...]
    roof_vent: RoofVent
    fan_ventilator: FanVentilator | None
    infiltration: InfiltrationLeakage
    dehumidifier: Dehumidifier | None
    fogging_system: FoggingSystem | None
    co2_source: CO2Tank | FlueGasCO2Source
    co2_local_mixing: CO2LocalMixing
    dripper_line: DripperLine
    fertigation_solution: FertigationSolution


@dataclass(frozen=True)
class SetpointDefinition:
    """A setpoint schedule: constant, or day/night with a time-of-day window.

    ``value`` (constant) / ``day_value`` & ``night_value`` (day_night) carry the domain
    unit: temperature in degC, humidity in percent, CO2 in ppm. Resolver methods build the
    matching control-layer provider (temperatures are converted degC -> K).
    """

    mode: str = "constant"
    value: float | None = None
    day_value: float | None = None
    night_value: float | None = None
    day_start_s: float = 6 * 3600
    day_end_s: float = 20 * 3600

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "SetpointDefinition":
        return _dataclass_from_mapping(cls, mapping)

    def validate(self) -> None:
        if self.mode not in {"constant", "day_night"}:
            raise ValueError("setpoint.mode must be 'constant' or 'day_night'")
        if self.mode == "constant" and self.value is None:
            raise ValueError("constant setpoint requires 'value'")
        if self.mode == "day_night" and (self.day_value is None or self.night_value is None):
            raise ValueError("day_night setpoint requires 'day_value' and 'night_value'")

    def to_heating_setpoint(self):
        self.validate()
        from greenflux.control.heating_setpoint import ConstantSetpoint, DayNightSetpoint

        if self.mode == "constant":
            return ConstantSetpoint(temperature_k=celsius_to_kelvin(self.value))
        return DayNightSetpoint(
            day_temperature_k=celsius_to_kelvin(self.day_value),
            night_temperature_k=celsius_to_kelvin(self.night_value),
            day_start_s=self.day_start_s,
            day_end_s=self.day_end_s,
        )

    def to_ventilation_setpoint(self):
        self.validate()
        from greenflux.control.climate_setpoint import ConstantVentilationSetpoint, DayNightVentilationSetpoint

        if self.mode == "constant":
            return ConstantVentilationSetpoint(temperature_k=celsius_to_kelvin(self.value))
        return DayNightVentilationSetpoint(
            day_temperature_k=celsius_to_kelvin(self.day_value),
            night_temperature_k=celsius_to_kelvin(self.night_value),
            day_start_s=self.day_start_s,
            day_end_s=self.day_end_s,
        )

    def to_humidity_setpoint(self):
        self.validate()
        from greenflux.control.climate_setpoint import ConstantHumiditySetpoint

        if self.mode != "constant":
            raise ValueError("humidity setpoint only supports mode='constant'")
        return ConstantHumiditySetpoint(relative_humidity_percent=self.value)

    def to_co2_setpoint(self):
        self.validate()
        from greenflux.control.climate_setpoint import ConstantCO2Setpoint, DayNightCO2Setpoint

        if self.mode == "constant":
            return ConstantCO2Setpoint(co2_ppm=self.value)
        return DayNightCO2Setpoint(
            day_ppm=self.day_value,
            night_ppm=self.night_value,
            day_start_s=self.day_start_s,
            day_end_s=self.day_end_s,
        )


@dataclass(frozen=True)
class VentilationActuatorDefinition:
    """Declarative ventilation actuator: PI gains for the temperature and humidity demands,
    plus the forced-fan flow and specific power."""

    temperature_proportional_gain: float = 0.0
    temperature_integral_gain: float = 0.0
    humidity_proportional_gain: float = 0.0
    humidity_integral_gain: float = 0.0
    forced_ventilation_flow_m3_s: float = 0.0
    fan_specific_power_w_per_m3_s: float = 600.0

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "VentilationActuatorDefinition":
        return _dataclass_from_mapping(cls, mapping)

    def validate(self) -> None:
        gains = (
            self.temperature_proportional_gain,
            self.temperature_integral_gain,
            self.humidity_proportional_gain,
            self.humidity_integral_gain,
        )
        if any(g < 0.0 for g in gains):
            raise ValueError("ventilation actuator gains must be non-negative")
        if self.forced_ventilation_flow_m3_s < 0.0:
            raise ValueError("forced_ventilation_flow_m3_s must be non-negative")
        if self.fan_specific_power_w_per_m3_s < 0.0:
            raise ValueError("fan_specific_power_w_per_m3_s must be non-negative")

    def to_actuator(self):
        self.validate()
        from greenflux.control.pi_controller import PIControllerParameters
        from greenflux.control.ventilation_actuator import VentilationActuator

        return VentilationActuator(
            temperature_controller=PIControllerParameters(
                proportional_gain=self.temperature_proportional_gain,
                integral_gain=self.temperature_integral_gain,
                output_max=2.0,
            ),
            humidity_controller=PIControllerParameters(
                proportional_gain=self.humidity_proportional_gain,
                integral_gain=self.humidity_integral_gain,
                output_max=2.0,
            ),
            forced_ventilation_flow_m3_s=self.forced_ventilation_flow_m3_s,
            fan_specific_power_w_per_m3_s=self.fan_specific_power_w_per_m3_s,
        )


@dataclass(frozen=True)
class CO2ActuatorDefinition:
    """Declarative CO2 doser: PI gains and the vent-coupling dose reduction. The CO2 source
    comes from ``equipment.co2``."""

    proportional_gain: float = 0.0
    integral_gain: float = 0.0
    ventilation_dose_reduction: float = 1.0

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "CO2ActuatorDefinition":
        return _dataclass_from_mapping(cls, mapping)

    def validate(self) -> None:
        if self.proportional_gain < 0.0 or self.integral_gain < 0.0:
            raise ValueError("co2 actuator gains must be non-negative")
        if not 0.0 <= self.ventilation_dose_reduction <= 1.0:
            raise ValueError("ventilation_dose_reduction must be in [0, 1]")

    def to_actuator(self, *, source):
        self.validate()
        from greenflux.control.co2_actuator import CO2Actuator
        from greenflux.control.pi_controller import PIControllerParameters

        return CO2Actuator(
            controller=PIControllerParameters(
                proportional_gain=self.proportional_gain,
                integral_gain=self.integral_gain,
                output_max=1.0,
            ),
            source=source,
            ventilation_dose_reduction=self.ventilation_dose_reduction,
        )


@dataclass(frozen=True)
class ResolvedForwardControl:
    """Actuators + setpoints resolved from a ForwardControlDefinition, ready for
    simulate_forward. ``forced_ventilation_flow_m3_s`` is also set on the unit params (4b)."""

    heating_actuator: object
    heating_setpoint: object
    ventilation_actuator: object | None
    ventilation_setpoint: object | None
    humidity_setpoint: object | None
    co2_actuator: object | None
    co2_setpoint: object | None
    forced_ventilation_flow_m3_s: float
    control_dt_s: float | None = None


@dataclass(frozen=True)
class ForwardControlDefinition:
    """Declarative forward-mode control: actuator controllers + setpoint schedules.

    Heating is mandatory (simulate_forward requires it); ventilation and CO2 are optional.
    The CO2 source is taken from ``project.equipment.co2``; the fan flow is echoed on
    ``ResolvedForwardControl`` so the run path can set it on the unit parameters too.
    """

    heating: HeatingActuatorDefinition = field(default_factory=HeatingActuatorDefinition)
    heating_setpoint: SetpointDefinition = field(default_factory=SetpointDefinition)
    ventilation: VentilationActuatorDefinition | None = None
    ventilation_setpoint: SetpointDefinition | None = None
    humidity_setpoint: SetpointDefinition | None = None
    co2: CO2ActuatorDefinition | None = None
    co2_setpoint: SetpointDefinition | None = None
    # How often the controllers act, in seconds, when that must be shorter than the case's
    # recording step. A PI gain held for a whole 300 s recording step can limit-cycle on a fast
    # air node instead of regulating; unset, the controllers act once per recording step.
    control_dt_s: float | None = None

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "ForwardControlDefinition":
        values = dict(mapping)
        heating = HeatingActuatorDefinition.from_mapping(dict(values.pop("heating", {})))
        heating_setpoint = SetpointDefinition.from_mapping(dict(values.pop("heating_setpoint", {})))
        ventilation = values.pop("ventilation", None)
        ventilation_setpoint = values.pop("ventilation_setpoint", None)
        humidity_setpoint = values.pop("humidity_setpoint", None)
        co2 = values.pop("co2", None)
        co2_setpoint = values.pop("co2_setpoint", None)
        return cls(
            heating=heating,
            heating_setpoint=heating_setpoint,
            ventilation=VentilationActuatorDefinition.from_mapping(dict(ventilation)) if ventilation is not None else None,
            ventilation_setpoint=SetpointDefinition.from_mapping(dict(ventilation_setpoint)) if ventilation_setpoint is not None else None,
            humidity_setpoint=SetpointDefinition.from_mapping(dict(humidity_setpoint)) if humidity_setpoint is not None else None,
            co2=CO2ActuatorDefinition.from_mapping(dict(co2)) if co2 is not None else None,
            co2_setpoint=SetpointDefinition.from_mapping(dict(co2_setpoint)) if co2_setpoint is not None else None,
            **_reject_unknown(cls, values),
        )

    def validate(self) -> None:
        if self.control_dt_s is not None and self.control_dt_s <= 0.0:
            raise ValueError("forward_control.control_dt_s must be positive")
        self.heating.validate()
        self.heating_setpoint.validate()
        if self.ventilation is not None:
            self.ventilation.validate()
            if self.ventilation_setpoint is None or self.humidity_setpoint is None:
                raise ValueError(
                    "forward_control.ventilation requires ventilation_setpoint and humidity_setpoint"
                )
            self.ventilation_setpoint.validate()
            self.humidity_setpoint.validate()
            # Humidity has no day/night provider; reject it at validation time rather than
            # letting to_humidity_setpoint() throw later at resolve().
            if self.humidity_setpoint.mode != "constant":
                raise ValueError("forward_control.humidity_setpoint only supports mode='constant'")
        if self.co2 is not None:
            self.co2.validate()
            if self.co2_setpoint is None:
                raise ValueError("forward_control.co2 requires co2_setpoint")
            self.co2_setpoint.validate()

    def resolve(self, project: "GreenhouseProject") -> ResolvedForwardControl:
        self.validate()
        ventilation_actuator = self.ventilation.to_actuator() if self.ventilation is not None else None
        co2_actuator = (
            self.co2.to_actuator(source=project.equipment.co2.to_source())
            if self.co2 is not None
            else None
        )
        return ResolvedForwardControl(
            heating_actuator=self.heating.to_actuator(),
            heating_setpoint=self.heating_setpoint.to_heating_setpoint(),
            ventilation_actuator=ventilation_actuator,
            ventilation_setpoint=self.ventilation_setpoint.to_ventilation_setpoint() if self.ventilation_setpoint is not None else None,
            humidity_setpoint=self.humidity_setpoint.to_humidity_setpoint() if self.humidity_setpoint is not None else None,
            co2_actuator=co2_actuator,
            co2_setpoint=self.co2_setpoint.to_co2_setpoint() if self.co2_setpoint is not None else None,
            forced_ventilation_flow_m3_s=self.ventilation.forced_ventilation_flow_m3_s if self.ventilation is not None else 0.0,
            control_dt_s=self.control_dt_s,
        )


@dataclass(frozen=True)
class EquipmentDefinition:
    lighting: LightingDefinition = field(default_factory=LightingDefinition)
    screens: tuple[ScreenDefinition, ...] = field(default_factory=lambda: (ScreenDefinition(),))
    ventilation: VentilationDefinition = field(default_factory=VentilationDefinition)
    humidity: HumidityControlDefinition = field(default_factory=HumidityControlDefinition)
    co2: CO2SourceDefinition = field(default_factory=CO2SourceDefinition)
    co2_mixing: CO2MixingDefinition = field(default_factory=CO2MixingDefinition)
    irrigation: IrrigationDefinition = field(default_factory=IrrigationDefinition)
    low_pipe_heat_share: float = 0.68
    upper_pipe_heat_share: float = 0.32

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "EquipmentDefinition":
        values = dict(mapping)
        lighting = LightingDefinition.from_mapping(dict(values.pop("lighting", {})))
        screens = tuple(ScreenDefinition.from_mapping(dict(item)) for item in values.pop("screens", ()))
        ventilation = VentilationDefinition.from_mapping(dict(values.pop("ventilation", {})))
        humidity = HumidityControlDefinition.from_mapping(dict(values.pop("humidity", {})))
        co2 = CO2SourceDefinition.from_mapping(dict(values.pop("co2", {})))
        co2_mixing = CO2MixingDefinition.from_mapping(dict(values.pop("co2_mixing", {})))
        irrigation = IrrigationDefinition.from_mapping(dict(values.pop("irrigation", {})))
        return cls(
            lighting=lighting,
            screens=screens or (ScreenDefinition(),),
            ventilation=ventilation,
            humidity=humidity,
            co2=co2,
            co2_mixing=co2_mixing,
            irrigation=irrigation,
            **_reject_unknown(cls, values),
        )

    def validate(self) -> None:
        self.lighting.validate()
        for screen in self.screens:
            screen.validate()
        self.ventilation.validate()
        self.humidity.validate()
        self.co2.validate()
        self.co2_mixing.validate()
        self.irrigation.validate()
        if self.low_pipe_heat_share < 0.0 or self.upper_pipe_heat_share < 0.0:
            raise ValueError("pipe heat shares must be non-negative")
        if self.low_pipe_heat_share + self.upper_pipe_heat_share <= 0.0:
            raise ValueError("at least one pipe heat share must be positive")

    def thermal_screen_asset(self, *, name: str = "thermal_screen") -> ThermalScreen | None:
        for screen in self.screens:
            if screen.screen_type == "thermal":
                return ThermalScreen(name=name)
        return None

    def screen_models(self) -> tuple[MovableScreen, ...]:
        self.validate()
        return tuple(screen.to_screen() for screen in self.screens)

    def to_inventory(self, *, floor_area_m2: float) -> EquipmentInventory:
        self.validate()
        return EquipmentInventory(
            lighting=self.lighting.to_fixture(),
            screens=self.screen_models(),
            roof_vent=self.ventilation.to_roof_vent(floor_area_m2=floor_area_m2),
            fan_ventilator=self.ventilation.to_fan_ventilator(floor_area_m2=floor_area_m2),
            infiltration=self.ventilation.to_infiltration(),
            dehumidifier=self.humidity.to_dehumidifier(),
            fogging_system=self.humidity.to_fogging_system(),
            co2_source=self.co2.to_source(),
            co2_local_mixing=self.co2_mixing.to_local_mixing(),
            dripper_line=self.irrigation.to_dripper_line(),
            fertigation_solution=self.irrigation.to_solution(),
        )

    @property
    def effective_co2_injection_capacity_mg_m2_s(self) -> float:
        source = self.co2.to_source()
        if isinstance(source, CO2Tank):
            return source.capacity_mg_m2_s * source.purity
        return source.dose(1.0).co2_flow_mg_m2_s


@dataclass(frozen=True)
class CropDefinition:
    crop_type: str = "tomato"
    cultivar: str | None = None
    parameters: TomatoCropParameters = field(default_factory=TomatoCropParameters)
    fruit_development: FruitDevelopmentParameters = field(default_factory=FruitDevelopmentParameters)
    transpiration_sensible_fraction: float = 0.0
    canopy_node_enabled: bool = False
    canopy_air_heat_exchange_w_m2_k_per_lai: float = 5.0
    thermal_mass_node_enabled: bool = False
    thermal_mass_heat_capacity_j_m2_k: float = 1.0e5
    thermal_mass_air_heat_exchange_w_m2_k: float = 3.0
    thermal_mass_solar_absorption_fraction: float = 0.5
    moisture_buffer_node_enabled: bool = False
    moisture_buffer_capacity_kg_m2_pa: float = 5.0e-5
    moisture_buffer_air_exchange_kg_m2_s_pa: float = 2.0e-8

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "CropDefinition":
        values = dict(mapping)
        parameters = _dataclass_from_mapping(TomatoCropParameters, dict(values.pop("parameters", {})))
        fruit = _dataclass_from_mapping(FruitDevelopmentParameters, dict(values.pop("fruit_development", {})))
        return cls(parameters=parameters, fruit_development=fruit, **_reject_unknown(cls, values))

    def validate(self) -> None:
        if self.crop_type != "tomato":
            raise ValueError("only tomato crop projects are supported today")
        if self.parameters.lai_max <= 0.0:
            raise ValueError("crop.parameters.lai_max must be positive")
        if self.fruit_development.n_dev <= 0:
            raise ValueError("crop.fruit_development.n_dev must be positive")
        if not 0.0 <= self.transpiration_sensible_fraction <= 1.0:
            raise ValueError("crop.transpiration_sensible_fraction must be in [0, 1]")
        if self.canopy_air_heat_exchange_w_m2_k_per_lai <= 0.0:
            raise ValueError("crop.canopy_air_heat_exchange_w_m2_k_per_lai must be positive")
        if self.thermal_mass_heat_capacity_j_m2_k <= 0.0:
            raise ValueError("crop.thermal_mass_heat_capacity_j_m2_k must be positive")
        if self.thermal_mass_air_heat_exchange_w_m2_k <= 0.0:
            raise ValueError("crop.thermal_mass_air_heat_exchange_w_m2_k must be positive")
        if not 0.0 <= self.thermal_mass_solar_absorption_fraction <= 1.0:
            raise ValueError("crop.thermal_mass_solar_absorption_fraction must be in [0, 1]")
        if self.moisture_buffer_capacity_kg_m2_pa <= 0.0:
            raise ValueError("crop.moisture_buffer_capacity_kg_m2_pa must be positive")
        if self.moisture_buffer_air_exchange_kg_m2_s_pa <= 0.0:
            raise ValueError("crop.moisture_buffer_air_exchange_kg_m2_s_pa must be positive")


@dataclass(frozen=True)
class SimulationCaseDefinition:
    name: str
    start_s: float = 0.0
    stop_s: float = 86400.0
    dt_s: float = 300.0
    model: str = "greenhouse_unit"
    forcing_source: str | None = None
    notes: str = ""

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "SimulationCaseDefinition":
        return _dataclass_from_mapping(cls, mapping)

    def validate(self) -> None:
        if not self.name:
            raise ValueError("simulation case name must not be empty")
        if self.model not in {"greenhouse_unit", "greenhouse_1"}:
            raise ValueError("simulation case model must be greenhouse_unit or greenhouse_1")
        self.to_simulation_config().validate()

    def to_simulation_config(self) -> SimulationConfig:
        return SimulationConfig(start_s=self.start_s, stop_s=self.stop_s, dt_s=self.dt_s)


@dataclass(frozen=True)
class GreenhouseCalibrationProfile:
    name: str = "measured_replay"
    source: str = ""
    score: float | None = None
    valid_record_count: int | None = None
    dropped_record_count: int | None = None
    pipe_heat_transfer_multiplier: float = 1.0
    effective_envelope_u_w_m2_k: float | None = None
    ventilation_opening_scale: float = 1.0
    condensation_multiplier: float = 1.0
    vent_area_multiplier: float = 1.0
    vent_discharge_coefficient: float = 0.75
    vent_flow_resistance_coefficient: float = 0.0
    wind_pressure_coefficient: float = 0.09
    co2_capacity_multiplier: float = 1.0
    co2_ventilation_loss_multiplier: float = 1.0
    co2_injection_duty_factor: float = 1.0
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
    envelope_screen_insulation_factor: float = 0.0

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "GreenhouseCalibrationProfile":
        return _dataclass_from_mapping(cls, mapping)

    def validate(self) -> None:
        if not self.name:
            raise ValueError("calibration profile name must not be empty")
        if not 0.0 <= self.envelope_screen_insulation_factor <= 1.0:
            raise ValueError("envelope_screen_insulation_factor must be in [0, 1]")
        if self.score is not None and self.score < 0.0:
            raise ValueError("calibration score must be non-negative")
        if self.valid_record_count is not None and self.valid_record_count < 0:
            raise ValueError("valid_record_count must be non-negative")
        if self.dropped_record_count is not None and self.dropped_record_count < 0:
            raise ValueError("dropped_record_count must be non-negative")
        if self.pipe_heat_transfer_multiplier < 0.0:
            raise ValueError("pipe_heat_transfer_multiplier must be non-negative")
        if self.effective_envelope_u_w_m2_k is not None and self.effective_envelope_u_w_m2_k < 0.0:
            raise ValueError("effective_envelope_u_w_m2_k must be non-negative")
        if self.ventilation_opening_scale < 0.0:
            raise ValueError("ventilation_opening_scale must be non-negative")
        if self.condensation_multiplier < 0.0:
            raise ValueError("condensation_multiplier must be non-negative")
        if self.vent_area_multiplier < 0.0:
            raise ValueError("vent_area_multiplier must be non-negative")
        if self.vent_discharge_coefficient < 0.0:
            raise ValueError("vent_discharge_coefficient must be non-negative")
        if self.vent_flow_resistance_coefficient < 0.0:
            raise ValueError("vent_flow_resistance_coefficient must be non-negative")
        if self.co2_capacity_multiplier < 0.0:
            raise ValueError("co2_capacity_multiplier must be non-negative")
        if self.co2_ventilation_loss_multiplier < 0.0:
            raise ValueError("co2_ventilation_loss_multiplier must be non-negative")
        if self.co2_injection_duty_factor < 0.0:
            raise ValueError("co2_injection_duty_factor must be non-negative")
        if not 0.0 <= self.co2_injection_timing_blend <= 1.0:
            raise ValueError("co2_injection_timing_blend must be in [0, 1]")
        if self.co2_pulse_gain < 0.0:
            raise ValueError("co2_pulse_gain must be non-negative")
        if self.co2_pulse_time_constant_s <= 0.0:
            raise ValueError("co2_pulse_time_constant_s must be positive")
        CO2MixingDefinition(
            local_volume_fraction=self.co2_local_volume_fraction,
            exchange_rate_s=self.co2_local_exchange_rate_s,
            injection_capture_fraction=self.co2_local_injection_capture_fraction,
            sensor_global_weight=self.co2_sensor_global_weight,
        ).validate()
        CondensationSurface(
            enabled=self.dynamic_condensation_enabled,
            area_fraction=self.cover_condensation_area_fraction,
            air_temperature_weight=self.cover_condensation_air_temperature_weight,
            time_constant_s=self.cover_condensation_time_constant_s,
            heat_exchange_base_w_m2_k=self.cover_condensation_heat_exchange_base_w_m2_k,
            wind_heat_exchange_gain_w_m2_k_per_m_s=self.cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s,
        )


@dataclass(frozen=True)
class GreenhouseProject:
    project_id: str
    name: str
    site: SiteDefinition
    geometry: GreenhouseGeometryDefinition
    envelope: EnvelopeDefinition = field(default_factory=EnvelopeDefinition)
    equipment: EquipmentDefinition = field(default_factory=EquipmentDefinition)
    crop: CropDefinition = field(default_factory=CropDefinition)
    simulations: tuple[SimulationCaseDefinition, ...] = field(default_factory=tuple)
    calibration_profiles: tuple[GreenhouseCalibrationProfile, ...] = field(default_factory=tuple)
    default_calibration_profile: str = "measured_replay"
    empirical: Greenhouse1EmpiricalCoefficients = field(default_factory=Greenhouse1EmpiricalCoefficients)
    metadata: dict[str, str] = field(default_factory=dict)
    forward_control: ForwardControlDefinition | None = None

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "GreenhouseProject":
        values = dict(mapping)
        forward_control = values.pop("forward_control", None)
        site = SiteDefinition.from_mapping(dict(values.pop("site")))
        geometry = GreenhouseGeometryDefinition.from_mapping(dict(values.pop("geometry")))
        envelope = EnvelopeDefinition.from_mapping(dict(values.pop("envelope", {})))
        equipment = EquipmentDefinition.from_mapping(dict(values.pop("equipment", {})))
        crop = CropDefinition.from_mapping(dict(values.pop("crop", {})))
        simulations = tuple(SimulationCaseDefinition.from_mapping(dict(item)) for item in values.pop("simulations", ()))
        calibration_profiles = tuple(
            GreenhouseCalibrationProfile.from_mapping(dict(item)) for item in values.pop("calibration_profiles", ())
        )
        empirical = _dataclass_from_mapping(Greenhouse1EmpiricalCoefficients, dict(values.pop("empirical", {})))
        metadata = dict(values.pop("metadata", {}))
        return cls(
            site=site,
            geometry=geometry,
            envelope=envelope,
            equipment=equipment,
            crop=crop,
            simulations=simulations,
            calibration_profiles=calibration_profiles,
            empirical=empirical,
            metadata=metadata,
            forward_control=ForwardControlDefinition.from_mapping(dict(forward_control)) if forward_control is not None else None,
            **_reject_unknown(cls, values),
        )

    def validate(self) -> None:
        if not self.project_id:
            raise ValueError("project_id must not be empty")
        if not self.name:
            raise ValueError("project name must not be empty")
        self.site.validate()
        self.geometry.validate()
        self.envelope.validate()
        self.equipment.validate()
        self.crop.validate()
        for case in self.simulations:
            case.validate()
        profile_names: set[str] = set()
        for profile in self.calibration_profiles:
            profile.validate()
            if profile.name in profile_names:
                raise ValueError(f"duplicate calibration profile: {profile.name}")
            profile_names.add(profile.name)
        # The lenient ``measured_replay`` fallback is always permitted (it resolves
        # to ``None`` when absent); any other declared default must name a real
        # profile so an unqualified run cannot silently pick the wrong physics.
        if (
            self.default_calibration_profile != "measured_replay"
            and self.default_calibration_profile not in profile_names
        ):
            available = ", ".join(sorted(profile_names)) or "(none)"
            raise ValueError(
                f"default_calibration_profile {self.default_calibration_profile!r} "
                f"is not a defined profile; available: {available}"
            )
        if self.forward_control is not None:
            self.forward_control.validate()

    def to_mapping(self) -> dict[str, Any]:
        return _to_mapping(self)

    def simulation_case(self, name: str) -> SimulationCaseDefinition:
        for case in self.simulations:
            if case.name == name:
                return case
        raise KeyError(f"unknown simulation case: {name}")

    def calibration_profile(self, name: str = "measured_replay") -> GreenhouseCalibrationProfile:
        for profile in self.calibration_profiles:
            if profile.name == name:
                return profile
        raise KeyError(f"unknown calibration profile: {name}")

    def to_greenhouse_unit_parameters(self) -> GreenhouseUnitParameters:
        self.validate()
        envelope_assembly = self.envelope.to_assembly(floor_area_m2=self.geometry.floor_area_m2)
        return GreenhouseUnitParameters(
            floor_area_m2=self.geometry.floor_area_m2,
            height_m=self.geometry.effective_height_m,
            # CO2 and vapour share the air volume with sensible heat, so both capacitances are
            # derived from the same height rather than left at the class defaults (which imply a
            # 4.0 m house for CO2 and a 1.35 m one for vapour).
            co2_capacity_m=self.geometry.effective_height_m,
            vapour_capacity_pa_s_kg=(
                WATER_VAPOUR_GAS_CONSTANT_J_KG_K * VAPOUR_CAPACITY_REFERENCE_TEMPERATURE_K
            )
            / self.geometry.effective_height_m,
            roof_vent=self.equipment.ventilation.to_roof_vent(floor_area_m2=self.geometry.floor_area_m2),
            envelope_u_w_m2_k=self.envelope.effective_cover_u_w_m2_k(floor_area_m2=self.geometry.floor_area_m2),
            envelope_assembly=envelope_assembly,
            lighting_heat_fraction=self.equipment.lighting.heat_fraction,
            transpiration_sensible_fraction=self.crop.transpiration_sensible_fraction,
            canopy_node_enabled=self.crop.canopy_node_enabled,
            canopy_air_heat_exchange_w_m2_k_per_lai=self.crop.canopy_air_heat_exchange_w_m2_k_per_lai,
            thermal_mass_node_enabled=self.crop.thermal_mass_node_enabled,
            thermal_mass_heat_capacity_j_m2_k=self.crop.thermal_mass_heat_capacity_j_m2_k,
            thermal_mass_air_heat_exchange_w_m2_k=self.crop.thermal_mass_air_heat_exchange_w_m2_k,
            thermal_mass_solar_absorption_fraction=self.crop.thermal_mass_solar_absorption_fraction,
            moisture_buffer_node_enabled=self.crop.moisture_buffer_node_enabled,
            moisture_buffer_capacity_kg_m2_pa=self.crop.moisture_buffer_capacity_kg_m2_pa,
            moisture_buffer_air_exchange_kg_m2_s_pa=self.crop.moisture_buffer_air_exchange_kg_m2_s_pa,
            lighting_par_umol_j=self.equipment.lighting.par_efficiency_umol_j,
            co2_ventilation_exchange_multiplier=self.equipment.co2.ventilation_loss_multiplier,
            co2_local_mixing=self.equipment.co2_mixing.to_local_mixing(),
            cover_condensation=self.envelope.to_cover_condensation_surface(),
            screen_condensation=self.envelope.to_screen_condensation_surface(),
            floor_condensation=self.envelope.to_floor_condensation_surface(),
            dehumidifier=self.equipment.humidity.to_dehumidifier(),
            fogging_system=self.equipment.humidity.to_fogging_system(),
        )

    def to_greenhouse_1_parameters(self) -> Greenhouse1Parameters:
        self.validate()
        total_share = self.equipment.low_pipe_heat_share + self.equipment.upper_pipe_heat_share
        return Greenhouse1Parameters(
            surface_m2=self.geometry.floor_area_m2,
            base_height_m=self.geometry.gutter_height_m,
            screen_extra_height_m=max(0.0, self.geometry.effective_height_m - self.geometry.gutter_height_m),
            cover_slope_rad=self.geometry.cover_slope_rad or Greenhouse1Parameters().cover_slope_rad,
            cover_u_w_m2_k=self.envelope.effective_cover_u_w_m2_k(floor_area_m2=self.geometry.floor_area_m2),
            screen_heat_loss_reduction=self.envelope.screen_heat_loss_reduction,
            screen_solar_reduction=self.envelope.screen_solar_reduction,
            illumination_power_w_m2=self.equipment.lighting.installed_power_w_m2,
            illumination_heat_fraction=self.equipment.lighting.heat_fraction,
            low_pipe_heat_share=self.equipment.low_pipe_heat_share / total_share,
            upper_pipe_heat_share=self.equipment.upper_pipe_heat_share / total_share,
            co2_injection_capacity_mg_m2_s=self.equipment.effective_co2_injection_capacity_mg_m2_s,
            empirical=self.empirical,
        )

    def greenhouse_asset(self) -> Greenhouse:
        return self.geometry.to_greenhouse_asset(name=self.project_id)

    def equipment_inventory(self) -> EquipmentInventory:
        self.validate()
        return self.equipment.to_inventory(floor_area_m2=self.geometry.floor_area_m2)


def _dataclass_from_mapping(model_type, mapping: dict[str, Any]):
    allowed = {field.name for field in fields(model_type)}
    unknown = set(mapping) - allowed
    if unknown:
        joined = ", ".join(sorted(unknown))
        raise ValueError(f"Unknown fields for {model_type.__name__}: {joined}")
    return model_type(**mapping)


def _reject_unknown(model_type, mapping: dict[str, Any]) -> dict[str, Any]:
    allowed = {field.name for field in fields(model_type)}
    unknown = set(mapping) - allowed
    if unknown:
        joined = ", ".join(sorted(unknown))
        raise ValueError(f"Unknown fields for {model_type.__name__}: {joined}")
    return mapping


def _to_mapping(value):
    if is_dataclass(value):
        return {key: _to_mapping(item) for key, item in asdict(value).items()}
    if isinstance(value, tuple):
        return [_to_mapping(item) for item in value]
    if isinstance(value, list):
        return [_to_mapping(item) for item in value]
    if isinstance(value, dict):
        return {key: _to_mapping(item) for key, item in value.items()}
    return value


__all__ = [
    "CO2SourceDefinition",
    "CO2MixingDefinition",
    "CropDefinition",
    "EnvelopeBoundaryDefinition",
    "EnvelopeDefinition",
    "EquipmentDefinition",
    "EquipmentInventory",
    "GreenhouseCalibrationProfile",
    "GreenhouseGeometryDefinition",
    "GreenhouseProject",
    "HumidityControlDefinition",
    "IrrigationDefinition",
    "LightingDefinition",
    "ScreenDefinition",
    "SimulationCaseDefinition",
    "SiteDefinition",
    "VentilationDefinition",
    "WeatherFileDefinition",
]
