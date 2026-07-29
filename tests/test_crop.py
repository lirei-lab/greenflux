import unittest

from greenflux.crop import TomatoCropModel, TomatoCropState
from greenflux.crop.parameters import TomatoCropParameters
from greenflux.crop.partitioning import leaf_pruning_rate


class TomatoCropTest(unittest.TestCase):
    def test_no_light_produces_no_net_photosynthesis(self):
        model = TomatoCropModel()
        state = TomatoCropState()

        rates = model.rates(state, par_umol_m2_s=0.0, co2_umol_mol=600.0, temperature_c=20.0)

        self.assertAlmostEqual(rates.net_photosynthesis_mg_m2_s, 0.0)

    def test_crop_state_stays_non_negative_and_lai_bounded(self):
        model = TomatoCropModel()
        state = TomatoCropState(buffer_mg_m2=5e3)

        for _ in range(48):
            state, _rates = model.step(
                state,
                dt_s=3600.0,
                par_umol_m2_s=800.0,
                co2_umol_mol=900.0,
                temperature_c=21.0,
            )

        self.assertGreaterEqual(state.buffer_mg_m2, 0.0)
        self.assertGreaterEqual(state.leaf_mg_m2, 0.0)
        self.assertLessEqual(model.lai(state), model.parameters.lai_max)

    def test_harvest_accumulates_when_fruit_pool_exists(self):
        model = TomatoCropModel()
        state = TomatoCropState(buffer_mg_m2=10e3, fruit_mg_m2=1e5)

        next_state, rates = model.step(
            state,
            dt_s=3600.0,
            par_umol_m2_s=500.0,
            co2_umol_mol=800.0,
            temperature_c=20.0,
        )

        self.assertGreater(rates.harvest_mg_m2_s, 0.0)
        self.assertGreater(next_state.harvested_mg_m2, state.harvested_mg_m2)

    def test_organ_and_total_biomass_balances_match_rates(self):
        model = TomatoCropModel()
        state = TomatoCropState(
            buffer_mg_m2=12e3,
            leaf_mg_m2=80e3,
            stem_mg_m2=60e3,
            fruit_mg_m2=150e3,
            harvested_mg_m2=4e5,
            temperature_sum_c_d=1100.0,
            temperature_24h_c=20.0,
        )
        dt_s = 300.0

        next_state, rates = model.step(
            state,
            dt_s=dt_s,
            par_umol_m2_s=700.0,
            co2_umol_mol=800.0,
            temperature_c=21.0,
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
            (next_state.leaf_mg_m2 - state.leaf_mg_m2) / dt_s,
            rates.leaf_growth_mg_m2_s
            - rates.leaf_maintenance_mg_m2_s
            - rates.leaf_pruning_mg_m2_s,
        )
        self.assertAlmostEqual(
            (next_state.stem_mg_m2 - state.stem_mg_m2) / dt_s,
            rates.stem_growth_mg_m2_s - rates.stem_maintenance_mg_m2_s,
        )
        self.assertAlmostEqual(
            (next_state.fruit_mg_m2 - state.fruit_mg_m2) / dt_s,
            rates.fruit_growth_mg_m2_s
            - rates.harvest_mg_m2_s
            - rates.fruit_maintenance_mg_m2_s,
        )
        self.assertAlmostEqual(
            (next_state.harvested_mg_m2 - state.harvested_mg_m2) / dt_s,
            rates.harvest_mg_m2_s,
        )

        total_before = (
            state.buffer_mg_m2
            + state.leaf_mg_m2
            + state.stem_mg_m2
            + state.fruit_mg_m2
            + state.harvested_mg_m2
        )
        total_after = (
            next_state.buffer_mg_m2
            + next_state.leaf_mg_m2
            + next_state.stem_mg_m2
            + next_state.fruit_mg_m2
            + next_state.harvested_mg_m2
        )
        self.assertAlmostEqual(
            (total_after - total_before) / dt_s,
            rates.net_photosynthesis_mg_m2_s
            - rates.respiration_mg_m2_s
            - rates.leaf_pruning_mg_m2_s,
        )

    def test_photosynthesis_increases_with_light_and_co2(self):
        model = TomatoCropModel()
        state = TomatoCropState(buffer_mg_m2=10e3, leaf_mg_m2=75e3)

        dark = model.rates(state, par_umol_m2_s=0.0, co2_umol_mol=700.0, temperature_c=21.0)
        medium_light = model.rates(state, par_umol_m2_s=350.0, co2_umol_mol=700.0, temperature_c=21.0)
        high_light = model.rates(state, par_umol_m2_s=900.0, co2_umol_mol=700.0, temperature_c=21.0)
        low_co2 = model.rates(state, par_umol_m2_s=700.0, co2_umol_mol=400.0, temperature_c=21.0)
        high_co2 = model.rates(state, par_umol_m2_s=700.0, co2_umol_mol=1000.0, temperature_c=21.0)

        self.assertEqual(dark.net_photosynthesis_mg_m2_s, 0.0)
        self.assertGreater(medium_light.net_photosynthesis_mg_m2_s, dark.net_photosynthesis_mg_m2_s)
        self.assertGreater(high_light.net_photosynthesis_mg_m2_s, medium_light.net_photosynthesis_mg_m2_s)
        self.assertGreater(high_co2.net_photosynthesis_mg_m2_s, low_co2.net_photosynthesis_mg_m2_s)

    def test_photosynthesis_multiplier_scales_source_strength(self):
        base = TomatoCropModel(TomatoCropParameters(photosynthesis_multiplier=1.0))
        reduced = TomatoCropModel(TomatoCropParameters(photosynthesis_multiplier=0.5))
        state = TomatoCropState(buffer_mg_m2=10e3, leaf_mg_m2=75e3)

        base_rates = base.rates(state, par_umol_m2_s=700.0, co2_umol_mol=800.0, temperature_c=21.0)
        reduced_rates = reduced.rates(state, par_umol_m2_s=700.0, co2_umol_mol=800.0, temperature_c=21.0)

        self.assertAlmostEqual(reduced_rates.net_photosynthesis_mg_m2_s, 0.5 * base_rates.net_photosynthesis_mg_m2_s)

    def test_water_stress_scales_crop_carbon_assimilation(self):
        model = TomatoCropModel()
        state = TomatoCropState(buffer_mg_m2=10e3, leaf_mg_m2=75e3)

        unstressed = model.rates(
            state,
            par_umol_m2_s=700.0,
            co2_umol_mol=800.0,
            temperature_c=21.0,
            water_stress=1.0,
        )
        stressed = model.rates(
            state,
            par_umol_m2_s=700.0,
            co2_umol_mol=800.0,
            temperature_c=21.0,
            water_stress=0.35,
        )

        self.assertAlmostEqual(stressed.net_photosynthesis_mg_m2_s, 0.35 * unstressed.net_photosynthesis_mg_m2_s)
        with self.assertRaises(ValueError):
            model.rates(
                state,
                par_umol_m2_s=700.0,
                co2_umol_mol=800.0,
                temperature_c=21.0,
                water_stress=-0.1,
            )

    def test_fruit_growth_has_temperature_window_and_buffer_gate(self):
        model = TomatoCropModel()
        active_state = TomatoCropState(
            buffer_mg_m2=12e3,
            leaf_mg_m2=80e3,
            temperature_sum_c_d=1100.0,
            temperature_24h_c=20.0,
        )
        low_buffer_state = TomatoCropState(
            buffer_mg_m2=0.0,
            leaf_mg_m2=80e3,
            temperature_sum_c_d=1100.0,
            temperature_24h_c=20.0,
        )

        cool = model.rates(active_state, par_umol_m2_s=700.0, co2_umol_mol=800.0, temperature_c=5.0)
        optimum = model.rates(active_state, par_umol_m2_s=700.0, co2_umol_mol=800.0, temperature_c=21.0)
        hot = model.rates(active_state, par_umol_m2_s=700.0, co2_umol_mol=800.0, temperature_c=40.0)
        low_buffer = model.rates(low_buffer_state, par_umol_m2_s=700.0, co2_umol_mol=800.0, temperature_c=21.0)

        self.assertGreater(optimum.fruit_growth_mg_m2_s, cool.fruit_growth_mg_m2_s)
        self.assertGreater(optimum.fruit_growth_mg_m2_s, hot.fruit_growth_mg_m2_s)
        self.assertGreater(optimum.leaf_growth_mg_m2_s, low_buffer.leaf_growth_mg_m2_s)

    def test_full_buffer_inhibits_new_photosynthate(self):
        model = TomatoCropModel()
        base = TomatoCropState(buffer_mg_m2=5e3, leaf_mg_m2=75e3)
        full = TomatoCropState(buffer_mg_m2=80e3, leaf_mg_m2=75e3)

        base_rates = model.rates(base, par_umol_m2_s=700.0, co2_umol_mol=800.0, temperature_c=21.0)
        full_rates = model.rates(full, par_umol_m2_s=700.0, co2_umol_mol=800.0, temperature_c=21.0)

        self.assertGreater(base_rates.net_photosynthesis_mg_m2_s, full_rates.net_photosynthesis_mg_m2_s)

    def test_leaf_pruning_reduces_biomass_above_lai_limit_without_overshoot(self):
        model = TomatoCropModel()
        leaf_max = model.parameters.lai_max / model.parameters.specific_leaf_area_m2_mg
        state = TomatoCropState(buffer_mg_m2=12e3, leaf_mg_m2=leaf_max + 10e3)

        next_state, rates = model.step(
            state,
            dt_s=3600.0,
            par_umol_m2_s=500.0,
            co2_umol_mol=800.0,
            temperature_c=21.0,
        )

        self.assertGreater(rates.leaf_pruning_mg_m2_s, 0.0)
        self.assertLess(next_state.leaf_mg_m2, state.leaf_mg_m2)
        self.assertGreater(next_state.leaf_mg_m2, 0.0)
        self.assertLessEqual(model.lai(next_state), model.parameters.lai_max)

    def test_modelica_leaf_pruning_mode_allows_negative_pruning_below_limit(self):
        physical = TomatoCropParameters(lai_max=3.5)
        modelica = TomatoCropParameters(lai_max=3.5, modelica_leaf_pruning=True)
        leaf_max = physical.lai_max / physical.specific_leaf_area_m2_mg
        state = TomatoCropState(leaf_mg_m2=0.5 * leaf_max)

        self.assertEqual(leaf_pruning_rate(state, physical), 0.0)
        self.assertLess(leaf_pruning_rate(state, modelica), 0.0)


