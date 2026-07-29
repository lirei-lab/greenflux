"""Reusable tomato crop model."""

from __future__ import annotations

from greenflux.constants import SECONDS_PER_DAY
from greenflux.crop._math import clamp
from greenflux.crop.fruit_development import (
    FruitDevelopmentParameters,
    FruitDevelopmentRates,
    fruit_development_rates,
    plant_density_ramp,
    step_fruit_development,
)
from greenflux.crop.parameters import TomatoCropParameters
from greenflux.crop.partitioning import (
    growth_respiration,
    harvest_rate,
    leaf_pruning_rate,
    maintenance_rates,
    organ_growth_rates,
)
from greenflux.crop.photosynthesis import canopy_net_photosynthesis
from greenflux.crop.state import TomatoCropRates, TomatoCropState, TomatoStagedCropState


class TomatoCropModel:
    """Compact tomato model inspired by ``TomatoYieldModel.mo``.

    The model keeps the original buffer/leaf/stem/fruit state structure while
    using a compact fruit pool. The package layout leaves room for a later
    ``fruit_development`` module with the full 50-stage Modelica matrix.
    """

    def __init__(self, parameters: TomatoCropParameters | None = None):
        self.parameters = parameters or TomatoCropParameters()

    def lai(self, state: TomatoCropState) -> float:
        return clamp(
            self.parameters.specific_leaf_area_m2_mg * state.leaf_mg_m2,
            0.0,
            self.parameters.lai_max,
        )

    def rates(
        self,
        state: TomatoCropState,
        *,
        par_umol_m2_s: float,
        co2_umol_mol: float,
        temperature_c: float,
        water_stress: float = 1.0,
    ) -> TomatoCropRates:
        if not 0.0 <= water_stress <= 1.0:
            raise ValueError("water_stress must be in [0, 1]")
        p = self.parameters
        net_photo = canopy_net_photosynthesis(
            lai=self.lai(state),
            buffer_mg_m2=state.buffer_mg_m2,
            par_umol_m2_s=par_umol_m2_s,
            co2_umol_mol=co2_umol_mol,
            temperature_c=temperature_c,
            parameters=p,
        ) * water_stress
        growth = organ_growth_rates(state, temperature_c=temperature_c, parameters=p)
        growth_resp = growth_respiration(growth, p)
        maintenance = maintenance_rates(state, p)
        leaf_pruning = leaf_pruning_rate(state, p)
        harvest = harvest_rate(state, p)
        respiration = growth_resp + maintenance.total_mg_m2_s
        co2_exchange = (net_photo - respiration) / 30e-3 * 44e-3

        return TomatoCropRates(
            net_photosynthesis_mg_m2_s=net_photo,
            fruit_growth_mg_m2_s=growth.fruit_mg_m2_s,
            leaf_growth_mg_m2_s=growth.leaf_mg_m2_s,
            stem_growth_mg_m2_s=growth.stem_mg_m2_s,
            growth_respiration_mg_m2_s=growth_resp,
            fruit_maintenance_mg_m2_s=maintenance.fruit_mg_m2_s,
            leaf_maintenance_mg_m2_s=maintenance.leaf_mg_m2_s,
            stem_maintenance_mg_m2_s=maintenance.stem_mg_m2_s,
            leaf_pruning_mg_m2_s=leaf_pruning,
            respiration_mg_m2_s=respiration,
            harvest_mg_m2_s=harvest,
            co2_exchange_mg_m2_s=co2_exchange,
        )

    def step(
        self,
        state: TomatoCropState,
        *,
        dt_s: float,
        par_umol_m2_s: float,
        co2_umol_mol: float,
        temperature_c: float,
        water_stress: float = 1.0,
    ) -> tuple[TomatoCropState, TomatoCropRates]:
        rates = self.rates(
            state,
            par_umol_m2_s=par_umol_m2_s,
            co2_umol_mol=co2_umol_mol,
            temperature_c=temperature_c,
            water_stress=water_stress,
        )
        buffer_next = state.buffer_mg_m2 + dt_s * (
            rates.net_photosynthesis_mg_m2_s
            - rates.fruit_growth_mg_m2_s
            - rates.leaf_growth_mg_m2_s
            - rates.stem_growth_mg_m2_s
            - rates.growth_respiration_mg_m2_s
        )
        leaf_next = state.leaf_mg_m2 + dt_s * (
            rates.leaf_growth_mg_m2_s
            - rates.leaf_maintenance_mg_m2_s
            - rates.leaf_pruning_mg_m2_s
        )
        # No hard clip at leaf_max. The clip reset the pool to the bound every step, so
        # leaf_pruning_rate never saw a positive excess and its flux integrated to exactly
        # zero -- the two cancelled and ~8.6 % of all fixed carbon vanished unrecorded.
        # The Modelica original (TomatoYieldModel.mo:347) removes excess leaf only through
        # the MC_LeafHar outflow, which is what leaf_pruning_mg_m2_s now does.
        stem_next = state.stem_mg_m2 + dt_s * (
            rates.stem_growth_mg_m2_s
            - rates.stem_maintenance_mg_m2_s
        )
        fruit_next = state.fruit_mg_m2 + dt_s * (
            rates.fruit_growth_mg_m2_s
            - rates.harvest_mg_m2_s
            - rates.fruit_maintenance_mg_m2_s
        )
        harvested_next = state.harvested_mg_m2 + dt_s * rates.harvest_mg_m2_s
        temp_sum_next = state.temperature_sum_c_d + dt_s / SECONDS_PER_DAY * max(0.0, temperature_c)
        temp_24_next = state.temperature_24h_c + dt_s / SECONDS_PER_DAY * (temperature_c - state.temperature_24h_c)

        return (
            TomatoCropState(
                buffer_mg_m2=max(0.0, buffer_next),
                leaf_mg_m2=max(0.0, leaf_next),
                stem_mg_m2=max(0.0, stem_next),
                fruit_mg_m2=max(0.0, fruit_next),
                harvested_mg_m2=max(0.0, harvested_next),
                temperature_sum_c_d=temp_sum_next,
                temperature_24h_c=temp_24_next,
            ),
            rates,
        )


