"""Solar short-wave radiation balance ported from Modelica ``Solar_model``."""

from __future__ import annotations

from dataclasses import dataclass
from math import exp, isfinite

from greenflux.equations.functions import multilayer_tau_rho


def _validate_finite(name: str, value: float) -> None:
    if not isfinite(value):
        raise ValueError(f"{name} must be finite")


def _validate_non_negative(name: str, value: float) -> None:
    _validate_finite(name, value)
    if value < 0:
        raise ValueError(f"{name} must be non-negative")


def _validate_fraction(name: str, value: float) -> None:
    _validate_finite(name, value)
    if not 0.0 <= value <= 1.0:
        raise ValueError(f"{name} must be between 0 and 1")


@dataclass(frozen=True, kw_only=True)
class SolarModelParameters:
    """Optical and geometric parameters for ``Greenhouses.Components.Greenhouse.Solar_model``."""

    floor_area_m2: float = 1.0
    eta_glob_air: float = 0.1
    k1_par: float = 0.7
    k2_par: float = 0.7
    k_nir: float = 0.27
    rho_canopy_par: float = 0.07
    rho_canopy_nir: float = 0.35
    rho_floor_par: float = 0.07
    rho_floor_nir: float = 0.07
    tau_roof_par: float = 0.85
    rho_roof_par: float = 0.13
    tau_roof_nir: float = 0.85
    rho_roof_nir: float = 0.13
    tau_thermal_screen_par: float = 0.6
    rho_thermal_screen_par: float = 0.35
    tau_thermal_screen_nir: float = 0.6
    rho_thermal_screen_nir: float = 0.35
    eta_global_par: float = 0.5
    eta_global_nir: float = 0.5
    eta_global_to_par_umol_per_j: float = 2.3

    def validate(self) -> None:
        _validate_non_negative("floor_area_m2", self.floor_area_m2)
        if self.floor_area_m2 <= 0:
            raise ValueError("floor_area_m2 must be positive")
        _validate_fraction("eta_glob_air", self.eta_glob_air)
        _validate_non_negative("k1_par", self.k1_par)
        _validate_non_negative("k2_par", self.k2_par)
        _validate_non_negative("k_nir", self.k_nir)
        _validate_fraction("rho_canopy_par", self.rho_canopy_par)
        _validate_fraction("rho_canopy_nir", self.rho_canopy_nir)
        _validate_fraction("rho_floor_par", self.rho_floor_par)
        _validate_fraction("rho_floor_nir", self.rho_floor_nir)
        _validate_fraction("tau_roof_par", self.tau_roof_par)
        _validate_fraction("rho_roof_par", self.rho_roof_par)
        _validate_fraction("tau_roof_nir", self.tau_roof_nir)
        _validate_fraction("rho_roof_nir", self.rho_roof_nir)
        _validate_fraction("tau_thermal_screen_par", self.tau_thermal_screen_par)
        _validate_fraction("rho_thermal_screen_par", self.rho_thermal_screen_par)
        _validate_fraction("tau_thermal_screen_nir", self.tau_thermal_screen_nir)
        _validate_fraction("rho_thermal_screen_nir", self.rho_thermal_screen_nir)
        _validate_fraction("eta_global_par", self.eta_global_par)
        _validate_fraction("eta_global_nir", self.eta_global_nir)
        _validate_non_negative("eta_global_to_par_umol_per_j", self.eta_global_to_par_umol_per_j)


@dataclass(frozen=True, kw_only=True)
class SolarModelInputs:
    """Time-varying inputs for the solar model."""

    global_irradiance_w_m2: float = 0.0
    leaf_area_index: float = 1.0
    thermal_screen_closure: float = 0.0

    def validate(self) -> None:
        _validate_non_negative("global_irradiance_w_m2", self.global_irradiance_w_m2)
        _validate_non_negative("leaf_area_index", self.leaf_area_index)
        _validate_fraction("thermal_screen_closure", self.thermal_screen_closure)


