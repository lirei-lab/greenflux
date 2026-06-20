import unittest
from dataclasses import replace

import numpy as np

from greenflux.constants import kelvin_to_celsius
from greenflux.crop import StagedTomatoCropModel
from greenflux.equations.psychrometrics import saturated_vapour_pressure, saturation_relaxation_flux
from greenflux.equipment import RoofVent
from greenflux.simulators import ScipyIVPOptions, simulate_fixed_step
from greenflux.systems import (
    GREENHOUSE_UNIT_CLIMATE_STATE_NAMES,
    GreenhouseUnit,
    GreenhouseUnitInputs,
    GreenhouseUnitParameters,
    GreenhouseUnitState,
    greenhouse_unit_climate_derivatives,
    greenhouse_unit_state_derivatives,
    greenhouse_unit_state_names,
    pack_greenhouse_unit_climate_state,
    pack_greenhouse_unit_state,
    simulate_greenhouse_unit_climate_ivp,
    simulate_greenhouse_unit_ivp,
    unpack_greenhouse_unit_climate_state,
    unpack_greenhouse_unit_state,
)
from greenflux.systems.greenhouse_unit_ode import _climate_clip_event_counts


class GreenhouseUnitODETest(unittest.TestCase):
    def cropless_state(self):
        crop = StagedTomatoCropModel().initial_state()
        return GreenhouseUnitState(
            air_temperature_k=293.15,
            vapour_pressure_pa=1800.0,
            co2_mg_m3=1000.0,
            local_co2_mg_m3=1000.0,
            crop=replace(crop, leaf_mg_m2=0.0, stem_mg_m2=0.0),
        )

    def isolated_unit(self):
        return GreenhouseUnit(
            GreenhouseUnitParameters(
                floor_area_m2=100.0,
                height_m=4.0,
                roof_vent=RoofVent(roof_to_floor_area_ratio=0.0, leakage_coefficient=0.0),
            )
        )

    def test_climate_vector_pack_unpack_preserves_crop_template(self):
        unit = self.isolated_unit()
        state = self.cropless_state()
        inputs = GreenhouseUnitInputs(
            outside_temperature_k=293.15,
            outside_relative_humidity_percent=70.0,
        )

        vector = pack_greenhouse_unit_climate_state(unit, state, inputs)
        unpacked = unpack_greenhouse_unit_climate_state(vector, template_state=state)

        self.assertEqual(len(vector), len(GREENHOUSE_UNIT_CLIMATE_STATE_NAMES))
        self.assertEqual(unpacked.crop, state.crop)
        self.assertEqual(unpacked.air_temperature_k, state.air_temperature_k)
        self.assertEqual(unpacked.local_co2_mg_m3, state.co2_mg_m3)

    def test_full_state_vector_pack_unpack_preserves_crop_arrays(self):
        unit = self.isolated_unit()
        state = self.cropless_state()
        inputs = GreenhouseUnitInputs(
            outside_temperature_k=293.15,
            outside_relative_humidity_percent=70.0,
        )

        names = greenhouse_unit_state_names(unit)
        vector = pack_greenhouse_unit_state(unit, state, inputs)
        unpacked = unpack_greenhouse_unit_state(unit, vector, template_state=state)

        self.assertEqual(len(vector), len(names))
        self.assertIn("crop_fruit_count_m2_00", names)
        self.assertIn("crop_fruit_biomass_mg_m2_49", names)
        self.assertEqual(
            unpacked.crop.fruit.fruit_count_m2.shape,
            state.crop.fruit.fruit_count_m2.shape,
        )
        self.assertEqual(
            unpacked.crop.fruit.fruit_biomass_mg_m2.shape,
            state.crop.fruit.fruit_biomass_mg_m2.shape,
        )

    def test_climate_derivatives_match_fixed_step_tendencies_without_dynamic_surfaces(self):
        unit = self.isolated_unit()
        state = self.cropless_state()
        inputs = GreenhouseUnitInputs(
            outside_temperature_k=293.15,
            outside_relative_humidity_percent=70.0,
            heating_power_w_m2=40.0,
            co2_injection_mg_m2_s=2.0,
            vapour_source_kg_m2_s=1.0e-6,
        )

        step = unit.step(state, inputs, dt_s=60.0)
        derivatives = greenhouse_unit_climate_derivatives(unit, state, inputs)

        self.assertAlmostEqual(derivatives.air_temperature_k_s, step.fluxes.air_temperature_tendency_k_s)
        self.assertAlmostEqual(derivatives.vapour_pressure_pa_s, step.fluxes.vapour_pressure_tendency_pa_s)
        self.assertAlmostEqual(derivatives.co2_mg_m3_s, step.fluxes.co2_tendency_mg_m3_s)

    def test_full_state_derivatives_match_short_fixed_step_increment(self):
        # Enable both nine-state nodes, with node states differing from air, so the
        # thermal-mass and moisture-buffer states are genuinely integrated and the
        # finite-difference parity covers all nine climate states (not inert
        # placeholders). Explicit Euler's (next - cur)/dt is exactly the tendency
        # and both paths share linear_exchange, so every index must match.
        unit = GreenhouseUnit(
            replace(
                self.isolated_unit().parameters,
                thermal_mass_node_enabled=True,
                moisture_buffer_node_enabled=True,
            )
        )
        state = replace(
            self.cropless_state(),
            thermal_mass_temperature_k=300.0,
            moisture_buffer_vapour_pressure_pa=2000.0,
        )
        inputs = GreenhouseUnitInputs(
            outside_temperature_k=293.15,
            outside_relative_humidity_percent=70.0,
            global_radiation_w_m2=200.0,
            co2_injection_mg_m2_s=2.0,
        )
        dt_s = 1.0

        step = unit.step(state, inputs, dt_s=dt_s)
        derivatives = greenhouse_unit_state_derivatives(unit, state, inputs)
        vector_before = pack_greenhouse_unit_state(unit, state, inputs)
        vector_after = pack_greenhouse_unit_state(unit, step.state, inputs)
        finite_difference = tuple(
            (after - before) / dt_s
            for before, after in zip(vector_before, vector_after, strict=True)
        )

        for index, value in enumerate(derivatives.values):
            self.assertAlmostEqual(value, finite_difference[index], delta=1.0e-9)

    def test_adaptive_climate_ivp_tracks_fixed_step_for_smooth_window(self):
        unit = self.isolated_unit()
        initial = self.cropless_state()

        def schedule(_time_s, _state):
            return GreenhouseUnitInputs(
                outside_temperature_k=293.15,
                outside_relative_humidity_percent=70.0,
                heating_power_w_m2=20.0,
            )

        adaptive = simulate_greenhouse_unit_climate_ivp(
            unit,
            initial_state=initial,
            input_schedule=schedule,
            start_s=0.0,
            stop_s=600.0,
            t_eval_s=(0.0, 300.0, 600.0),
            options=ScipyIVPOptions(method="RK45", relative_tolerance=1e-8, absolute_tolerance=1e-10),
        )
        fixed = simulate_fixed_step(
            unit,
            initial_state=initial,
            input_schedule=schedule,
            start_s=0.0,
            stop_s=600.0,
            dt_s=1.0,
        )

        self.assertTrue(adaptive.ivp_result.success, adaptive.ivp_result.message)
        self.assertEqual(adaptive.time_s, (0.0, 300.0, 600.0))
        self.assertAlmostEqual(
            adaptive.final_state.air_temperature_k,
            fixed.final_state.air_temperature_k,
            delta=1.0e-3,
        )
        self.assertAlmostEqual(
            adaptive.final_state.vapour_pressure_pa,
            fixed.final_state.vapour_pressure_pa,
            places=6,
        )
        self.assertAlmostEqual(adaptive.final_state.co2_mg_m3, fixed.final_state.co2_mg_m3, places=6)

    def test_adaptive_full_state_ivp_tracks_fixed_step_for_smooth_window(self):
        unit = self.isolated_unit()
        initial = self.cropless_state()

        def schedule(_time_s, _state):
            return GreenhouseUnitInputs(
                outside_temperature_k=293.15,
                outside_relative_humidity_percent=70.0,
                global_radiation_w_m2=200.0,
                co2_injection_mg_m2_s=1.0,
            )

        adaptive = simulate_greenhouse_unit_ivp(
            unit,
            initial_state=initial,
            input_schedule=schedule,
            start_s=0.0,
            stop_s=300.0,
            t_eval_s=(0.0, 150.0, 300.0),
            options=ScipyIVPOptions(method="RK45", relative_tolerance=1e-8, absolute_tolerance=1e-10),
        )
        fixed = simulate_fixed_step(
            unit,
            initial_state=initial,
            input_schedule=schedule,
            start_s=0.0,
            stop_s=300.0,
            dt_s=1.0,
        )

        self.assertTrue(adaptive.ivp_result.success, adaptive.ivp_result.message)
        self.assertEqual(adaptive.time_s, (0.0, 150.0, 300.0))
        self.assertAlmostEqual(
            adaptive.final_state.air_temperature_k,
            fixed.final_state.air_temperature_k,
            delta=1.0e-3,
        )
        self.assertAlmostEqual(
            adaptive.final_state.crop.buffer_mg_m2,
            fixed.final_state.crop.buffer_mg_m2,
            delta=1.0,
        )
        self.assertAlmostEqual(
            adaptive.final_state.crop.harvested_mg_m2,
            fixed.final_state.crop.harvested_mg_m2,
            delta=1.0,
        )


