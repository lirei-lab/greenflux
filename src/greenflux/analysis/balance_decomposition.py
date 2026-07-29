"""Per-term decomposition of greenhouse-unit heat, vapour and CO2 balances.

Residual attribution (:mod:`greenflux.analysis.residual_attribution`) reports the
equivalent *hidden* correction needed to close one measured step. This module is
the complementary view: it makes the *modelled* flux terms behind a
:class:`~greenflux.systems.greenhouse_unit.GreenhouseUnit` step explicit and
comparable in consistent units, so a level bias in temperature, vapour pressure
or CO2 can be traced to the dominant modelled term and weighed against that
inferred hidden correction.

Sign convention: every term is expressed as its signed contribution to the net
balance, so the terms in each balance sum to ``net_*`` and ``net_*`` reproduces
the same state derivative the greenhouse unit uses to advance the step.
"""

from __future__ import annotations

from dataclasses import dataclass

from greenflux.components.air import GreenhouseAirParameters
from greenflux.systems.greenhouse_unit import GreenhouseUnitFluxes, GreenhouseUnitParameters


def _ranked(terms: dict[str, float]) -> list[tuple[str, float]]:
    return sorted(terms.items(), key=lambda item: abs(item[1]), reverse=True)


@dataclass(frozen=True)
class GreenhouseUnitBalanceDecomposition:
    """Signed modelled flux terms behind one greenhouse-unit step.

    ``heat_terms_w_m2`` sum to ``net_heat_w_m2`` (W/m2 floor), ``vapour_terms``
    to ``net_vapour_kg_m2_s`` and ``co2_terms`` to ``net_co2_mg_m2_s``. The
    derived ``*_s`` rates use the same capacities as the greenhouse unit.

    ``candidate_heat_terms_w_m2`` holds canopy-coupling fluxes the model computes
    but does *not* currently route into the air sensible balance (transpiration
    latent cooling and canopy-absorbed radiation). They are reported, not summed
    into ``net_heat_w_m2``, so they can be compared against an inferred hidden
    heat correction without breaking the model-closure guarantee.
    """

    heat_terms_w_m2: dict[str, float]
    vapour_terms_kg_m2_s: dict[str, float]
    co2_terms_mg_m2_s: dict[str, float]
    net_heat_w_m2: float
    net_vapour_kg_m2_s: float
    net_co2_mg_m2_s: float
    air_temperature_k_s: float
    vapour_pressure_pa_s: float
    co2_mg_m3_s: float
    candidate_heat_terms_w_m2: dict[str, float]

    def ranked_heat_terms(self) -> list[tuple[str, float]]:
        return _ranked(self.heat_terms_w_m2)

    def ranked_vapour_terms(self) -> list[tuple[str, float]]:
        return _ranked(self.vapour_terms_kg_m2_s)

    def ranked_co2_terms(self) -> list[tuple[str, float]]:
        return _ranked(self.co2_terms_mg_m2_s)

    def as_dict(self) -> dict[str, object]:
        return {
            "heat_terms_w_m2": dict(self.heat_terms_w_m2),
            "vapour_terms_kg_m2_s": dict(self.vapour_terms_kg_m2_s),
            "co2_terms_mg_m2_s": dict(self.co2_terms_mg_m2_s),
            "net_heat_w_m2": self.net_heat_w_m2,
            "net_vapour_kg_m2_s": self.net_vapour_kg_m2_s,
            "net_co2_mg_m2_s": self.net_co2_mg_m2_s,
            "air_temperature_k_s": self.air_temperature_k_s,
            "vapour_pressure_pa_s": self.vapour_pressure_pa_s,
            "co2_mg_m3_s": self.co2_mg_m3_s,
            "candidate_heat_terms_w_m2": dict(self.candidate_heat_terms_w_m2),
        }


