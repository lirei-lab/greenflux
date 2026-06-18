"""Fluid-flow heat-transfer correlations ported from ``Greenhouses``."""

from __future__ import annotations

from dataclasses import dataclass
from math import cos, log10, pi, sin, sqrt, tan
from typing import Sequence

from greenflux.equations.functions import transition_factor, transition_factor_alt


@dataclass(frozen=True)
class FluidProperties:
    """Transport properties needed by the single-phase correlations."""

    density_kg_m3: float
    dynamic_viscosity_pa_s: float
    thermal_conductivity_w_m_k: float
    specific_heat_j_kg_k: float | None = None
    prandtl_number: float | None = None

    def prandtl(self) -> float:
        if self.prandtl_number is not None:
            return self.prandtl_number
        if self.specific_heat_j_kg_k is None:
            raise ValueError("specific_heat_j_kg_k or prandtl_number is required")
        return (
            self.specific_heat_j_kg_k
            * self.dynamic_viscosity_pa_s
            / self.thermal_conductivity_w_m_k
        )

    def validate(self) -> None:
        _require_positive("density_kg_m3", self.density_kg_m3)
        _require_positive("dynamic_viscosity_pa_s", self.dynamic_viscosity_pa_s)
        _require_positive("thermal_conductivity_w_m_k", self.thermal_conductivity_w_m_k)
        if self.specific_heat_j_kg_k is not None:
            _require_positive("specific_heat_j_kg_k", self.specific_heat_j_kg_k)
        if self.prandtl_number is not None:
            _require_positive("prandtl_number", self.prandtl_number)


@dataclass(frozen=True)
class PipeGeometry:
    hydraulic_diameter_m: float
    cross_section_area_m2: float | None = None

    @property
    def d_h_m(self) -> float:
        return self.hydraulic_diameter_m

    @property
    def area_m2(self) -> float:
        if self.cross_section_area_m2 is not None:
            return self.cross_section_area_m2
        return pi * self.hydraulic_diameter_m**2 / 4

    def validate(self) -> None:
        _require_positive("hydraulic_diameter_m", self.hydraulic_diameter_m)
        _require_positive("cross_section_area_m2", self.area_m2)


@dataclass(frozen=True)
class PlateHeatExchangerGeometry:
    """Corrugated plate geometry from ``PartialPlateHeatExchangerCorrelation``."""

    corrugation_amplitude_m: float = 0.002
    corrugation_angle_rad: float = pi / 4
    corrugation_wavelength_m: float = 0.0126
    plate_width_m: float = 0.1
    hydraulic_diameter_m: float | None = None
    cross_section_area_m2: float | None = None
    enhancement_factor: float | None = None

    @property
    def wave_number(self) -> float:
        return 2 * pi * self.corrugation_amplitude_m / self.corrugation_wavelength_m

    @property
    def phi_area(self) -> float:
        if self.enhancement_factor is not None:
            return self.enhancement_factor
        x = self.wave_number
        return (1 + sqrt(1 + x**2) + 4 * sqrt(1 + x**2 / 2)) / 6

    @property
    def d_h_m(self) -> float:
        if self.hydraulic_diameter_m is not None:
            return self.hydraulic_diameter_m
        return 4 * self.corrugation_amplitude_m / self.phi_area

    @property
    def area_m2(self) -> float:
        if self.cross_section_area_m2 is not None:
            return self.cross_section_area_m2
        return 2 * self.corrugation_amplitude_m * self.plate_width_m

    def validate(self) -> None:
        _require_positive("corrugation_amplitude_m", self.corrugation_amplitude_m)
        _require_positive("corrugation_angle_rad", self.corrugation_angle_rad)
        _require_positive("corrugation_wavelength_m", self.corrugation_wavelength_m)
        _require_positive("plate_width_m", self.plate_width_m)
        _require_positive("hydraulic_diameter_m", self.d_h_m)
        _require_positive("cross_section_area_m2", self.area_m2)
        _require_positive("enhancement_factor", self.phi_area)


@dataclass(frozen=True)
class CorrelationResult:
    heat_transfer_coefficient_w_m2_k: float
    nusselt_number: float
    reynolds_number: float
    prandtl_number: float
    velocity_m_s: float


