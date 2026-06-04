"""Heating equipment models."""

from __future__ import annotations

from dataclasses import dataclass

from greenflux.flows.heat_transfer import pipe_free_convection_heat_flow


@dataclass(frozen=True)
class BoilerResult:
    delivered_heat_w: float
    fuel_power_w: float
    unmet_heat_w: float


@dataclass(frozen=True)
class Boiler:
    nominal_heat_power_w: float
    efficiency: float = 0.9

    def __post_init__(self) -> None:
        if self.nominal_heat_power_w < 0.0:
            raise ValueError("nominal_heat_power_w must be non-negative")
        if self.efficiency <= 0.0 or self.efficiency > 1.0:
            raise ValueError("efficiency must be in (0, 1]")

    def meet_load(self, requested_heat_w: float) -> BoilerResult:
        requested = max(0.0, requested_heat_w)
        delivered = min(requested, self.nominal_heat_power_w)
        return BoilerResult(
            delivered_heat_w=delivered,
            fuel_power_w=delivered / self.efficiency,
            unmet_heat_w=requested - delivered,
        )


@dataclass(frozen=True)
class PipeCircuitResult:
    heat_flow_w: float
    outlet_temperature_k: float
    delta_t_k: float


@dataclass(frozen=True)
class PipeCircuit:
    ua_w_k: float
    water_heat_capacity_j_kg_k: float = 4180.0

    def __post_init__(self) -> None:
        if self.ua_w_k < 0.0:
            raise ValueError("ua_w_k must be non-negative")
        if self.water_heat_capacity_j_kg_k <= 0.0:
            raise ValueError("water_heat_capacity_j_kg_k must be positive")

    def exchange(self, *, inlet_temperature_k: float, air_temperature_k: float, mass_flow_kg_s: float) -> PipeCircuitResult:
        if mass_flow_kg_s <= 0.0 or self.ua_w_k == 0.0:
            return PipeCircuitResult(heat_flow_w=0.0, outlet_temperature_k=inlet_temperature_k, delta_t_k=0.0)
        capacity_rate = mass_flow_kg_s * self.water_heat_capacity_j_kg_k
        effectiveness = self.ua_w_k / (self.ua_w_k + capacity_rate)
        heat_flow = capacity_rate * effectiveness * max(0.0, inlet_temperature_k - air_temperature_k)
        delta_t = heat_flow / capacity_rate
        return PipeCircuitResult(
            heat_flow_w=heat_flow,
            outlet_temperature_k=inlet_temperature_k - delta_t,
            delta_t_k=delta_t,
        )


@dataclass(frozen=True)
class HeatingPipeSegment:
    length_m: float
    diameter_m: float
    free_pipe: bool = True

    def __post_init__(self) -> None:
        if self.length_m <= 0.0:
            raise ValueError("length_m must be positive")
        if self.diameter_m <= 0.0:
            raise ValueError("diameter_m must be positive")

    def heat_flow_w(
        self,
        *,
        floor_area_m2: float,
        pipe_temperature_k: float,
        air_temperature_k: float,
    ) -> float:
        return pipe_free_convection_heat_flow(
            floor_area_m2=floor_area_m2,
            pipe_diameter_m=self.diameter_m,
            pipe_length_per_floor_area_m_m2=self.length_m / floor_area_m2,
            pipe_temperature_k=pipe_temperature_k,
            air_temperature_k=air_temperature_k,
            free_pipe=self.free_pipe,
        )


@dataclass(frozen=True)
class PipeHeatingNetworkResult:
    heat_flow_w: float
    heat_flux_w_m2: float
    segment_heat_flows_w: tuple[float, ...]


@dataclass(frozen=True)
class PipeHeatingNetwork:
    floor_area_m2: float
    segments: tuple[HeatingPipeSegment, ...]
    heat_transfer_multiplier: float = 1.0

    def __post_init__(self) -> None:
        if self.floor_area_m2 <= 0.0:
            raise ValueError("floor_area_m2 must be positive")
        if not self.segments:
            raise ValueError("segments must not be empty")
        if self.heat_transfer_multiplier < 0.0:
            raise ValueError("heat_transfer_multiplier must be non-negative")

    def heat_output(self, *, pipe_temperature_k: float, air_temperature_k: float) -> PipeHeatingNetworkResult:
        heat_flows = tuple(
            self.heat_transfer_multiplier
            * segment.heat_flow_w(
                floor_area_m2=self.floor_area_m2,
                pipe_temperature_k=pipe_temperature_k,
                air_temperature_k=air_temperature_k,
            )
            for segment in self.segments
        )
        total = max(0.0, sum(heat_flows))
        return PipeHeatingNetworkResult(
            heat_flow_w=total,
            heat_flux_w_m2=total / self.floor_area_m2,
            segment_heat_flows_w=heat_flows,
        )

    @classmethod
    def greenlight_grow_pipe(cls, *, floor_area_m2: float = 144.0, heat_transfer_multiplier: float = 1.0) -> "PipeHeatingNetwork":
        return cls(
            floor_area_m2=floor_area_m2,
            heat_transfer_multiplier=heat_transfer_multiplier,
            segments=(
                HeatingPipeSegment(length_m=94.5, diameter_m=0.035),
                HeatingPipeSegment(length_m=70.0, diameter_m=0.029),
                HeatingPipeSegment(length_m=9.4, diameter_m=0.064),
                HeatingPipeSegment(length_m=37.0, diameter_m=0.051),
            ),
        )

    @classmethod
    def greenlight_pipe_rail(cls, *, floor_area_m2: float = 144.0, heat_transfer_multiplier: float = 1.0) -> "PipeHeatingNetwork":
        return cls(
            floor_area_m2=floor_area_m2,
            heat_transfer_multiplier=heat_transfer_multiplier,
            segments=(
                HeatingPipeSegment(length_m=166.8, diameter_m=0.051),
                HeatingPipeSegment(length_m=6.0, diameter_m=0.029),
                HeatingPipeSegment(length_m=19.2, diameter_m=0.058),
            ),
        )
