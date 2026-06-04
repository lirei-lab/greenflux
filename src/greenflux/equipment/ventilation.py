"""Ventilation and infiltration equipment models."""

from __future__ import annotations

from dataclasses import dataclass

from greenflux.flows.ventilation import VentilationRates, forced_ventilation_rate, natural_ventilation_rate_2


@dataclass(frozen=True)
class VentilationOutput:
    air_exchange_m3_m2_s: float
    top_exchange_m3_m2_s: float = 0.0
    electric_power_w_m2: float = 0.0
    flow_reduction_factor: float = 1.0
    leakage_exchange_m3_m2_s: float = 0.0


@dataclass(frozen=True)
class RoofVent:
    roof_to_floor_area_ratio: float = 0.1
    discharge_coefficient: float = 0.75
    wind_pressure_coefficient: float = 0.09
    vent_height_m: float = 0.68
    leakage_coefficient: float = 1.5e-4
    flow_resistance_coefficient: float = 0.0
    screen_flow_resistance_coefficient: float = 0.0

    def __post_init__(self) -> None:
        if self.roof_to_floor_area_ratio < 0.0:
            raise ValueError("roof_to_floor_area_ratio must be non-negative")
        if self.discharge_coefficient < 0.0:
            raise ValueError("discharge_coefficient must be non-negative")
        if self.wind_pressure_coefficient < 0.0:
            raise ValueError("wind_pressure_coefficient must be non-negative")
        if self.vent_height_m <= 0.0:
            raise ValueError("vent_height_m must be positive")
        if self.leakage_coefficient < 0.0:
            raise ValueError("leakage_coefficient must be non-negative")
        if self.flow_resistance_coefficient < 0.0:
            raise ValueError("flow_resistance_coefficient must be non-negative")
        if self.screen_flow_resistance_coefficient < 0.0:
            raise ValueError("screen_flow_resistance_coefficient must be non-negative")

    def exchange(
        self,
        *,
        opening: float,
        wind_speed_m_s: float,
        inside_temperature_k: float,
        outside_temperature_k: float,
        screen_closure: float = 0.0,
        thermal_screen: bool = False,
    ) -> VentilationOutput:
        rates = natural_ventilation_rate_2(
            thermal_screen=thermal_screen,
            discharge_coefficient=self.discharge_coefficient,
            wind_pressure_coefficient=self.wind_pressure_coefficient,
            roof_to_floor_area_ratio=self.roof_to_floor_area_ratio,
            vent_height_m=self.vent_height_m,
            leakage_coefficient=self.leakage_coefficient,
            flow_resistance_coefficient=self.flow_resistance_coefficient,
            screen_flow_resistance_coefficient=self.screen_flow_resistance_coefficient,
            screen_closure=screen_closure,
            roof_opening=opening,
            wind_speed_m_s=wind_speed_m_s,
            delta_t_k=inside_temperature_k - outside_temperature_k,
            temperature_a_k=inside_temperature_k,
            temperature_b_k=outside_temperature_k,
        )
        return _from_rates(rates)


@dataclass(frozen=True)
class FanVentilator:
    max_flow_m3_s: float
    floor_area_m2: float
    specific_power_w_per_m3_s: float = 600.0

    def __post_init__(self) -> None:
        if self.max_flow_m3_s < 0.0:
            raise ValueError("max_flow_m3_s must be non-negative")
        if self.floor_area_m2 <= 0.0:
            raise ValueError("floor_area_m2 must be positive")
        if self.specific_power_w_per_m3_s < 0.0:
            raise ValueError("specific_power_w_per_m3_s must be non-negative")

    def output(self, control: float) -> VentilationOutput:
        control = max(0.0, min(1.0, control))
        flow_m3_s = control * self.max_flow_m3_s
        return VentilationOutput(
            air_exchange_m3_m2_s=forced_ventilation_rate(
                floor_area_m2=self.floor_area_m2,
                forced_flow_m3_s=self.max_flow_m3_s,
                control=control,
            ),
            electric_power_w_m2=flow_m3_s * self.specific_power_w_per_m3_s / self.floor_area_m2,
        )


@dataclass(frozen=True)
class InfiltrationLeakage:
    base_exchange_m3_m2_s: float = 1.5e-4
    wind_gain_m3_m2_s_per_m_s: float = 2.0e-5

    def __post_init__(self) -> None:
        if self.base_exchange_m3_m2_s < 0.0:
            raise ValueError("base_exchange_m3_m2_s must be non-negative")
        if self.wind_gain_m3_m2_s_per_m_s < 0.0:
            raise ValueError("wind_gain_m3_m2_s_per_m_s must be non-negative")

    def output(self, *, wind_speed_m_s: float) -> VentilationOutput:
        if wind_speed_m_s < 0.0:
            raise ValueError("wind_speed_m_s must be non-negative")
        return VentilationOutput(
            air_exchange_m3_m2_s=self.base_exchange_m3_m2_s + self.wind_gain_m3_m2_s_per_m_s * wind_speed_m_s,
        )


def _from_rates(rates: VentilationRates) -> VentilationOutput:
    return VentilationOutput(
        air_exchange_m3_m2_s=rates.f_vent_air,
        top_exchange_m3_m2_s=rates.f_vent_top,
        flow_reduction_factor=rates.flow_reduction_factor,
        leakage_exchange_m3_m2_s=rates.leakage_rate,
    )


__all__ = ["FanVentilator", "InfiltrationLeakage", "RoofVent", "VentilationOutput"]