@dataclass(frozen=True)
class HeatFlowResult:
    heat_transfer_coefficients_w_m2_k: tuple[float, ...]
    heat_flows_w_m2: tuple[float, ...]

    @property
    def total_heat_flow_w_m2(self) -> float:
        return sum(self.heat_flows_w_m2)


def constant_single_phase_heat_transfer(
    heat_transfer_coefficient_w_m2_k: float = 1000.0,
) -> float:
    """Constant single-phase coefficient from ``SinglePhaseCorrelations.Constant``."""

    _require_positive("heat_transfer_coefficient_w_m2_k", heat_transfer_coefficient_w_m2_k)
    return heat_transfer_coefficient_w_m2_k


def dittus_boelter_1930(
    *,
    mass_flow_kg_s: float,
    properties: FluidProperties,
    geometry: PipeGeometry | PlateHeatExchangerGeometry,
    factor: float = 0.023,
    reynolds_exponent: float = 0.8,
    prandtl_exponent: float = 0.4,
) -> CorrelationResult:
    """Dittus-Boelter turbulent single-phase correlation."""

    properties.validate()
    geometry.validate()
    pr = min(100.0, properties.prandtl())
    eta = min(10.0, properties.dynamic_viscosity_pa_s)
    lam = min(10.0, properties.thermal_conductivity_w_m_k)
    _require_positive("prandtl_number", pr)
    velocity = abs(mass_flow_kg_s / properties.density_kg_m3) / geometry.area_m2
    reynolds = properties.density_kg_m3 * velocity * geometry.d_h_m / eta
    nusselt = factor * reynolds**reynolds_exponent * pr**prandtl_exponent
    return CorrelationResult(
        heat_transfer_coefficient_w_m2_k=nusselt * lam / geometry.d_h_m,
        nusselt_number=nusselt,
        reynolds_number=reynolds,
        prandtl_number=pr,
        velocity_m_s=velocity,
    )


def gnielinski_2010(
    *,
    mass_flow_kg_s: float,
    properties: FluidProperties,
    geometry: PipeGeometry,
    length_m: float = 0.250,
) -> CorrelationResult:
    """Gnielinski pipe-flow correlation with the Modelica smooth transition."""

    properties.validate()
    geometry.validate()
    _require_positive("length_m", length_m)
    if properties.specific_heat_j_kg_k is None:
        raise ValueError("specific_heat_j_kg_k is required for Gnielinski2010")

    eta = properties.dynamic_viscosity_pa_s
    lam = properties.thermal_conductivity_w_m_k
    pr = properties.specific_heat_j_kg_k * eta / lam
    _require_positive("prandtl_number", pr)
    velocity = mass_flow_kg_s / properties.density_kg_m3 / geometry.area_m2
    reynolds = properties.density_kg_m3 * abs(velocity) * geometry.hydraulic_diameter_m / eta
    reynolds_laminar = min(reynolds, 2300.0)
    reynolds_turbulent = max(reynolds, 1e4)

    d_i = geometry.hydraulic_diameter_m
    nu_lam_1 = 3.66
    nu_lam_2 = 1.615 * (reynolds_laminar * pr * d_i / length_m) ** (1 / 3)
    nu_lam_3 = (2 / (1 + 22 * pr)) ** (1 / 6) * (
        reynolds_laminar * pr * d_i / length_m
    ) ** (1 / 2)
    nu_laminar = (nu_lam_1**3 + 0.7**3 + (nu_lam_2 - 0.7) ** 3 + nu_lam_3**3) ** (
        1 / 3
    )

    friction = (1.80 * log10(reynolds_turbulent) - 1.50) ** (-2)
    numerator = (friction / 8) * reynolds_turbulent * pr
    denominator = 1 + 12.7 * sqrt(friction / 8) * (pr ** (2 / 3) - 1)
    nu_turbulent = numerator / denominator * (1 + (d_i / length_m) ** (2 / 3))

    gamma = transition_factor(start=2300.0, stop=1e4, position=reynolds)
    nusselt = (1 - gamma) * nu_laminar + gamma * nu_turbulent
    return CorrelationResult(
        heat_transfer_coefficient_w_m2_k=nusselt * lam / d_i,
        nusselt_number=nusselt,
        reynolds_number=reynolds,
        prandtl_number=pr,
        velocity_m_s=velocity,
    )