@dataclass(frozen=True, kw_only=True)
class SolarModelResult:
    """Radiation fluxes and powers returned by :class:`SolarModel`."""

    cover_global_w_m2: float
    air_global_w_m2: float
    canopy_global_w_m2: float
    floor_global_w_m2: float
    cover_global_w: float
    air_global_w: float
    canopy_global_w: float
    floor_global_w: float
    transmitted_par_w_m2: float
    incident_nir_w_m2: float
    transmitted_global_above_canopy_w_m2: float
    canopy_sun_par_w_m2: float
    canopy_floor_reflected_par_w_m2: float
    canopy_sun_nir_w_m2: float
    canopy_par_w_m2: float
    canopy_par_umol_m2_s: float
    floor_sun_par_w_m2: float
    floor_sun_nir_w_m2: float
    tau_cover_par: float
    rho_cover_par: float
    alpha_cover_par: float
    tau_cover_nir: float
    rho_cover_nir: float
    alpha_cover_nir: float
    tau_canopy_floor_nir: float
    rho_canopy_floor_nir: float
    tau_cover_canopy_floor_nir: float
    rho_cover_canopy_floor_nir: float
    alpha_canopy_nir: float
    alpha_floor_nir: float

    @property
    def absorbed_global_w_m2(self) -> float:
        return self.cover_global_w_m2 + self.air_global_w_m2 + self.canopy_global_w_m2 + self.floor_global_w_m2

    def validate_non_negative_radiation(self, *, tolerance: float = 1e-9) -> None:
        for name, value in self.__dict__.items():
            if name.endswith(("_w_m2", "_w", "_umol_m2_s")) and value < -tolerance:
                raise ValueError(f"{name} must be non-negative")


class SolarModel:
    """Python port of ``Greenhouses.Components.Greenhouse.Solar_model``."""

    def __init__(self, parameters: SolarModelParameters | None = None) -> None:
        self.parameters = parameters or SolarModelParameters()
        self.parameters.validate()

    def compute(
        self,
        global_irradiance_w_m2: float = 0.0,
        *,
        leaf_area_index: float = 1.0,
        thermal_screen_closure: float = 0.0,
    ) -> SolarModelResult:
        inputs = SolarModelInputs(
            global_irradiance_w_m2=global_irradiance_w_m2,
            leaf_area_index=leaf_area_index,
            thermal_screen_closure=thermal_screen_closure,
        )
        inputs.validate()
        return solar_model(self.parameters, inputs)