if __name__ == "__main__":
    unittest.main()


class CarbonConservationTest(unittest.TestCase):
    """Every mg of carbon fixed must end in a pool or leave through a recorded flux.

    A hard clip at ``leaf_max`` used to reset the leaf pool to the bound on every step. That
    made ``leaf_pruning_rate`` dead code -- it never saw a positive excess, so its flux
    integrated to exactly zero -- and the two together deleted ~8.6 % of all fixed carbon
    with no ``*_clipping_*`` diagnostic. The Modelica original removes excess leaf only
    through the MC_LeafHar outflow.
    """

    def test_a_long_run_conserves_carbon_to_machine_precision(self):
        import math

        from greenflux.crop.model import StagedTomatoCropModel

        model = StagedTomatoCropModel()
        state = model.initial_state()
        dt_s = 900.0

        def pools(s):
            return (
                s.buffer_mg_m2
                + s.leaf_mg_m2
                + s.stem_mg_m2
                + sum(s.fruit.fruit_biomass_mg_m2)
                + s.harvested_mg_m2
            )

        start = pools(state)
        fixed = pruned = 0.0
        for index in range(int(120 * 86400 / dt_s)):
            hour = (index * dt_s / 3600.0) % 24.0
            par = max(0.0, 400.0 * math.sin(math.pi * (hour - 6.0) / 12.0))
            state, rates, _ = model.step(
                state,
                dt_s=dt_s,
                par_umol_m2_s=par,
                co2_umol_mol=600.0,
                temperature_c=21.0 + 2.0 * math.sin(math.pi * (hour - 6.0) / 12.0),
            )
            fixed += dt_s * (
                rates.net_photosynthesis_mg_m2_s
                - rates.growth_respiration_mg_m2_s
                - rates.fruit_maintenance_mg_m2_s
                - rates.leaf_maintenance_mg_m2_s
                - rates.stem_maintenance_mg_m2_s
            )
            pruned += dt_s * rates.leaf_pruning_mg_m2_s

        residual = (pools(state) - start) - (fixed - pruned)

        self.assertLess(abs(residual), 1e-6 * abs(fixed))
        # and the bound is still honoured, by an outflow rather than by deletion
        self.assertGreater(pruned, 0.0)
        self.assertLess(state.leaf_mg_m2 * model.parameters.specific_leaf_area_m2_mg, 2.8)