def martin_2010(
    *,
    mass_flow_kg_s: float,
    properties: FluidProperties,
    geometry: PlateHeatExchangerGeometry,
    re_turbulent: float = 2000.0,
    re_transition_range: float = 100.0,
    c_q: float = 0.122,
    q: float = 0.374,
    b_0: float = 64.0,
    b_1: float = 597.0,
    c_1: float = 3.850,
    k_1: float = 39.0,
    n: float = 0.289,
    a: float = 3.800,
    b: float = 0.180,
    c: float = 0.360,
    plate_length_m: float = 0.2,
    wall_viscosity_pa_s: float | None = None,
) -> CorrelationResult:
    """Martin 2010 plate heat-exchanger correlation."""

    properties.validate()
    geometry.validate()
    _require_positive("plate_length_m", plate_length_m)
    pr = min(100.0, properties.prandtl())
    eta = min(10.0, properties.dynamic_viscosity_pa_s)
    wall_eta = min(10.0, wall_viscosity_pa_s if wall_viscosity_pa_s is not None else eta)
    lam = min(10.0, properties.thermal_conductivity_w_m_k)
    _require_positive("wall_viscosity_pa_s", wall_eta)

    velocity = mass_flow_kg_s / properties.density_kg_m3 / geometry.area_m2
    reynolds = properties.density_kg_m3 * abs(velocity) * geometry.d_h_m / eta
    _require_positive("reynolds_number", reynolds)

    lam_turb = transition_factor(
        start=re_turbulent - re_transition_range,
        stop=re_turbulent + re_transition_range,
        position=reynolds,
    )
    xi_0_lam = b_0 / reynolds
    xi_0_tur = (1.8 * log10(reynolds) - 1.5) ** (-2)
    xi_0 = (1 - lam_turb) * xi_0_lam + lam_turb * xi_0_tur
    xi_1_lam = b_1 / reynolds + c_1
    xi_1_tur = k_1 / reynolds**n
    xi_1 = a * ((1 - lam_turb) * xi_1_lam + lam_turb * xi_1_tur)

    phi = geometry.corrugation_angle_rad
    part1 = cos(phi) / sqrt(b * tan(phi) + c * sin(phi) + xi_0 / cos(phi))
    part2 = (1 - cos(phi)) / sqrt(xi_1)
    xi = 1 / (part1 + part2) ** 2
    hagen = xi / 2 * reynolds**2
    nusselt = c_q * pr ** (1 / 3) * (eta / wall_eta) ** (1 / 6) * (
        2 * hagen * sin(2 * phi)
    ) ** q
    alpha = nusselt * lam / geometry.d_h_m
    return CorrelationResult(
        heat_transfer_coefficient_w_m2_k=geometry.phi_area * alpha,
        nusselt_number=nusselt,
        reynolds_number=reynolds,
        prandtl_number=pr,
        velocity_m_s=velocity,
    )


def muley_manglik_1999(
    *,
    mass_flow_kg_s: float,
    properties: FluidProperties,
    geometry: PlateHeatExchangerGeometry,
    re_laminar: float = 400.0,
    re_turbulent: float = 1000.0,
    wall_viscosity_pa_s: float | None = None,
) -> CorrelationResult:
    """Muley-Manglik 1999 plate heat-exchanger correlation."""

    properties.validate()
    geometry.validate()
    pr = min(100.0, properties.prandtl())
    eta = min(10.0, properties.dynamic_viscosity_pa_s)
    wall_eta = min(10.0, wall_viscosity_pa_s if wall_viscosity_pa_s is not None else eta)
    lam = min(10.0, properties.thermal_conductivity_w_m_k)
    _require_positive("wall_viscosity_pa_s", wall_eta)

    velocity = abs(mass_flow_kg_s / properties.density_kg_m3) / geometry.area_m2
    reynolds = properties.density_kg_m3 * velocity * geometry.d_h_m / eta
    phi = geometry.corrugation_angle_rad
    common = pr ** (1 / 3) * (eta / wall_eta) ** 0.14
    nu_laminar = 0.44 * (phi / (pi / 6)) ** 0.38 * reynolds ** (1 / 2) * common
    nu_turbulent = (
        (2.668e-1 - 6.967e-3 * phi + 7.244e-5 * phi**2)
        * (2.078e1 - 5.094e1 * geometry.phi_area + 4.116e1 * geometry.phi_area**2 - 1.015e1 * geometry.phi_area**3)
        * reynolds ** (0.728 + 0.0543 * sin(pi * phi / (pi / 4) + 3.7))
        * common
    )
    lam_tur = transition_factor(start=re_laminar, stop=re_turbulent, position=reynolds)
    nusselt = (1 - lam_tur) * nu_laminar + lam_tur * nu_turbulent
    alpha = nusselt * lam / geometry.d_h_m
    return CorrelationResult(
        heat_transfer_coefficient_w_m2_k=geometry.phi_area * alpha,
        nusselt_number=nusselt,
        reynolds_number=reynolds,
        prandtl_number=pr,
        velocity_m_s=velocity,
    )


