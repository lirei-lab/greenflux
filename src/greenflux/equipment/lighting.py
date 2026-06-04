"""Supplemental lighting equipment models."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LampOutput:
    electric_power_w_m2: float
    par_w_m2: float
    nir_w_m2: float
    fir_w_m2: float
    convective_heat_w_m2: float
    radiant_heat_w_m2: float


@dataclass(frozen=True)
class LampFixture:
    """Area-normalized lamp model with spectral and heat splits."""

    installed_power_w_m2: float
    par_fraction: float
    nir_fraction: float
    fir_fraction: float
    convective_heat_fraction: float

    @classmethod
    def hps(cls, installed_power_w_m2: float) -> LampFixture:
        return cls(installed_power_w_m2, par_fraction=0.30, nir_fraction=0.35, fir_fraction=0.15, convective_heat_fraction=0.20)

    @classmethod
    def led(cls, installed_power_w_m2: float) -> LampFixture:
        return cls(installed_power_w_m2, par_fraction=0.45, nir_fraction=0.10, fir_fraction=0.05, convective_heat_fraction=0.25)

    def __post_init__(self) -> None:
        if self.installed_power_w_m2 < 0.0:
            raise ValueError("installed_power_w_m2 must be non-negative")
        fractions = (self.par_fraction, self.nir_fraction, self.fir_fraction, self.convective_heat_fraction)
        if any(fraction < 0.0 for fraction in fractions):
            raise ValueError("lamp fractions must be non-negative")
        if sum(fractions) > 1.0 + 1.0e-12:
            raise ValueError("lamp fractions must sum to <= 1")

    def output(self, dimming: float) -> LampOutput:
        dimming = max(0.0, min(1.0, dimming))
        electric = self.installed_power_w_m2 * dimming
        par = electric * self.par_fraction
        nir = electric * self.nir_fraction
        fir = electric * self.fir_fraction
        convective = electric * self.convective_heat_fraction
        radiant = par + nir + fir
        return LampOutput(
            electric_power_w_m2=electric,
            par_w_m2=par,
            nir_w_m2=nir,
            fir_w_m2=fir,
            convective_heat_w_m2=convective,
            radiant_heat_w_m2=radiant,
        )