def decompose_greenhouse_unit_balance(
    fluxes: GreenhouseUnitFluxes,
    parameters: GreenhouseUnitParameters,
) -> GreenhouseUnitBalanceDecomposition:
    """Split one step's fluxes into signed per-term balance contributions.

    The split mirrors the sensible-heat, vapour and CO2 balances assembled in
    :meth:`greenflux.systems.greenhouse_unit.GreenhouseUnit.step`, so summing the
    returned terms reproduces the state derivatives used to advance the step.
    """

    air = GreenhouseAirParameters(
        floor_area_m2=parameters.floor_area_m2,
        height_m=parameters.height_m,
    )
    air_capacity_w_m2_per_k_s = air.heat_capacity_j_k / parameters.floor_area_m2

    heat_terms_w_m2 = {
        "solar_air": fluxes.solar_air_w_m2,
        "heating": fluxes.heating_w_m2,
        "lighting_heat": fluxes.lighting_heat_w_m2,
        "dehumidifier_sensible": fluxes.dehumidifier_sensible_heat_w_m2,
        "fogging_evaporative_cooling": fluxes.fogging_latent_power_w_m2,
        "envelope_loss": -fluxes.envelope_loss_w_m2,
        "ventilation": -fluxes.ventilation_heat_w_m2,
        # Both are routed into the air tendency by greenhouse_unit.step; omitting them left
        # this decomposition open by the size of the canopy and floor coupling, which on the
        # LED project inverted the sign of the reported temperature tendency.
        "canopy_air": fluxes.canopy_air_heat_w_m2,
        "thermal_mass_air": fluxes.thermal_mass_air_heat_w_m2,
    }
    net_heat_w_m2 = sum(heat_terms_w_m2.values())

    ventilation_vapour_kg_m2_s = fluxes.vapour_ventilation_kg_s / parameters.floor_area_m2
    vapour_terms_kg_m2_s = {
        "vapour_source": fluxes.vapour_source_kg_m2_s,
        "fogging": fluxes.fogging_vapour_added_kg_m2_s,
        "transpiration": fluxes.crop_transpiration_kg_m2_s,
        "input_sink": -fluxes.vapour_sink_kg_m2_s,
        "dehumidifier": -fluxes.dehumidifier_vapour_removed_kg_m2_s,
        "cover_condensation": -fluxes.cover_condensation_kg_m2_s,
        "screen_condensation": -fluxes.screen_condensation_kg_m2_s,
        "floor_condensation": -fluxes.floor_condensation_kg_m2_s,
        "ventilation": -ventilation_vapour_kg_m2_s,
        "moisture_buffer": fluxes.moisture_buffer_air_flux_kg_m2_s,
    }
    net_vapour_kg_m2_s = sum(vapour_terms_kg_m2_s.values())

    co2_terms_mg_m2_s = {
        "injection": fluxes.co2_injection_mg_m2_s,
        "ventilation": -fluxes.co2_ventilation_mg_m2_s,
        "crop_exchange": -fluxes.crop_co2_exchange_mg_m2_s,
    }
    net_co2_mg_m2_s = sum(co2_terms_mg_m2_s.values())

    # Canopy-coupling fluxes the model computes but does not route into the air
    # sensible balance: transpiration latent cooling (sign as air contribution)
    # and canopy-absorbed radiation. Their sum is the net canopy effect that a
    # lumped canopy-at-air-temperature balance would add to the air.
    candidate_heat_terms_w_m2 = {
        "transpiration_latent": -fluxes.crop_transpiration_w_m2,
        "solar_canopy": fluxes.solar_canopy_w_m2,
    }

    return GreenhouseUnitBalanceDecomposition(
        heat_terms_w_m2=heat_terms_w_m2,
        vapour_terms_kg_m2_s=vapour_terms_kg_m2_s,
        co2_terms_mg_m2_s=co2_terms_mg_m2_s,
        net_heat_w_m2=net_heat_w_m2,
        net_vapour_kg_m2_s=net_vapour_kg_m2_s,
        net_co2_mg_m2_s=net_co2_mg_m2_s,
        air_temperature_k_s=net_heat_w_m2 / air_capacity_w_m2_per_k_s,
        vapour_pressure_pa_s=net_vapour_kg_m2_s * parameters.vapour_capacity_pa_s_kg,
        co2_mg_m3_s=net_co2_mg_m2_s / parameters.co2_capacity_m,
        candidate_heat_terms_w_m2=candidate_heat_terms_w_m2,
    )


