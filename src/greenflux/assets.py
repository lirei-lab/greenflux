"""Greenhouse domain assets with optional EnergyDataModel inheritance."""

from __future__ import annotations

from dataclasses import dataclass, field

from greenflux.compat import EnergyDataModelHeatPump, NodeAsset


@dataclass(repr=False, kw_only=True)
class Greenhouse(NodeAsset):
    """A physical greenhouse asset."""

    floor_area_m2: float
    height_m: float = 4.0
    cover_type: str | None = None
    zones: list["GreenhouseZone"] = field(default_factory=list)

    @property
    def volume_m3(self) -> float:
        return self.floor_area_m2 * self.height_m


@dataclass(repr=False, kw_only=True)
class GreenhouseZone(NodeAsset):
    """A simulated greenhouse climate zone."""

    floor_area_m2: float
    height_m: float = 4.0

    @property
    def volume_m3(self) -> float:
        return self.floor_area_m2 * self.height_m


@dataclass(repr=False, kw_only=True)
class HeatingPipe(NodeAsset):
    """Heating pipe asset."""

    pipe_length_m: float | None = None
    nominal_mass_flow_kg_s: float | None = None


@dataclass(repr=False, kw_only=True)
class ThermalScreen(NodeAsset):
    """Movable thermal screen."""

    transmissivity: float | None = None
    porosity: float | None = None


@dataclass(repr=False, kw_only=True)
class Illumination(NodeAsset):
    """Supplementary greenhouse lighting."""

    installed_power_w: float | None = None
    par_efficiency_umol_j: float | None = None


@dataclass(repr=False, kw_only=True)
class GreenhouseHeatPump(EnergyDataModelHeatPump):
    """Heat pump parameters aligned with the Modelica HeatPump component."""

    second_law_efficiency: float = 0.4
    nominal_sink_temperature_k: float = 35.0 + 273.15
    nominal_source_temperature_k: float = 273.15
    startup_time_s: float = 60.0

    def cop_at(self, sink_temperature_k: float, source_temperature_k: float) -> float:
        if sink_temperature_k <= source_temperature_k:
            raise ValueError("sink temperature must be above source temperature")
        return self.second_law_efficiency * sink_temperature_k / (
            sink_temperature_k - source_temperature_k
        )


@dataclass(repr=False, kw_only=True)
class CHP(NodeAsset):
    """Combined heat and power unit based on the Greenhouses Modelica CHP."""

    total_efficiency: float = 0.9
    nominal_electrical_efficiency: float = 0.4
    nominal_thermal_efficiency: float = 0.5
    startup_time_s: float = 60.0