def nominal_average_heat_transfer(
    liquid_w_m2_k: float,
    two_phase_w_m2_k: float,
    vapor_w_m2_k: float,
) -> float:
    """Average nominal coefficient used by ``HeatTransfer.Constant``."""

    for name, value in (
        ("liquid_w_m2_k", liquid_w_m2_k),
        ("two_phase_w_m2_k", two_phase_w_m2_k),
        ("vapor_w_m2_k", vapor_w_m2_k),
    ):
        _require_positive(name, value)
    return (liquid_w_m2_k + two_phase_w_m2_k + vapor_w_m2_k) / 3


def mass_flow_dependence_coefficient(
    *,
    nominal_heat_transfer_w_m2_k: float,
    mass_flow_kg_s: float,
    nominal_mass_flow_kg_s: float,
    exponent: float = 0.8,
    offset: float = 1e-5,
) -> float:
    """Mass-flow scaling from ``MassFlowDependence``."""

    _require_positive("nominal_heat_transfer_w_m2_k", nominal_heat_transfer_w_m2_k)
    _require_positive("nominal_mass_flow_kg_s", nominal_mass_flow_kg_s)
    if exponent < 0:
        raise ValueError("exponent must be non-negative")
    ratio = abs(mass_flow_kg_s / nominal_mass_flow_kg_s)
    return nominal_heat_transfer_w_m2_k * (offset + ratio**exponent)


def constant_heat_transfer_per_area(
    *,
    liquid_w_m2_k: float,
    two_phase_w_m2_k: float,
    vapor_w_m2_k: float,
    wall_temperatures_k: Sequence[float],
    fluid_temperatures_k: Sequence[float],
) -> HeatFlowResult:
    """Zone-wise ``HeatTransfer.Constant`` heat fluxes."""

    coefficient = nominal_average_heat_transfer(liquid_w_m2_k, two_phase_w_m2_k, vapor_w_m2_k)
    return heat_flows_per_area(
        heat_transfer_coefficients_w_m2_k=coefficient,
        wall_temperatures_k=wall_temperatures_k,
        fluid_temperatures_k=fluid_temperatures_k,
    )


def mass_flow_dependence_heat_transfer_per_area(
    *,
    liquid_w_m2_k: float,
    two_phase_w_m2_k: float,
    vapor_w_m2_k: float,
    mass_flow_kg_s: float,
    nominal_mass_flow_kg_s: float,
    wall_temperatures_k: Sequence[float],
    fluid_temperatures_k: Sequence[float],
    exponent: float = 0.8,
    offset: float = 1e-5,
) -> HeatFlowResult:
    """Zone-wise ``MassFlowDependence`` heat fluxes."""

    nominal = nominal_average_heat_transfer(liquid_w_m2_k, two_phase_w_m2_k, vapor_w_m2_k)
    coefficient = mass_flow_dependence_coefficient(
        nominal_heat_transfer_w_m2_k=nominal,
        mass_flow_kg_s=mass_flow_kg_s,
        nominal_mass_flow_kg_s=nominal_mass_flow_kg_s,
        exponent=exponent,
        offset=offset,
    )
    return heat_flows_per_area(
        heat_transfer_coefficients_w_m2_k=coefficient,
        wall_temperatures_k=wall_temperatures_k,
        fluid_temperatures_k=fluid_temperatures_k,
    )


