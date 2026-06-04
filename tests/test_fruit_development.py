import unittest

import numpy as np

from greenflux.crop import StagedTomatoCropModel, TomatoStagedCropState
from greenflux.crop.fruit_development import (
    FruitDevelopmentParameters,
    FruitDevelopmentState,
    fruit_development_rates,
    fruit_growth_curve,
    plant_density_ramp,
    step_fruit_development,
)


class FruitDevelopmentTest(unittest.TestCase):
    def test_plant_density_ramp_matches_modelica_schedule(self):
        self.assertAlmostEqual(plant_density_ramp(0.0), 2.5)
        self.assertAlmostEqual(plant_density_ramp(2_678_400.0), 2.5)
        self.assertAlmostEqual(plant_density_ramp(2_678_400.0 + 2_678_400.0), 3.0)
        self.assertAlmostEqual(plant_density_ramp(2_678_400.0 + 5_356_800.0), 3.5)

    def test_fruit_growth_curve_is_positive_and_stage_sized(self):
        params = FruitDevelopmentParameters(n_dev=50)

        growth, relative_growth, development_rate = fruit_growth_curve(
            temperature_24h_c=20.0,
            parameters=params,
        )

        self.assertEqual(growth.shape, (50,))
        self.assertEqual(relative_growth.shape, (50,))
        self.assertGreater(development_rate, 0.0)
        self.assertGreater(float(np.max(growth)), 0.0)
        self.assertGreater(float(np.max(relative_growth)), 0.0)

    def test_stage_biomass_balance_closes(self):
        params = FruitDevelopmentParameters(n_dev=6)
        state = FruitDevelopmentState(
            fruit_count_m2=np.linspace(2.0, 7.0, params.n_dev),
            fruit_biomass_mg_m2=np.linspace(1000.0, 6000.0, params.n_dev),
            potential_stage_one_mg=200.0,
        )
        rates = fruit_development_rates(
            state,
            fruit_growth_supply_mg_m2_s=0.25,
            temperature_24h_c=20.0,
            temperature_sum_c_d=1100.0,
            plant_density_m2=3.5,
            maintenance_q10=1.0,
            fruit_maintenance_s=1.16e-7,
            parameters=params,
        )
        dt_s = 120.0

        next_state = step_fruit_development(state, rates, dt_s=dt_s)

        total_before = float(np.sum(state.fruit_biomass_mg_m2))
        total_after = float(np.sum(next_state.fruit_biomass_mg_m2))
        self.assertAlmostEqual(
            (total_after - total_before) / dt_s,
            float(np.sum(rates.stage_carbon_input_mg_m2_s))
            - rates.total_maintenance_mg_m2_s
            - rates.harvest_mg_m2_s,
        )

    def test_stage_count_balance_closes(self):
        params = FruitDevelopmentParameters(n_dev=6)
        state = FruitDevelopmentState(
            fruit_count_m2=np.linspace(2.0, 7.0, params.n_dev),
            fruit_biomass_mg_m2=np.linspace(1000.0, 6000.0, params.n_dev),
            potential_stage_one_mg=200.0,
        )
        rates = fruit_development_rates(
            state,
            fruit_growth_supply_mg_m2_s=0.25,
            temperature_24h_c=20.0,
            temperature_sum_c_d=1100.0,
            plant_density_m2=3.5,
            maintenance_q10=1.0,
            fruit_maintenance_s=1.16e-7,
            parameters=params,
        )
        dt_s = 120.0

        next_state = step_fruit_development(state, rates, dt_s=dt_s)

        total_before = float(np.sum(state.fruit_count_m2))
        total_after = float(np.sum(next_state.fruit_count_m2))
        self.assertAlmostEqual((total_after - total_before) / dt_s, rates.fruit_set_m2_s)

    def test_staged_crop_organ_and_fruit_balances_match_rates(self):
        params = FruitDevelopmentParameters(n_dev=8)
        fruit_state = FruitDevelopmentState(
            fruit_count_m2=np.linspace(5.0, 20.0, params.n_dev),
            fruit_biomass_mg_m2=np.linspace(500.0, 8000.0, params.n_dev),
            potential_stage_one_mg=500.0,
        )
        model = StagedTomatoCropModel(fruit_parameters=params)
        state = TomatoStagedCropState(
            buffer_mg_m2=12e3,
            leaf_mg_m2=80e3,
            stem_mg_m2=60e3,
            fruit=fruit_state,
            harvested_mg_m2=4e5,
            temperature_sum_c_d=1100.0,
            temperature_24h_c=20.0,
        )
        dt_s = 300.0

        next_state, rates, fruit_rates = model.step(
            state,
            dt_s=dt_s,
            par_umol_m2_s=700.0,
            co2_umol_mol=800.0,
            temperature_c=21.0,
            time_s=9_000_000.0,
        )

        self.assertAlmostEqual(
            (next_state.buffer_mg_m2 - state.buffer_mg_m2) / dt_s,
            rates.net_photosynthesis_mg_m2_s
            - rates.fruit_growth_mg_m2_s
            - rates.leaf_growth_mg_m2_s
            - rates.stem_growth_mg_m2_s
            - rates.growth_respiration_mg_m2_s,
        )
        self.assertAlmostEqual(
            (float(np.sum(next_state.fruit.fruit_biomass_mg_m2)) - float(np.sum(state.fruit.fruit_biomass_mg_m2)))
            / dt_s,
            rates.fruit_growth_mg_m2_s
            - fruit_rates.total_maintenance_mg_m2_s
            - rates.harvest_mg_m2_s,
        )
        self.assertAlmostEqual(
            (next_state.harvested_mg_m2 - state.harvested_mg_m2) / dt_s,
            rates.harvest_mg_m2_s,
        )

    def test_staged_crop_runs_non_negative_for_short_horizon(self):
        model = StagedTomatoCropModel()
        state = model.initial_state()

        for hour in range(10 * 24):
            par = 700.0 if 6 <= hour % 24 <= 18 else 0.0
            state, _rates, _fruit_rates = model.step(
                state,
                dt_s=3600.0,
                par_umol_m2_s=par,
                co2_umol_mol=800.0,
                temperature_c=21.0,
                time_s=hour * 3600.0,
            )

        self.assertGreaterEqual(state.buffer_mg_m2, 0.0)
        self.assertGreaterEqual(state.leaf_mg_m2, 0.0)
        self.assertGreaterEqual(state.stem_mg_m2, 0.0)
        self.assertTrue(np.all(state.fruit.fruit_count_m2 >= 0.0))
        self.assertTrue(np.all(state.fruit.fruit_biomass_mg_m2 >= 0.0))


if __name__ == "__main__":
    unittest.main()
