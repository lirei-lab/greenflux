import unittest
from dataclasses import replace

from greenflux.crop import StagedTomatoCropModel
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
        unit = self.isolated_unit()
        state = self.cropless_state()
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

    def test_full_state_ivp_notimplemented_for_thermal_mass_node(self):
        unit = self._unit_with_node(thermal_mass_node_enabled=True)
        with self.assertRaisesRegex(NotImplementedError, "thermal_mass_node_enabled"):
            simulate_greenhouse_unit_ivp(
                unit,
                initial_state=self.cropless_state(),
                input_schedule=self._schedule,
                start_s=0.0,
                stop_s=60.0,
                t_eval_s=(0.0, 60.0),
            )

    def test_climate_ivp_notimplemented_for_thermal_mass_node(self):
        unit = self._unit_with_node(thermal_mass_node_enabled=True)
        with self.assertRaisesRegex(NotImplementedError, "thermal_mass_node_enabled"):
            simulate_greenhouse_unit_climate_ivp(
                unit,
                initial_state=self.cropless_state(),
                input_schedule=self._schedule,
                start_s=0.0,
                stop_s=60.0,
                t_eval_s=(0.0, 60.0),
            )

    def test_full_state_ivp_notimplemented_for_moisture_buffer_node(self):
        unit = self._unit_with_node(moisture_buffer_node_enabled=True)
        with self.assertRaisesRegex(NotImplementedError, "moisture_buffer_node_enabled"):
            simulate_greenhouse_unit_ivp(
                unit,
                initial_state=self.cropless_state(),
                input_schedule=self._schedule,
                start_s=0.0,
                stop_s=60.0,
                t_eval_s=(0.0, 60.0),
            )

    def test_climate_ivp_notimplemented_for_moisture_buffer_node(self):
        unit = self._unit_with_node(moisture_buffer_node_enabled=True)
        with self.assertRaisesRegex(NotImplementedError, "moisture_buffer_node_enabled"):
            simulate_greenhouse_unit_climate_ivp(
                unit,
                initial_state=self.cropless_state(),
                input_schedule=self._schedule,
                start_s=0.0,
                stop_s=60.0,
                t_eval_s=(0.0, 60.0),
            )

    def test_notimplemented_message_directs_to_solver_fixed(self):
        unit = self._unit_with_node(thermal_mass_node_enabled=True)
        with self.assertRaisesRegex(NotImplementedError, "--solver fixed"):
            simulate_greenhouse_unit_ivp(
                unit,
                initial_state=self.cropless_state(),
                input_schedule=self._schedule,
                start_s=0.0,
                stop_s=60.0,
                t_eval_s=(0.0, 60.0),
            )

    def test_default_flags_do_not_raise_notimplemented(self):
        unit = self.isolated_unit()
        self.assertFalse(unit.parameters.thermal_mass_node_enabled)
        self.assertFalse(unit.parameters.moisture_buffer_node_enabled)
        # Both flags False (default): the guard must not raise; the run proceeds.
        result = simulate_greenhouse_unit_ivp(
            unit,
            initial_state=self.cropless_state(),
            input_schedule=self._schedule,
            start_s=0.0,
            stop_s=60.0,
            t_eval_s=(0.0, 60.0),
        )
        self.assertTrue(result.ivp_result.success, result.ivp_result.message)


if __name__ == "__main__":
    unittest.main()