def single_phase_heat_transfer_per_area(
    *,
    correlation: CorrelationResult | float,
    wall_temperatures_k: Sequence[float],
    fluid_temperatures_k: Sequence[float],
) -> HeatFlowResult:
    """Zone-wise ``SinglePhase`` heat fluxes using one correlated coefficient."""

    if isinstance(correlation, CorrelationResult):
        coefficient = correlation.heat_transfer_coefficient_w_m2_k
    else:
        coefficient = float(correlation)
    return heat_flows_per_area(
        heat_transfer_coefficients_w_m2_k=coefficient,
        wall_temperatures_k=wall_temperatures_k,
        fluid_temperatures_k=fluid_temperatures_k,
    )


def smoothed_nominal_heat_transfer(
    *,
    vapor_quality: float,
    liquid_w_m2_k: float,
    two_phase_w_m2_k: float,
    vapor_w_m2_k: float,
    smoothing_range: float = 0.2,
    force_phase: int = 0,
) -> float:
    """Smooth liquid/two-phase/vapor nominal coefficient."""

    for name, value in (
        ("liquid_w_m2_k", liquid_w_m2_k),
        ("two_phase_w_m2_k", two_phase_w_m2_k),
        ("vapor_w_m2_k", vapor_w_m2_k),
    ):
        _require_positive(name, value)
    if smoothing_range <= 0:
        raise ValueError("smoothing_range must be positive")
    if force_phase == 0:
        ltp = transition_factor_alt(switch=0.0, trans=smoothing_range, position=vapor_quality)
        tpv = transition_factor_alt(switch=1.0, trans=smoothing_range, position=vapor_quality)
        lv = transition_factor(start=0.0, stop=1.0, position=vapor_quality)
    elif force_phase == 1:
        ltp = 0.0
        tpv = 1.0
        lv = 0.0
    elif force_phase == 2:
        ltp = 1.0
        tpv = 0.0
        lv = transition_factor(start=0.0, stop=1.0, position=vapor_quality)
    elif force_phase == 3:
        ltp = 0.0
        tpv = 1.0
        lv = 1.0
    else:
        raise ValueError("force_phase must be 0, 1, 2, or 3")

    nominal_ltp = (1 - ltp) * liquid_w_m2_k + ltp * two_phase_w_m2_k
    nominal_tpv = (1 - tpv) * two_phase_w_m2_k + tpv * vapor_w_m2_k
    return (1 - lv) * nominal_ltp + lv * nominal_tpv


def smoothed_heat_transfer_coefficient(
    *,
    vapor_quality: float,
    liquid_w_m2_k: float,
    two_phase_w_m2_k: float,
    vapor_w_m2_k: float,
    mass_flow_kg_s: float,
    nominal_mass_flow_kg_s: float,
    smoothing_range: float = 0.2,
    mass_flow_exponent: float = 0.8,
    force_phase: int = 0,
) -> float:
    """Coefficient from ``Smoothed`` including mass-flow scaling."""

    nominal = smoothed_nominal_heat_transfer(
        vapor_quality=vapor_quality,
        liquid_w_m2_k=liquid_w_m2_k,
        two_phase_w_m2_k=two_phase_w_m2_k,
        vapor_w_m2_k=vapor_w_m2_k,
        smoothing_range=smoothing_range,
        force_phase=force_phase,
    )
    _require_positive("nominal_mass_flow_kg_s", nominal_mass_flow_kg_s)
    if mass_flow_exponent < 0:
        raise ValueError("mass_flow_exponent must be non-negative")
    mass_flow_factor = abs(mass_flow_kg_s / nominal_mass_flow_kg_s) ** mass_flow_exponent
    return nominal * mass_flow_factor