@dataclass(frozen=True)
class AggregatedBalanceDecomposition:
    """Window-averaged balance terms, ranked by mean magnitude."""

    sample_count: int
    mean_heat_terms_w_m2: dict[str, float]
    mean_vapour_terms_kg_m2_s: dict[str, float]
    mean_co2_terms_mg_m2_s: dict[str, float]
    mean_net_heat_w_m2: float
    mean_net_vapour_kg_m2_s: float
    mean_net_co2_mg_m2_s: float
    mean_candidate_heat_terms_w_m2: dict[str, float]

    def ranked_heat_terms(self) -> list[tuple[str, float]]:
        return _ranked(self.mean_heat_terms_w_m2)

    def ranked_vapour_terms(self) -> list[tuple[str, float]]:
        return _ranked(self.mean_vapour_terms_kg_m2_s)

    def ranked_co2_terms(self) -> list[tuple[str, float]]:
        return _ranked(self.mean_co2_terms_mg_m2_s)

    def dominant_heat_term(self) -> tuple[str, float]:
        return self.ranked_heat_terms()[0]

    def as_dict(self) -> dict[str, object]:
        return {
            "sample_count": self.sample_count,
            "mean_heat_terms_w_m2": dict(self.mean_heat_terms_w_m2),
            "mean_vapour_terms_kg_m2_s": dict(self.mean_vapour_terms_kg_m2_s),
            "mean_co2_terms_mg_m2_s": dict(self.mean_co2_terms_mg_m2_s),
            "mean_net_heat_w_m2": self.mean_net_heat_w_m2,
            "mean_net_vapour_kg_m2_s": self.mean_net_vapour_kg_m2_s,
            "mean_net_co2_mg_m2_s": self.mean_net_co2_mg_m2_s,
            "mean_candidate_heat_terms_w_m2": dict(self.mean_candidate_heat_terms_w_m2),
        }


def _mean_terms(rows: list[dict[str, float]]) -> dict[str, float]:
    if not rows:
        return {}
    count = len(rows)
    keys = rows[0].keys()
    return {key: sum(row[key] for row in rows) / count for key in keys}


def aggregate_balance_decompositions(
    decompositions: list[GreenhouseUnitBalanceDecomposition],
) -> AggregatedBalanceDecomposition:
    """Average per-term contributions across a window of step decompositions."""

    if not decompositions:
        raise ValueError("decompositions must contain at least one entry")
    count = len(decompositions)
    return AggregatedBalanceDecomposition(
        sample_count=count,
        mean_heat_terms_w_m2=_mean_terms([item.heat_terms_w_m2 for item in decompositions]),
        mean_vapour_terms_kg_m2_s=_mean_terms([item.vapour_terms_kg_m2_s for item in decompositions]),
        mean_co2_terms_mg_m2_s=_mean_terms([item.co2_terms_mg_m2_s for item in decompositions]),
        mean_net_heat_w_m2=sum(item.net_heat_w_m2 for item in decompositions) / count,
        mean_net_vapour_kg_m2_s=sum(item.net_vapour_kg_m2_s for item in decompositions) / count,
        mean_net_co2_mg_m2_s=sum(item.net_co2_mg_m2_s for item in decompositions) / count,
        mean_candidate_heat_terms_w_m2=_mean_terms([item.candidate_heat_terms_w_m2 for item in decompositions]),
    )


__all__ = [
    "AggregatedBalanceDecomposition",
    "GreenhouseUnitBalanceDecomposition",
    "aggregate_balance_decompositions",
    "decompose_greenhouse_unit_balance",
]