class StagedTomatoCropModel:
    """Tomato crop model with a 50-stage fruit development matrix."""

    def __init__(
        self,
        parameters: TomatoCropParameters | None = None,
        fruit_parameters: FruitDevelopmentParameters | None = None,
    ):
        self.parameters = parameters or TomatoCropParameters()
        self.fruit_parameters = fruit_parameters or FruitDevelopmentParameters()

    def initial_state(self) -> TomatoStagedCropState:
        return TomatoStagedCropState.initial(n_dev=self.fruit_parameters.n_dev)

    def lai(self, state: TomatoStagedCropState) -> float:
        return clamp(
            self.parameters.specific_leaf_area_m2_mg * state.leaf_mg_m2,
            0.0,
            self.parameters.lai_max,
        )

    def rates(
        self,
        state: TomatoStagedCropState,
        *,
        par_umol_m2_s: float,
        co2_umol_mol: float,
        temperature_c: float,
        time_s: float = 0.0,
        plant_density_m2: float | None = None,
        water_stress: float = 1.0,
    ) -> tuple[TomatoCropRates, FruitDevelopmentRates]:
        if not 0.0 <= water_stress <= 1.0:
            raise ValueError("water_stress must be in [0, 1]")
        p = self.parameters
        net_photo = canopy_net_photosynthesis(
            lai=self.lai(state),
            buffer_mg_m2=state.buffer_mg_m2,
            par_umol_m2_s=par_umol_m2_s,
            co2_umol_mol=co2_umol_mol,
            temperature_c=temperature_c,
            parameters=p,
        ) * water_stress
        compact_state = TomatoCropState(
            buffer_mg_m2=state.buffer_mg_m2,
            leaf_mg_m2=state.leaf_mg_m2,
            stem_mg_m2=state.stem_mg_m2,
            fruit_mg_m2=float(state.fruit.fruit_biomass_mg_m2.sum()),
            harvested_mg_m2=state.harvested_mg_m2,
            temperature_sum_c_d=state.temperature_sum_c_d,
            temperature_24h_c=state.temperature_24h_c,
        )
        growth = organ_growth_rates(compact_state, temperature_c=temperature_c, parameters=p)
        leaf_stem_maintenance = maintenance_rates(compact_state, p)
        fruit_rates = fruit_development_rates(
            state.fruit,
            fruit_growth_supply_mg_m2_s=growth.fruit_mg_m2_s,
            temperature_24h_c=state.temperature_24h_c,
            temperature_sum_c_d=state.temperature_sum_c_d,
            plant_density_m2=plant_density_m2 if plant_density_m2 is not None else plant_density_ramp(time_s),
            maintenance_q10=2.0 ** (0.1 * (state.temperature_24h_c - 25.0)),
            fruit_maintenance_s=p.fruit_maintenance_s,
            parameters=self.fruit_parameters,
        )
        fruit_growth = float(fruit_rates.stage_carbon_input_mg_m2_s.sum())
        growth_resp = (
            p.fruit_growth_respiration * fruit_growth
            + p.leaf_growth_respiration * growth.leaf_mg_m2_s
            + p.stem_growth_respiration * growth.stem_mg_m2_s
        )
        leaf_pruning = leaf_pruning_rate(compact_state, p)
        respiration = (
            growth_resp
            + leaf_stem_maintenance.leaf_mg_m2_s
            + leaf_stem_maintenance.stem_mg_m2_s
            + fruit_rates.total_maintenance_mg_m2_s
        )
        crop_rates = TomatoCropRates(
            net_photosynthesis_mg_m2_s=net_photo,
            fruit_growth_mg_m2_s=fruit_growth,
            leaf_growth_mg_m2_s=growth.leaf_mg_m2_s,
            stem_growth_mg_m2_s=growth.stem_mg_m2_s,
            growth_respiration_mg_m2_s=growth_resp,
            fruit_maintenance_mg_m2_s=fruit_rates.total_maintenance_mg_m2_s,
            leaf_maintenance_mg_m2_s=leaf_stem_maintenance.leaf_mg_m2_s,
            stem_maintenance_mg_m2_s=leaf_stem_maintenance.stem_mg_m2_s,
            leaf_pruning_mg_m2_s=leaf_pruning,
            respiration_mg_m2_s=respiration,
            harvest_mg_m2_s=fruit_rates.harvest_mg_m2_s,
            co2_exchange_mg_m2_s=(net_photo - respiration) / 30e-3 * 44e-3,
        )
        return crop_rates, fruit_rates

    def step(
        self,
        state: TomatoStagedCropState,
        *,
        dt_s: float,
        par_umol_m2_s: float,
        co2_umol_mol: float,
        temperature_c: float,
        time_s: float = 0.0,
        plant_density_m2: float | None = None,
        water_stress: float = 1.0,
    ) -> tuple[TomatoStagedCropState, TomatoCropRates, FruitDevelopmentRates]:
        rates, fruit_rates = self.rates(
            state,
            par_umol_m2_s=par_umol_m2_s,
            co2_umol_mol=co2_umol_mol,
            temperature_c=temperature_c,
            time_s=time_s,
            plant_density_m2=plant_density_m2,
            water_stress=water_stress,
        )
        buffer_next = state.buffer_mg_m2 + dt_s * (
            rates.net_photosynthesis_mg_m2_s
            - rates.fruit_growth_mg_m2_s
            - rates.leaf_growth_mg_m2_s
            - rates.stem_growth_mg_m2_s
            - rates.growth_respiration_mg_m2_s
        )
        leaf_next = state.leaf_mg_m2 + dt_s * (
            rates.leaf_growth_mg_m2_s
            - rates.leaf_maintenance_mg_m2_s
            - rates.leaf_pruning_mg_m2_s
        )
        # No hard clip at leaf_max. The clip reset the pool to the bound every step, so
        # leaf_pruning_rate never saw a positive excess and its flux integrated to exactly
        # zero -- the two cancelled and ~8.6 % of all fixed carbon vanished unrecorded.
        # The Modelica original (TomatoYieldModel.mo:347) removes excess leaf only through
        # the MC_LeafHar outflow, which is what leaf_pruning_mg_m2_s now does.
        stem_next = state.stem_mg_m2 + dt_s * (
            rates.stem_growth_mg_m2_s
            - rates.stem_maintenance_mg_m2_s
        )
        fruit_next = step_fruit_development(state.fruit, fruit_rates, dt_s=dt_s)
        harvested_next = state.harvested_mg_m2 + dt_s * rates.harvest_mg_m2_s
        temp_sum_next = state.temperature_sum_c_d + dt_s / SECONDS_PER_DAY * max(0.0, temperature_c)
        temp_24_next = state.temperature_24h_c + dt_s / SECONDS_PER_DAY * (temperature_c - state.temperature_24h_c)

        return (
            TomatoStagedCropState(
                buffer_mg_m2=max(0.0, buffer_next),
                leaf_mg_m2=max(0.0, leaf_next),
                stem_mg_m2=max(0.0, stem_next),
                fruit=fruit_next,
                harvested_mg_m2=max(0.0, harvested_next),
                temperature_sum_c_d=temp_sum_next,
                temperature_24h_c=temp_24_next,
            ),
            rates,
            fruit_rates,
        )