def smoothed_heat_transfer_per_area(
    *,
    vapor_quality: float,
    liquid_w_m2_k: float,
    two_phase_w_m2_k: float,
    vapor_w_m2_k: float,
    mass_flow_kg_s: float,
    nominal_mass_flow_kg_s: float,
    wall_temperatures_k: Sequence[float],
    fluid_temperatures_k: Sequence[float],
    smoothing_range: float = 0.2,
    mass_flow_exponent: float = 0.8,
    force_phase: int = 0,
) -> HeatFlowResult:
    """Zone-wise ``Smoothed`` heat fluxes."""

    coefficient = smoothed_heat_transfer_coefficient(
        vapor_quality=vapor_quality,
        liquid_w_m2_k=liquid_w_m2_k,
        two_phase_w_m2_k=two_phase_w_m2_k,
        vapor_w_m2_k=vapor_w_m2_k,
        mass_flow_kg_s=mass_flow_kg_s,
        nominal_mass_flow_kg_s=nominal_mass_flow_kg_s,
        smoothing_range=smoothing_range,
        mass_flow_exponent=mass_flow_exponent,
        force_phase=force_phase,
    )
    return heat_flows_per_area(
        heat_transfer_coefficients_w_m2_k=coefficient,
        wall_temperatures_k=wall_temperatures_k,
        fluid_temperatures_k=fluid_temperatures_k,
    )


def heat_flow_per_area(
    *,
    heat_transfer_coefficient_w_m2_k: float,
    wall_temperature_k: float,
    fluid_temperature_k: float,
) -> float:
    return heat_transfer_coefficient_w_m2_k * (wall_temperature_k - fluid_temperature_k)


def linear_exchange(
    *,
    coefficient: float,
    driver: float,
    local: float,
) -> float:
    """Linear driving-force exchange flux ``coefficient * (driver - local)``.

    Positive when ``driver`` exceeds ``local`` — a source *into* the local node.
    Units follow the coefficient: a W/m^2/K coefficient yields a W/m^2 heat
    flux, a kg/m^2/s/Pa coefficient yields a kg/m^2/s vapour flux. No capacity
    division happens here (that stays in each caller's assembly, D-02), so the
    explicit fixed-step path and the IVP derivative share this one formula and
    cannot drift (D-01).
    """

    return coefficient * (driver - local)


def heat_flows_per_area(
    *,
    heat_transfer_coefficients_w_m2_k: float | Sequence[float],
    wall_temperatures_k: Sequence[float],
    fluid_temperatures_k: Sequence[float],
) -> HeatFlowResult:
    """Apply ``q_dot = U * (T_wall - T_fluid)`` zone-wise."""

    if len(wall_temperatures_k) != len(fluid_temperatures_k):
        raise ValueError("temperature sequences must have the same length")
    if isinstance(heat_transfer_coefficients_w_m2_k, (float, int)):
        coefficients = tuple(float(heat_transfer_coefficients_w_m2_k) for _ in wall_temperatures_k)
    else:
        coefficients = tuple(float(value) for value in heat_transfer_coefficients_w_m2_k)
        if len(coefficients) != len(wall_temperatures_k):
            raise ValueError("coefficient sequence must match temperature length")
    flows = tuple(
        heat_flow_per_area(
            heat_transfer_coefficient_w_m2_k=coefficient,
            wall_temperature_k=wall_temperature,
            fluid_temperature_k=fluid_temperature,
        )
        for coefficient, wall_temperature, fluid_temperature in zip(
            coefficients, wall_temperatures_k, fluid_temperatures_k
        )
    )
    return HeatFlowResult(coefficients, flows)


def ideal_fluid_temperatures(wall_temperatures_k: Sequence[float]) -> tuple[float, ...]:
    """Ideal heat transfer without thermal resistance: fluid follows the wall."""

    return tuple(wall_temperatures_k)


def _require_positive(name: str, value: float) -> None:
    if value <= 0:
        raise ValueError(f"{name} must be positive")


__all__ = [
    "CorrelationResult",
    "FluidProperties",
    "HeatFlowResult",
    "PipeGeometry",
    "PlateHeatExchangerGeometry",
    "constant_heat_transfer_per_area",
    "constant_single_phase_heat_transfer",
    "dittus_boelter_1930",
    "gnielinski_2010",
    "heat_flow_per_area",
    "heat_flows_per_area",
    "ideal_fluid_temperatures",
    "linear_exchange",
    "martin_2010",
    "mass_flow_dependence_coefficient",
    "mass_flow_dependence_heat_transfer_per_area",
    "muley_manglik_1999",
    "nominal_average_heat_transfer",
    "single_phase_heat_transfer_per_area",
    "smoothed_heat_transfer_coefficient",
    "smoothed_heat_transfer_per_area",
    "smoothed_nominal_heat_transfer",
]