class GreenhouseUnitODENodeGuardTest(unittest.TestCase):
    def isolated_unit(self):
        return GreenhouseUnit(
            GreenhouseUnitParameters(
                floor_area_m2=100.0,
                height_m=4.0,
                roof_vent=RoofVent(roof_to_floor_area_ratio=0.0, leakage_coefficient=0.0),
            )
        )

    def cropless_state(self):
        crop = StagedTomatoCropModel().initial_state()
        return GreenhouseUnitState(
            air_temperature_k=293.15,
            vapour_pressure_pa=1800.0,
            co2_mg_m3=1000.0,
            local_co2_mg_m3=1000.0,
            crop=replace(crop, leaf_mg_m2=0.0, stem_mg_m2=0.0),
        )

    def _schedule(self, _time_s, _state):
        return GreenhouseUnitInputs(
            outside_temperature_k=293.15,
            outside_relative_humidity_percent=70.0,
        )

    def _unit_with_node(self, **flag):
        base = self.isolated_unit()
        return GreenhouseUnit(replace(base.parameters, **flag))

    def test_default_flags_run_proceeds(self):
        # The Phase-1 guard is gone: a default-flags IVP run simply proceeds.
        unit = self.isolated_unit()
        self.assertFalse(unit.parameters.thermal_mass_node_enabled)
        self.assertFalse(unit.parameters.moisture_buffer_node_enabled)
        result = simulate_greenhouse_unit_ivp(
            unit,
            initial_state=self.cropless_state(),
            input_schedule=self._schedule,
            start_s=0.0,
            stop_s=60.0,
            t_eval_s=(0.0, 60.0),
        )
        self.assertTrue(result.ivp_result.success, result.ivp_result.message)

    def test_climate_state_names_has_nine_entries(self):
        # SC-1 / DERIV-04: the climate vector is nine entries in the documented order.
        self.assertEqual(len(GREENHOUSE_UNIT_CLIMATE_STATE_NAMES), 9)
        self.assertEqual(GREENHOUSE_UNIT_CLIMATE_STATE_NAMES[7], "thermal_mass_temperature_k")
        self.assertEqual(GREENHOUSE_UNIT_CLIMATE_STATE_NAMES[8], "moisture_buffer_vapour_pressure_pa")

    def test_climate_pack_unpack_round_trips_node_states(self):
        # SC-1: explicit node-state values round-trip; None values seed from air.
        unit = self.isolated_unit()
        inputs = self._schedule(0.0, None)
        state = replace(
            self.cropless_state(),
            thermal_mass_temperature_k=305.0,
            moisture_buffer_vapour_pressure_pa=2100.0,
        )
        vector = pack_greenhouse_unit_climate_state(unit, state, inputs)
        self.assertEqual(len(vector), 9)
        unpacked = unpack_greenhouse_unit_climate_state(vector, template_state=state)
        self.assertAlmostEqual(unpacked.thermal_mass_temperature_k, 305.0)
        self.assertAlmostEqual(unpacked.moisture_buffer_vapour_pressure_pa, 2100.0)
        # When the node fields are None, pack seeds index 7 from air T, index 8 from air vp.
        bare = self.cropless_state()
        seeded = pack_greenhouse_unit_climate_state(unit, bare, inputs)
        self.assertAlmostEqual(seeded[7], bare.air_temperature_k)
        self.assertAlmostEqual(seeded[8], bare.vapour_pressure_pa)

    def test_thermal_mass_node_contributes_non_zero_tendency(self):
        # SC-2 / DERIV-01: with the thermal-mass node enabled and a mass temperature
        # differing from air, the derivative carries a non-zero tendency.
        unit = self._unit_with_node(thermal_mass_node_enabled=True)
        state = replace(self.cropless_state(), thermal_mass_temperature_k=305.0)
        derivatives = greenhouse_unit_climate_derivatives(unit, state, self._schedule(0.0, state))
        self.assertNotEqual(derivatives.thermal_mass_temperature_k_s, 0.0)

    def test_moisture_buffer_node_contributes_non_zero_tendency(self):
        # SC-2 / DERIV-02: with the moisture-buffer node enabled and a buffer vapour
        # pressure differing from air, the derivative carries a non-zero tendency.
        unit = self._unit_with_node(moisture_buffer_node_enabled=True)
        state = replace(self.cropless_state(), moisture_buffer_vapour_pressure_pa=2200.0)
        derivatives = greenhouse_unit_climate_derivatives(unit, state, self._schedule(0.0, state))
        self.assertNotEqual(derivatives.moisture_buffer_vapour_pressure_pa_s, 0.0)

    def test_vapour_tendency_includes_smooth_saturation_sink(self):
        # SC-3 / DERIV-03: the smooth saturation sink subtracts (vp - svp)/tau_sat_s
        # from the vapour tendency above saturation. Two units differing ONLY in
        # tau_sat_s isolate the sink (the non-sink terms are identical).
        air_t_k = self.cropless_state().air_temperature_k
        svp = saturated_vapour_pressure(kelvin_to_celsius(air_t_k))
        excess_pa = 500.0
        supersat = replace(self.cropless_state(), vapour_pressure_pa=svp + excess_pa)
        unit_fast = self._unit_with_node(tau_sat_s=30.0)
        unit_slow = self._unit_with_node(tau_sat_s=60.0)
        d_fast = greenhouse_unit_climate_derivatives(unit_fast, supersat, self._schedule(0.0, supersat))
        d_slow = greenhouse_unit_climate_derivatives(unit_slow, supersat, self._schedule(0.0, supersat))
        # Slower relaxation removes less => higher (less negative) tendency.
        self.assertGreater(d_slow.vapour_pressure_pa_s, d_fast.vapour_pressure_pa_s)
        expected = saturation_relaxation_flux(svp + excess_pa, svp, 30.0) - saturation_relaxation_flux(
            svp + excess_pa, svp, 60.0
        )
        self.assertAlmostEqual(d_slow.vapour_pressure_pa_s - d_fast.vapour_pressure_pa_s, expected, places=6)

    def test_no_hard_min_in_derivative_for_supersaturation(self):
        # SC-3: the sink is C0-continuous and linear in supersaturation (not a hard
        # min() clamp on the state). Its contribution grows proportionally with the
        # supersaturation excess — isolated via the tau_sat_s difference.
        air_t_k = self.cropless_state().air_temperature_k
        svp = saturated_vapour_pressure(kelvin_to_celsius(air_t_k))
        unit_fast = self._unit_with_node(tau_sat_s=30.0)
        unit_slow = self._unit_with_node(tau_sat_s=60.0)
        contributions = {}
        for excess in (100.0, 200.0, 400.0):
            s = replace(self.cropless_state(), vapour_pressure_pa=svp + excess)
            d_fast = greenhouse_unit_climate_derivatives(unit_fast, s, self._schedule(0.0, s))
            d_slow = greenhouse_unit_climate_derivatives(unit_slow, s, self._schedule(0.0, s))
            contributions[excess] = d_slow.vapour_pressure_pa_s - d_fast.vapour_pressure_pa_s
        self.assertGreater(contributions[100.0], 0.0)
        self.assertAlmostEqual(contributions[200.0] / contributions[100.0], 2.0, places=6)
        self.assertAlmostEqual(contributions[400.0] / contributions[100.0], 4.0, places=6)

    def test_ivp_result_exposes_clip_count_zero_on_smooth_window(self):
        # SC-4 / DERIV-05: with both nodes enabled on a smooth window the run succeeds
        # and every per-state clip-event count is zero.
        unit = GreenhouseUnit(
            replace(
                self.isolated_unit().parameters,
                thermal_mass_node_enabled=True,
                moisture_buffer_node_enabled=True,
            )
        )
        result = simulate_greenhouse_unit_ivp(
            unit,
            initial_state=self.cropless_state(),
            input_schedule=self._schedule,
            start_s=0.0,
            stop_s=60.0,
            t_eval_s=(0.0, 60.0),
        )
        self.assertTrue(result.ivp_result.success, result.ivp_result.message)
        self.assertEqual(result.vapour_pressure_clipping_event_count, 0)
        self.assertEqual(result.co2_clipping_event_count, 0)
        self.assertEqual(result.local_co2_clipping_event_count, 0)
        # WIRE-04 / D-04: the moisture-buffer (index 8) clip count is also zero on
        # the smooth window and exposed on the full-state IVP result.
        self.assertEqual(result.moisture_buffer_clipping_event_count, 0)
        climate = simulate_greenhouse_unit_climate_ivp(
            unit,
            initial_state=self.cropless_state(),
            input_schedule=self._schedule,
            start_s=0.0,
            stop_s=60.0,
            t_eval_s=(0.0, 60.0),
        )
        self.assertEqual(climate.vapour_pressure_clipping_event_count, 0)
        self.assertEqual(climate.moisture_buffer_clipping_event_count, 0)

    def test_climate_clip_event_counts_counts_moisture_buffer_index_8(self):
        # WIRE-04 / D-04: _climate_clip_event_counts returns a 4-tuple whose fourth
        # element counts negative index-8 (moisture_buffer_vapour_pressure_pa) output
        # points, post-hoc from raw solve_ivp output (no mutable accumulator).
        raw_states = np.zeros((len(GREENHOUSE_UNIT_CLIMATE_STATE_NAMES), 4))
        # Two negative index-8 points, one negative index-1 point.
        raw_states[8, 0] = -3.0
        raw_states[8, 2] = -1.0
        raw_states[1, 1] = -2.0
        counts = _climate_clip_event_counts(raw_states)
        self.assertEqual(len(counts), 4)
        vapour, co2, local_co2, moisture_buffer = counts
        self.assertEqual(vapour, 1)
        self.assertEqual(co2, 0)
        self.assertEqual(local_co2, 0)
        self.assertEqual(moisture_buffer, 2)

    def test_unpack_floors_negative_moisture_buffer_index_8(self):
        # WIRE-04 / D-04: a negative reported index-8 value is floored to 0.0 at
        # output (mirroring indices 1-3); index 7 (a temperature) stays unfloored.
        template = self.cropless_state()
        vector = list(pack_greenhouse_unit_climate_state(self.isolated_unit(), template, self._schedule(0.0, template)))
        vector[8] = -5.0  # moisture_buffer_vapour_pressure_pa goes negative
        vector[7] = 250.0  # thermal_mass_temperature_k (a temperature) stays as-is
        unpacked = unpack_greenhouse_unit_climate_state(vector, template_state=template)
        self.assertEqual(unpacked.moisture_buffer_vapour_pressure_pa, 0.0)
        self.assertAlmostEqual(unpacked.thermal_mass_temperature_k, 250.0)


if __name__ == "__main__":
    unittest.main()