def solar_model(parameters: SolarModelParameters, inputs: SolarModelInputs) -> SolarModelResult:
    """Compute solar absorption using the equations from ``Solar_model.mo``."""

    parameters.validate()
    inputs.validate()

    p = parameters
    i_glob = inputs.global_irradiance_w_m2
    lai = inputs.leaf_area_index
    sc = inputs.thermal_screen_closure

    tau_ml_cover_par, rho_ml_cover_par = multilayer_tau_rho(
        p.tau_roof_par,
        p.tau_thermal_screen_par,
        p.rho_roof_par,
        p.rho_thermal_screen_par,
    )
    tau_ml_cover_nir, rho_ml_cover_nir = multilayer_tau_rho(
        p.tau_roof_nir,
        p.tau_thermal_screen_nir,
        p.rho_roof_nir,
        p.rho_thermal_screen_nir,
    )

    tau_cover_par = (1.0 - sc) * p.tau_roof_par + sc * tau_ml_cover_par
    rho_cover_par = (1.0 - sc) * p.rho_roof_par + sc * rho_ml_cover_par
    tau_cover_nir = (1.0 - sc) * p.tau_roof_nir + sc * tau_ml_cover_nir
    rho_cover_nir = (1.0 - sc) * p.rho_roof_nir + sc * rho_ml_cover_nir

    alpha_cover_par = 1.0 - tau_cover_par - rho_cover_par
    alpha_cover_nir = 1.0 - tau_cover_nir - rho_cover_nir

    transmitted_par_w_m2 = i_glob * p.eta_global_par * tau_cover_par * (1.0 - p.eta_glob_air)
    incident_nir_w_m2 = i_glob * p.eta_global_nir * (1.0 - p.eta_glob_air)

    exp_k1_lai = exp(-p.k1_par * lai)
    exp_k2_lai = exp(-p.k2_par * lai)
    exp_knir_lai = exp(-p.k_nir * lai)

    tau_canopy_floor_nir, rho_canopy_floor_nir = multilayer_tau_rho(
        exp_knir_lai,
        1.0 - p.rho_floor_nir,
        p.rho_canopy_nir * (1.0 - exp_knir_lai),
        p.rho_floor_nir,
    )
    tau_cover_canopy_floor_nir, rho_cover_canopy_floor_nir = multilayer_tau_rho(
        tau_cover_nir,
        tau_canopy_floor_nir,
        rho_cover_nir,
        rho_canopy_floor_nir,
    )
    alpha_floor_nir = tau_cover_canopy_floor_nir
    alpha_canopy_nir = 1.0 - tau_cover_canopy_floor_nir - rho_cover_canopy_floor_nir

    cover_global_w_m2 = (alpha_cover_par * p.eta_global_par + alpha_cover_nir * p.eta_global_nir) * i_glob
    canopy_sun_par_w_m2 = transmitted_par_w_m2 * (1.0 - p.rho_canopy_par) * (1.0 - exp_k1_lai)
    canopy_floor_reflected_par_w_m2 = (
        transmitted_par_w_m2
        * exp_k1_lai
        * p.rho_floor_par
        * (1.0 - p.rho_canopy_par)
        * (1.0 - exp_k2_lai)
    )
    canopy_sun_nir_w_m2 = incident_nir_w_m2 * alpha_canopy_nir
    canopy_global_w_m2 = canopy_sun_par_w_m2 + canopy_floor_reflected_par_w_m2 + canopy_sun_nir_w_m2
    canopy_par_w_m2 = canopy_sun_par_w_m2 + canopy_floor_reflected_par_w_m2
    canopy_par_umol_m2_s = canopy_par_w_m2 / p.eta_global_par * p.eta_global_to_par_umol_per_j

    floor_sun_nir_w_m2 = incident_nir_w_m2 * alpha_floor_nir
    floor_sun_par_w_m2 = transmitted_par_w_m2 * exp_k1_lai * (1.0 - p.rho_floor_par)
    floor_global_w_m2 = floor_sun_nir_w_m2 + floor_sun_par_w_m2

    transmitted_global_above_canopy_w_m2 = i_glob * (1.0 - p.eta_glob_air) * (
        p.eta_global_par * tau_cover_par
        + p.eta_global_nir * (alpha_canopy_nir + alpha_floor_nir)
    )
    air_global_w_m2 = p.eta_glob_air * i_glob * (
        tau_cover_par * p.eta_global_par
        + (alpha_canopy_nir + alpha_floor_nir) * p.eta_global_nir
    )

    result = SolarModelResult(
        cover_global_w_m2=cover_global_w_m2,
        air_global_w_m2=air_global_w_m2,
        canopy_global_w_m2=canopy_global_w_m2,
        floor_global_w_m2=floor_global_w_m2,
        cover_global_w=cover_global_w_m2 * p.floor_area_m2,
        air_global_w=air_global_w_m2 * p.floor_area_m2,
        canopy_global_w=canopy_global_w_m2 * p.floor_area_m2,
        floor_global_w=floor_global_w_m2 * p.floor_area_m2,
        transmitted_par_w_m2=transmitted_par_w_m2,
        incident_nir_w_m2=incident_nir_w_m2,
        transmitted_global_above_canopy_w_m2=transmitted_global_above_canopy_w_m2,
        canopy_sun_par_w_m2=canopy_sun_par_w_m2,
        canopy_floor_reflected_par_w_m2=canopy_floor_reflected_par_w_m2,
        canopy_sun_nir_w_m2=canopy_sun_nir_w_m2,
        canopy_par_w_m2=canopy_par_w_m2,
        canopy_par_umol_m2_s=canopy_par_umol_m2_s,
        floor_sun_par_w_m2=floor_sun_par_w_m2,
        floor_sun_nir_w_m2=floor_sun_nir_w_m2,
        tau_cover_par=tau_cover_par,
        rho_cover_par=rho_cover_par,
        alpha_cover_par=alpha_cover_par,
        tau_cover_nir=tau_cover_nir,
        rho_cover_nir=rho_cover_nir,
        alpha_cover_nir=alpha_cover_nir,
        tau_canopy_floor_nir=tau_canopy_floor_nir,
        rho_canopy_floor_nir=rho_canopy_floor_nir,
        tau_cover_canopy_floor_nir=tau_cover_canopy_floor_nir,
        rho_cover_canopy_floor_nir=rho_cover_canopy_floor_nir,
        alpha_canopy_nir=alpha_canopy_nir,
        alpha_floor_nir=alpha_floor_nir,
    )
    result.validate_non_negative_radiation()
    return result


__all__ = [
    "SolarModel",
    "SolarModelInputs",
    "SolarModelParameters",
    "SolarModelResult",
    "solar_model",
]
