import unittest
from dataclasses import replace

from greenflux.crop import StagedTomatoCropModel
from greenflux.equipment import CO2LocalMixing, CondensationSurface, Dehumidifier, EnvelopeAssembly, EnvelopeBoundary, FoggingSystem, RoofVent
from greenflux.systems.greenhouse_unit import (
    GreenhouseUnit,
    GreenhouseUnitInputs,
    GreenhouseUnitParameters,
    GreenhouseUnitState,
)


class GreenhouseUnitTest(unittest.TestCase):
    def initial_state(self):
        crop = StagedTomatoCropModel().initial_state()
        return GreenhouseUnitState(
            air_temperature_k=293.15,
            vapour_pressure_pa=1800.0,
            co2_mg_m3=1200.0,
            crop=crop,
        )

    def isolated_unit(self):
        return GreenhouseUnit(
            GreenhouseUnitParameters(
                floor_area_m2=100.0,
                height_m=4.0,
                roof_vent=RoofVent(roof_to_floor_area_ratio=0.0, leakage_coefficient=0.0),
            )
        )

    def test_heating_increases_air_temperature(self):
        unit = GreenhouseUnit(GreenhouseUnitParameters(floor_area_m2=100.0, height_m=4.0))
        state = self.initial_state()

        result = unit.step(
            state,
            GreenhouseUnitInputs(
                outside_temperature_k=293.15,
                outside_relative_humidity_percent=70.0,
                heating_power_w_m2=40.0,
            ),
            dt_s=60.0,
        )

        self.assertGreater(result.state.air_temperature_k, state.air_temperature_k)
        self.assertEqual(result.fluxes.heating_w_m2, 40.0)

    def test_lighting_electric_power_is_exposed_for_resource_accounting(self):
        unit = self.isolated_unit()
        state = self.initial_state()

        result = unit.step(
            state,
            GreenhouseUnitInputs(
                outside_temperature_k=293.15,
                outside_relative_humidity_percent=70.0,
                lighting_power_w_m2=120.0,
            ),
            dt_s=60.0,
        )

        self.assertEqual(result.fluxes.lighting_electric_power_w_m2, 120.0)
        self.assertGreater(result.fluxes.lighting_heat_w_m2, 0.0)

    def test_moisture_buffer_node_humidifies_dry_air_from_store(self):
        # Buffer wetter than the air: it should release vapour and humidify the
        # air relative to the no-buffer model, while its own store dries down.
        crop = StagedTomatoCropModel().initial_state()
        state = GreenhouseUnitState(
            air_temperature_k=293.15,
            vapour_pressure_pa=1200.0,
            co2_mg_m3=1200.0,
            crop=crop,
            moisture_buffer_vapour_pressure_pa=2000.0,
        )
        inputs = GreenhouseUnitInputs(outside_temperature_k=293.15, outside_relative_humidity_percent=70.0)
        baseline_unit = GreenhouseUnit(GreenhouseUnitParameters(floor_area_m2=100.0, height_m=4.0))
        buffer_unit = GreenhouseUnit(replace(baseline_unit.parameters, moisture_buffer_node_enabled=True))
        baseline = baseline_unit.step(state, inputs, dt_s=300.0)
        buffer = buffer_unit.step(state, inputs, dt_s=300.0)

        self.assertIsNone(baseline.state.moisture_buffer_vapour_pressure_pa)
        self.assertGreater(buffer.state.vapour_pressure_pa, baseline.state.vapour_pressure_pa)
        self.assertIsNotNone(buffer.state.moisture_buffer_vapour_pressure_pa)
        self.assertLess(buffer.state.moisture_buffer_vapour_pressure_pa, 2000.0)

    def test_thermal_mass_node_buffers_air_cooling_at_night(self):
        # Cold outside, no heating or lighting: a warm thermal mass should slow
        # the air cooling relative to the no-mass model.
        crop = StagedTomatoCropModel().initial_state()
        state = GreenhouseUnitState(
            air_temperature_k=293.15,
            vapour_pressure_pa=1800.0,
            co2_mg_m3=1200.0,
            crop=crop,
            thermal_mass_temperature_k=298.15,
        )
        inputs = GreenhouseUnitInputs(
            outside_temperature_k=278.15,
            outside_relative_humidity_percent=80.0,
        )
        baseline_unit = GreenhouseUnit(GreenhouseUnitParameters(floor_area_m2=100.0, height_m=4.0))
        mass_unit = GreenhouseUnit(
            replace(baseline_unit.parameters, thermal_mass_node_enabled=True)
        )
        baseline = baseline_unit.step(state, inputs, dt_s=300.0)
        mass = mass_unit.step(state, inputs, dt_s=300.0)

        # Default-off path reports no thermal-mass coupling and keeps the state
        # field unset.
        self.assertEqual(baseline.fluxes.thermal_mass_air_heat_w_m2, 0.0)
        self.assertIsNone(baseline.state.thermal_mass_temperature_k)
        # With the node on, the warm mass delivers heat to the air, so the air is
        # warmer than the no-mass model, and the mass itself is tracked and cools.
        self.assertGreater(mass.fluxes.thermal_mass_air_heat_w_m2, 0.0)
        self.assertGreater(mass.state.air_temperature_k, baseline.state.air_temperature_k)
        self.assertIsNotNone(mass.state.thermal_mass_temperature_k)
        self.assertLess(mass.state.thermal_mass_temperature_k, 298.15)

    def test_canopy_node_balances_radiation_against_sensible_and_latent(self):
        state = self.initial_state()
        inputs = GreenhouseUnitInputs(
            outside_temperature_k=288.15,
            outside_relative_humidity_percent=70.0,
            global_radiation_w_m2=400.0,
            lighting_power_w_m2=0.0,
        )
        baseline_unit = GreenhouseUnit(
            GreenhouseUnitParameters(
                floor_area_m2=100.0,
                height_m=4.0,
                roof_vent=RoofVent(roof_to_floor_area_ratio=0.0, leakage_coefficient=0.0),
            )
        )
        node_unit = GreenhouseUnit(replace(baseline_unit.parameters, canopy_node_enabled=True))
        baseline = baseline_unit.step(state, inputs, dt_s=60.0)
        node = node_unit.step(state, inputs, dt_s=60.0)

        # Default-off path is unchanged and reports no canopy coupling.
        self.assertEqual(baseline.fluxes.canopy_air_heat_w_m2, 0.0)
        # The quasi-steady canopy closes: absorbed radiation == sensible to air
        # plus transpiration latent power.
        residual = (
            node.fluxes.solar_canopy_w_m2
            - node.fluxes.canopy_air_heat_w_m2
            - node.fluxes.crop_transpiration_w_m2
        )
        self.assertLess(abs(residual), 1.0)
        # Under strong radiation the canopy runs warmer than the air and delivers
        # net sensible heat to it.
        self.assertGreater(node.fluxes.canopy_temperature_k, state.air_temperature_k)
        self.assertGreater(node.fluxes.canopy_air_heat_w_m2, 0.0)

    def test_transpiration_sensible_fraction_cools_air_by_latent_power(self):
        state = self.initial_state()
        inputs = GreenhouseUnitInputs(
            outside_temperature_k=293.15,
            outside_relative_humidity_percent=70.0,
            lighting_power_w_m2=150.0,
            global_radiation_w_m2=200.0,
        )
        baseline_unit = GreenhouseUnit(
            GreenhouseUnitParameters(
                floor_area_m2=100.0,
                height_m=4.0,
                roof_vent=RoofVent(roof_to_floor_area_ratio=0.0, leakage_coefficient=0.0),
                transpiration_sensible_fraction=0.0,
            )
        )
        cooled_unit = GreenhouseUnit(
            replace(baseline_unit.parameters, transpiration_sensible_fraction=1.0)
        )
        dt_s = 60.0
        baseline = baseline_unit.step(state, inputs, dt_s=dt_s)
        cooled = cooled_unit.step(state, inputs, dt_s=dt_s)

        # Default fraction must leave behaviour unchanged; turning it on removes
        # exactly the transpiration latent power from the air sensible balance.
        self.assertGreater(baseline.fluxes.crop_transpiration_w_m2, 0.0)
        self.assertLess(cooled.state.air_temperature_k, baseline.state.air_temperature_k)
        heat_capacity_j_k = baseline_unit.air_parameters().heat_capacity_j_k
        expected_delta_k = (
            dt_s
            * baseline.fluxes.crop_transpiration_w_m2
            * baseline_unit.parameters.floor_area_m2
            / heat_capacity_j_k
        )
        self.assertAlmostEqual(
            baseline.state.air_temperature_k - cooled.state.air_temperature_k,
            expected_delta_k,
            places=6,
        )

    def test_envelope_assembly_exposes_boundary_heat_losses(self):
        assembly = EnvelopeAssembly(
            floor_area_m2=100.0,
            boundaries=(
                EnvelopeBoundary(name="roof", area_m2=120.0, u_w_m2_k=2.0),
                EnvelopeBoundary(name="wall", area_m2=50.0, u_w_m2_k=4.0, outdoor_exposure_fraction=0.5),
            ),
        )
        unit = GreenhouseUnit(
            GreenhouseUnitParameters(
                floor_area_m2=100.0,
                height_m=4.0,
                envelope_u_w_m2_k=assembly.effective_u_w_m2_k,
                envelope_assembly=assembly,
            )
        )
        state = self.initial_state()

        result = unit.step(
            state,
            GreenhouseUnitInputs(
                outside_temperature_k=283.15,
                outside_relative_humidity_percent=70.0,
            ),
            dt_s=60.0,
        )

        self.assertEqual([loss.name for loss in result.fluxes.envelope_boundary_losses], ["roof", "wall"])
        self.assertAlmostEqual(
            result.fluxes.envelope_loss_w_m2,
            sum(loss.heat_loss_w_m2 for loss in result.fluxes.envelope_boundary_losses),
        )
        self.assertAlmostEqual(result.fluxes.envelope_loss_w_m2, assembly.effective_u_w_m2_k * 10.0)

    def test_ventilation_reduces_co2_when_inside_is_high(self):
        unit = GreenhouseUnit(GreenhouseUnitParameters(floor_area_m2=100.0, height_m=4.0))
        state = self.initial_state()

        result = unit.step(
            state,
            GreenhouseUnitInputs(
                outside_temperature_k=293.15,
                outside_relative_humidity_percent=70.0,
                outside_co2_mg_m3=700.0,
                wind_speed_m_s=2.0,
                roof_opening=0.5,
            ),
            dt_s=60.0,
        )

        self.assertGreater(result.fluxes.co2_ventilation_mg_m2_s, 0.0)
        self.assertLess(result.state.co2_mg_m3, state.co2_mg_m3)
        self.assertGreater(result.fluxes.ventilation_exchange_m3_m2_s, 0.0)
        self.assertAlmostEqual(
            result.fluxes.co2_ventilation_mg_m2_s,
            result.fluxes.ventilation_exchange_m3_m2_s * (state.co2_mg_m3 - 700.0),
        )

    def test_co2_ventilation_multiplier_does_not_change_physical_air_exchange(self):
        base = GreenhouseUnit(GreenhouseUnitParameters(floor_area_m2=100.0, height_m=4.0))
        reduced_loss = GreenhouseUnit(
            GreenhouseUnitParameters(
                floor_area_m2=100.0,
                height_m=4.0,
                co2_ventilation_exchange_multiplier=0.5,
            )
        )
        state = self.initial_state()
        inputs = GreenhouseUnitInputs(
            outside_temperature_k=293.15,
            outside_relative_humidity_percent=70.0,
            outside_co2_mg_m3=700.0,
            wind_speed_m_s=2.0,
            roof_opening=0.5,
        )

        base_result = base.step(state, inputs, dt_s=60.0)
        reduced_result = reduced_loss.step(state, inputs, dt_s=60.0)

        self.assertAlmostEqual(
            reduced_result.fluxes.ventilation_exchange_m3_m2_s,
            base_result.fluxes.ventilation_exchange_m3_m2_s,
        )
        self.assertAlmostEqual(
            reduced_result.fluxes.co2_ventilation_exchange_m3_m2_s,
            0.5 * base_result.fluxes.co2_ventilation_exchange_m3_m2_s,
        )
        self.assertLess(reduced_result.fluxes.co2_ventilation_mg_m2_s, base_result.fluxes.co2_ventilation_mg_m2_s)

    def test_physical_ventilation_exchange_increases_with_opening_and_wind(self):
        unit = GreenhouseUnit(
            GreenhouseUnitParameters(
                floor_area_m2=100.0,
                height_m=4.0,
                roof_vent=RoofVent(roof_to_floor_area_ratio=0.2, leakage_coefficient=0.0),
            )
        )
        state = self.initial_state()
        base_inputs = dict(
            outside_temperature_k=283.15,
            outside_relative_humidity_percent=70.0,
            outside_co2_mg_m3=700.0,
        )

        closed = unit.step(state, GreenhouseUnitInputs(**base_inputs, wind_speed_m_s=1.0, roof_opening=0.0), dt_s=60.0)
        open_low_wind = unit.step(state, GreenhouseUnitInputs(**base_inputs, wind_speed_m_s=1.0, roof_opening=0.4), dt_s=60.0)
        open_high_wind = unit.step(state, GreenhouseUnitInputs(**base_inputs, wind_speed_m_s=4.0, roof_opening=0.4), dt_s=60.0)

        self.assertAlmostEqual(closed.fluxes.ventilation_exchange_m3_m2_s, 0.0)
        self.assertGreater(open_low_wind.fluxes.ventilation_exchange_m3_m2_s, closed.fluxes.ventilation_exchange_m3_m2_s)
        self.assertGreater(open_high_wind.fluxes.ventilation_exchange_m3_m2_s, open_low_wind.fluxes.ventilation_exchange_m3_m2_s)

    def test_ventilation_flow_resistance_is_reported(self):
        free = GreenhouseUnit(
            GreenhouseUnitParameters(
                floor_area_m2=100.0,
                height_m=4.0,
                roof_vent=RoofVent(roof_to_floor_area_ratio=0.2, leakage_coefficient=0.0),
            )
        )
        restricted = GreenhouseUnit(
            GreenhouseUnitParameters(
                floor_area_m2=100.0,
                height_m=4.0,
                roof_vent=RoofVent(
                    roof_to_floor_area_ratio=0.2,
                    leakage_coefficient=0.0,
                    flow_resistance_coefficient=8.0,
                ),
            )
        )
        state = self.initial_state()
        inputs = GreenhouseUnitInputs(
            outside_temperature_k=283.15,
            outside_relative_humidity_percent=70.0,
            outside_co2_mg_m3=700.0,
            wind_speed_m_s=2.0,
            roof_opening=0.4,
        )

        free_result = free.step(state, inputs, dt_s=60.0)
        restricted_result = restricted.step(state, inputs, dt_s=60.0)

        self.assertLess(restricted_result.fluxes.ventilation_exchange_m3_m2_s, free_result.fluxes.ventilation_exchange_m3_m2_s)
        self.assertLess(restricted_result.fluxes.ventilation_flow_reduction_factor, 1.0)

    def test_explicit_vapour_source_and_sink_affect_air_vapour_pressure(self):
        unit = GreenhouseUnit(GreenhouseUnitParameters(floor_area_m2=100.0, height_m=4.0))
        state = self.initial_state()

        humidified = unit.step(
            state,
            GreenhouseUnitInputs(
                outside_temperature_k=293.15,
                outside_relative_humidity_percent=70.0,
                vapour_source_kg_m2_s=1.0e-5,
            ),
            dt_s=60.0,
        )
        dehumidified = unit.step(
            state,
            GreenhouseUnitInputs(
                outside_temperature_k=293.15,
                outside_relative_humidity_percent=70.0,
                vapour_sink_kg_m2_s=1.0e-5,
            ),
            dt_s=60.0,
        )

        self.assertGreater(humidified.state.vapour_pressure_pa, state.vapour_pressure_pa)
        self.assertLess(dehumidified.state.vapour_pressure_pa, state.vapour_pressure_pa)
        self.assertEqual(humidified.fluxes.vapour_source_kg_m2_s, 1.0e-5)
        self.assertEqual(dehumidified.fluxes.vapour_sink_kg_m2_s, 1.0e-5)

    def test_crop_transpiration_adds_vapour_under_light(self):
        unit = GreenhouseUnit(GreenhouseUnitParameters(floor_area_m2=100.0, height_m=4.0))
        state = self.initial_state()

        result = unit.step(
            state,
            GreenhouseUnitInputs(
                outside_temperature_k=293.15,
                outside_relative_humidity_percent=70.0,
                global_radiation_w_m2=500.0,
            ),
            dt_s=60.0,
        )

        self.assertGreater(result.fluxes.crop_transpiration_kg_m2_s, 0.0)
        self.assertGreater(result.fluxes.crop_transpiration_w_m2, 0.0)
        self.assertGreater(result.state.vapour_pressure_pa, state.vapour_pressure_pa)

    def test_solar_and_lighting_drive_crop_without_negative_states(self):
        unit = GreenhouseUnit(GreenhouseUnitParameters(floor_area_m2=100.0, height_m=4.0))
        state = self.initial_state()

        result = unit.step(
            state,
            GreenhouseUnitInputs(
                outside_temperature_k=290.15,
                outside_relative_humidity_percent=80.0,
                global_radiation_w_m2=500.0,
                lighting_power_w_m2=50.0,
            ),
            dt_s=300.0,
        )

        self.assertGreater(result.fluxes.solar_canopy_w_m2, 0.0)
        self.assertGreaterEqual(result.state.crop.buffer_mg_m2, 0.0)
        self.assertGreaterEqual(result.state.vapour_pressure_pa, 0.0)
        self.assertGreaterEqual(result.state.co2_mg_m3, 0.0)

    def test_crop_co2_uptake_reduces_air_co2_when_isolated(self):
        unit = self.isolated_unit()
        state = self.initial_state()

        result = unit.step(
            state,
            GreenhouseUnitInputs(
                outside_temperature_k=293.15,
                outside_relative_humidity_percent=70.0,
                global_radiation_w_m2=600.0,
                lighting_power_w_m2=75.0,
            ),
            dt_s=300.0,
        )

        self.assertAlmostEqual(result.fluxes.ventilation_exchange_m3_m2_s, 0.0)
        self.assertGreater(result.fluxes.crop_co2_exchange_mg_m2_s, 0.0)
        self.assertLess(result.state.co2_mg_m3, state.co2_mg_m3)

    def test_co2_injection_increases_air_co2_and_is_reported(self):
        unit = self.isolated_unit()
        state = self.initial_state()
        injection = 100.0

        result = unit.step(
            state,
            GreenhouseUnitInputs(
                outside_temperature_k=293.15,
                outside_relative_humidity_percent=70.0,
                co2_injection_mg_m2_s=injection,
            ),
            dt_s=60.0,
        )

        self.assertEqual(result.fluxes.co2_injection_mg_m2_s, injection)
        self.assertGreater(result.state.co2_mg_m3, state.co2_mg_m3)

    def test_default_co2_sensor_follows_conservative_global_state(self):
        unit = self.isolated_unit()
        state = self.initial_state()

        result = unit.step(
            state,
            GreenhouseUnitInputs(
                outside_temperature_k=293.15,
                outside_relative_humidity_percent=70.0,
                co2_injection_mg_m2_s=100.0,
            ),
            dt_s=60.0,
        )

        self.assertAlmostEqual(result.fluxes.sensor_co2_mg_m3, result.state.co2_mg_m3)
        self.assertAlmostEqual(result.fluxes.local_co2_mg_m3, result.state.co2_mg_m3)
        self.assertAlmostEqual(result.state.local_co2_mg_m3, result.state.co2_mg_m3)

    def test_local_co2_sensor_can_exceed_global_without_changing_balance(self):
        unit = GreenhouseUnit(
            GreenhouseUnitParameters(
                floor_area_m2=100.0,
                height_m=4.0,
                roof_vent=RoofVent(roof_to_floor_area_ratio=0.0, leakage_coefficient=0.0),
                co2_local_mixing=CO2LocalMixing(
                    local_volume_fraction=0.25,
                    exchange_rate_s=0.0,
                    injection_capture_fraction=0.5,
                    sensor_global_weight=0.0,
                ),
            )
        )
        state = self.initial_state()

        result = unit.step(
            state,
            GreenhouseUnitInputs(
                outside_temperature_k=293.15,
                outside_relative_humidity_percent=70.0,
                co2_injection_mg_m2_s=100.0,
            ),
            dt_s=60.0,
        )

        co2_net_mg_m2_s = (
            result.fluxes.co2_injection_mg_m2_s
            - result.fluxes.co2_ventilation_mg_m2_s
            - result.fluxes.crop_co2_exchange_mg_m2_s
        )
        expected_global = max(
            0.0,
            state.co2_mg_m3 + 60.0 * co2_net_mg_m2_s / unit.parameters.co2_capacity_m,
        )

        self.assertAlmostEqual(result.state.co2_mg_m3, expected_global)
        self.assertGreater(result.fluxes.sensor_co2_mg_m3, result.state.co2_mg_m3)
        self.assertGreater(result.fluxes.local_co2_injection_gain_mg_m3_s, 0.0)

    def test_lighting_increases_crop_co2_uptake_and_transpiration(self):
        unit = self.isolated_unit()
        state = self.initial_state()
        inputs = dict(
            outside_temperature_k=293.15,
            outside_relative_humidity_percent=70.0,
            global_radiation_w_m2=0.0,
        )

        dark = unit.step(state, GreenhouseUnitInputs(**inputs, lighting_power_w_m2=0.0), dt_s=60.0)
        lit = unit.step(state, GreenhouseUnitInputs(**inputs, lighting_power_w_m2=100.0), dt_s=60.0)

        self.assertGreater(lit.fluxes.crop_co2_exchange_mg_m2_s, dark.fluxes.crop_co2_exchange_mg_m2_s)
        self.assertGreater(lit.fluxes.crop_transpiration_kg_m2_s, dark.fluxes.crop_transpiration_kg_m2_s)
        self.assertGreater(lit.state.crop.buffer_mg_m2, dark.state.crop.buffer_mg_m2)

    def test_crop_water_stress_reduces_crop_feedbacks_to_air(self):
        unit = self.isolated_unit()
        state = self.initial_state()
        inputs = dict(
            outside_temperature_k=293.15,
            outside_relative_humidity_percent=70.0,
            global_radiation_w_m2=500.0,
            lighting_power_w_m2=50.0,
        )

        unstressed = unit.step(state, GreenhouseUnitInputs(**inputs, crop_water_stress=1.0), dt_s=60.0)
        stressed = unit.step(state, GreenhouseUnitInputs(**inputs, crop_water_stress=0.25), dt_s=60.0)

        self.assertLess(stressed.fluxes.crop_transpiration_kg_m2_s, unstressed.fluxes.crop_transpiration_kg_m2_s)
        self.assertLess(stressed.fluxes.crop_co2_exchange_mg_m2_s, unstressed.fluxes.crop_co2_exchange_mg_m2_s)
        self.assertLess(stressed.state.vapour_pressure_pa, unstressed.state.vapour_pressure_pa)
        self.assertGreater(stressed.state.co2_mg_m3, unstressed.state.co2_mg_m3)

    def test_screen_closure_reduces_canopy_solar_ventilation_and_transpiration(self):
        unit = GreenhouseUnit(
            GreenhouseUnitParameters(
                floor_area_m2=100.0,
                height_m=4.0,
                roof_vent=RoofVent(roof_to_floor_area_ratio=0.2, leakage_coefficient=0.0),
            )
        )
        state = self.initial_state()
        inputs = dict(
            outside_temperature_k=283.15,
            outside_relative_humidity_percent=70.0,
            global_radiation_w_m2=600.0,
            wind_speed_m_s=2.0,
            roof_opening=0.5,
        )

        open_screen = unit.step(state, GreenhouseUnitInputs(**inputs, screen_closure=0.0), dt_s=60.0)
        closed_screen = unit.step(state, GreenhouseUnitInputs(**inputs, screen_closure=0.95), dt_s=60.0)

        self.assertLess(closed_screen.fluxes.solar_canopy_w_m2, open_screen.fluxes.solar_canopy_w_m2)
        self.assertLess(
            closed_screen.fluxes.ventilation_exchange_m3_m2_s,
            open_screen.fluxes.ventilation_exchange_m3_m2_s,
        )
        self.assertLess(
            closed_screen.fluxes.crop_transpiration_kg_m2_s,
            open_screen.fluxes.crop_transpiration_kg_m2_s,
        )

    def test_vapour_ventilation_removes_vapour_when_inside_is_more_humid(self):
        unit = GreenhouseUnit(
            GreenhouseUnitParameters(
                floor_area_m2=100.0,
                height_m=4.0,
                roof_vent=RoofVent(roof_to_floor_area_ratio=0.2, leakage_coefficient=0.0),
            )
        )
        state = replace(
            self.initial_state(),
            vapour_pressure_pa=2500.0,
            crop=replace(self.initial_state().crop, leaf_mg_m2=0.0),
        )

        result = unit.step(
            state,
            GreenhouseUnitInputs(
                outside_temperature_k=293.15,
                outside_relative_humidity_percent=30.0,
                wind_speed_m_s=2.0,
                roof_opening=0.5,
            ),
            dt_s=60.0,
        )

        self.assertGreater(result.fluxes.vapour_ventilation_kg_s, 0.0)
        self.assertAlmostEqual(result.fluxes.crop_transpiration_kg_m2_s, 0.0)
        self.assertLess(result.state.vapour_pressure_pa, state.vapour_pressure_pa)

    def test_cover_condensation_surface_removes_vapour_and_is_reported(self):
        unit = GreenhouseUnit(
            GreenhouseUnitParameters(
                floor_area_m2=100.0,
                height_m=4.0,
                roof_vent=RoofVent(roof_to_floor_area_ratio=0.0, leakage_coefficient=0.0),
                cover_condensation=CondensationSurface(
                    enabled=True,
                    area_fraction=1.0,
                    air_temperature_weight=0.0,
                    time_constant_s=300.0,
                ),
            )
        )
        state = replace(self.initial_state(), vapour_pressure_pa=2500.0)

        result = unit.step(
            state,
            GreenhouseUnitInputs(
                outside_temperature_k=283.15,
                outside_relative_humidity_percent=70.0,
            ),
            dt_s=300.0,
        )

        self.assertGreater(result.fluxes.cover_condensation_kg_m2_s, 0.0)
        self.assertLess(result.state.vapour_pressure_pa, state.vapour_pressure_pa)
        self.assertAlmostEqual(result.state.cover_temperature_k, result.fluxes.cover_temperature_k)

    def test_screen_and_floor_condensation_surfaces_are_reported_separately(self):
        surface = CondensationSurface(
            enabled=True,
            area_fraction=1.0,
            air_temperature_weight=0.0,
            time_constant_s=300.0,
        )
        unit = GreenhouseUnit(
            GreenhouseUnitParameters(
                floor_area_m2=100.0,
                height_m=4.0,
                roof_vent=RoofVent(roof_to_floor_area_ratio=0.0, leakage_coefficient=0.0),
                screen_condensation=surface,
                floor_condensation=surface,
            )
        )
        state = replace(self.initial_state(), vapour_pressure_pa=2500.0)

        result = unit.step(
            state,
            GreenhouseUnitInputs(
                outside_temperature_k=283.15,
                outside_relative_humidity_percent=70.0,
                screen_closure=1.0,
            ),
            dt_s=300.0,
        )

        self.assertGreater(result.fluxes.screen_condensation_kg_m2_s, 0.0)
        self.assertGreater(result.fluxes.floor_condensation_kg_m2_s, 0.0)
        self.assertAlmostEqual(result.state.screen_temperature_k, result.fluxes.screen_temperature_k)
        self.assertAlmostEqual(result.state.floor_temperature_k, result.fluxes.floor_temperature_k)

    def test_humidity_equipment_affects_vapour_and_reports_energy(self):
        unit = GreenhouseUnit(
            GreenhouseUnitParameters(
                floor_area_m2=100.0,
                height_m=4.0,
                roof_vent=RoofVent(roof_to_floor_area_ratio=0.0, leakage_coefficient=0.0),
                dehumidifier=Dehumidifier(capacity_kg_m2_s=2.0e-6),
                fogging_system=FoggingSystem(capacity_kg_m2_s=5.0e-6),
            )
        )
        state = replace(
            self.initial_state(),
            vapour_pressure_pa=1800.0,
            crop=replace(self.initial_state().crop, leaf_mg_m2=0.0),
        )

        fogged = unit.step(
            state,
            GreenhouseUnitInputs(
                outside_temperature_k=293.15,
                outside_relative_humidity_percent=60.0,
                fogging_control=1.0,
            ),
            dt_s=60.0,
        )
        dried = unit.step(
            state,
            GreenhouseUnitInputs(
                outside_temperature_k=293.15,
                outside_relative_humidity_percent=60.0,
                dehumidifier_control=1.0,
            ),
            dt_s=60.0,
        )

        self.assertAlmostEqual(fogged.fluxes.fogging_vapour_added_kg_m2_s, 5.0e-6)
        self.assertLess(fogged.fluxes.fogging_latent_power_w_m2, 0.0)
        self.assertGreater(fogged.state.vapour_pressure_pa, state.vapour_pressure_pa)
        self.assertAlmostEqual(dried.fluxes.dehumidifier_vapour_removed_kg_m2_s, 2.0e-6)
        self.assertAlmostEqual(dried.fluxes.total_vapour_sink_kg_m2_s, 2.0e-6)
        self.assertGreater(dried.fluxes.dehumidifier_sensible_heat_w_m2, 0.0)
        self.assertLess(dried.state.vapour_pressure_pa, state.vapour_pressure_pa)

    def test_fogging_latent_power_cools_air(self):
        unit = GreenhouseUnit(
            GreenhouseUnitParameters(
                floor_area_m2=100.0,
                height_m=4.0,
                roof_vent=RoofVent(roof_to_floor_area_ratio=0.0, leakage_coefficient=0.0),
                envelope_u_w_m2_k=0.0,
                fogging_system=FoggingSystem(capacity_kg_m2_s=5.0e-6),
            )
        )
        state = replace(
            self.initial_state(),
            crop=replace(self.initial_state().crop, leaf_mg_m2=0.0),
        )
        inputs = dict(
            outside_temperature_k=state.air_temperature_k,
            outside_relative_humidity_percent=60.0,
        )

        dry = unit.step(state, GreenhouseUnitInputs(**inputs, fogging_control=0.0), dt_s=60.0)
        fogged = unit.step(state, GreenhouseUnitInputs(**inputs, fogging_control=1.0), dt_s=60.0)

        self.assertLess(fogged.state.air_temperature_k, dry.state.air_temperature_k)
        self.assertGreater(fogged.state.vapour_pressure_pa, dry.state.vapour_pressure_pa)
        self.assertLess(fogged.fluxes.fogging_latent_power_w_m2, 0.0)

    def test_vapour_pressure_state_matches_reported_flow_balance(self):
        unit = GreenhouseUnit(
            GreenhouseUnitParameters(
                floor_area_m2=100.0,
                height_m=4.0,
                roof_vent=RoofVent(roof_to_floor_area_ratio=0.2, leakage_coefficient=0.0),
            )
        )
        state = self.initial_state()
        inputs = GreenhouseUnitInputs(
            outside_temperature_k=288.15,
            outside_relative_humidity_percent=55.0,
            global_radiation_w_m2=500.0,
            wind_speed_m_s=1.5,
            roof_opening=0.35,
            vapour_source_kg_m2_s=2.0e-6,
            vapour_sink_kg_m2_s=1.0e-6,
        )

        result = unit.step(state, inputs, dt_s=60.0)

        vapour_net_kg_s = unit.parameters.floor_area_m2 * (
            result.fluxes.vapour_source_kg_m2_s
            + result.fluxes.fogging_vapour_added_kg_m2_s
            + result.fluxes.crop_transpiration_kg_m2_s
            - result.fluxes.total_vapour_sink_kg_m2_s
        ) - result.fluxes.vapour_ventilation_kg_s
        expected_vapour_pressure = max(
            0.0,
            state.vapour_pressure_pa
            + 60.0
            * vapour_net_kg_s
            * unit.parameters.vapour_capacity_pa_s_kg
            / unit.parameters.floor_area_m2,
        )

        self.assertAlmostEqual(result.state.vapour_pressure_pa, expected_vapour_pressure)
        self.assertAlmostEqual(
            result.fluxes.vapour_pressure_tendency_pa_s,
            vapour_net_kg_s * unit.parameters.vapour_capacity_pa_s_kg / unit.parameters.floor_area_m2,
        )
        self.assertEqual(result.fluxes.vapour_pressure_clipping_pa, 0.0)

    def test_air_temperature_state_matches_reported_sensible_heat_balance(self):
        unit = GreenhouseUnit(
            GreenhouseUnitParameters(
                floor_area_m2=100.0,
                height_m=4.0,
                roof_vent=RoofVent(roof_to_floor_area_ratio=0.2, leakage_coefficient=0.0),
            )
        )
        state = self.initial_state()
        inputs = GreenhouseUnitInputs(
            outside_temperature_k=286.15,
            outside_relative_humidity_percent=65.0,
            global_radiation_w_m2=450.0,
            wind_speed_m_s=2.0,
            roof_opening=0.4,
            heating_power_w_m2=35.0,
            lighting_power_w_m2=50.0,
        )

        result = unit.step(state, inputs, dt_s=60.0)

        sensible_heat_flow_w = unit.parameters.floor_area_m2 * (
            result.fluxes.heating_w_m2
            + result.fluxes.lighting_heat_w_m2
            + result.fluxes.dehumidifier_sensible_heat_w_m2
            + result.fluxes.solar_air_w_m2
            - result.fluxes.envelope_loss_w_m2
            - result.fluxes.ventilation_heat_w_m2
        )
        expected_temperature = state.air_temperature_k + 60.0 * sensible_heat_flow_w / unit.air_parameters().heat_capacity_j_k

        self.assertAlmostEqual(result.state.air_temperature_k, expected_temperature)
        self.assertAlmostEqual(
            result.fluxes.air_temperature_tendency_k_s,
            sensible_heat_flow_w / unit.air_parameters().heat_capacity_j_k,
        )

    def test_co2_state_matches_reported_flow_balance(self):
        unit = GreenhouseUnit(
            GreenhouseUnitParameters(
                floor_area_m2=100.0,
                height_m=4.0,
                roof_vent=RoofVent(roof_to_floor_area_ratio=0.2, leakage_coefficient=0.0),
            )
        )
        state = self.initial_state()
        inputs = GreenhouseUnitInputs(
            outside_temperature_k=288.15,
            outside_relative_humidity_percent=55.0,
            outside_co2_mg_m3=760.0,
            global_radiation_w_m2=500.0,
            wind_speed_m_s=1.5,
            roof_opening=0.35,
            co2_injection_mg_m2_s=12.0,
        )

        result = unit.step(state, inputs, dt_s=60.0)

        co2_net_mg_m2_s = (
            result.fluxes.co2_injection_mg_m2_s
            - result.fluxes.co2_ventilation_mg_m2_s
            - result.fluxes.crop_co2_exchange_mg_m2_s
        )
        expected_co2 = max(
            0.0,
            state.co2_mg_m3 + 60.0 * co2_net_mg_m2_s / unit.parameters.co2_capacity_m,
        )

        self.assertAlmostEqual(result.state.co2_mg_m3, expected_co2)
        self.assertAlmostEqual(result.fluxes.co2_tendency_mg_m3_s, co2_net_mg_m2_s / unit.parameters.co2_capacity_m)
        self.assertEqual(result.fluxes.co2_clipping_mg_m3, 0.0)

    def test_nonnegative_state_guards_report_clipping(self):
        crop = replace(self.initial_state().crop, leaf_mg_m2=0.0)
        state = replace(self.initial_state(), vapour_pressure_pa=1.0, co2_mg_m3=1000.0, crop=crop)
        vapour_unit = self.isolated_unit()

        vapour_result = vapour_unit.step(
            state,
            GreenhouseUnitInputs(
                outside_temperature_k=293.15,
                outside_relative_humidity_percent=70.0,
                vapour_sink_kg_m2_s=1.0e-3,
            ),
            dt_s=600.0,
        )

        self.assertEqual(vapour_result.state.vapour_pressure_pa, 0.0)
        self.assertGreater(vapour_result.fluxes.vapour_pressure_clipping_pa, 0.0)

        co2_unit = GreenhouseUnit(
            GreenhouseUnitParameters(
                floor_area_m2=100.0,
                height_m=4.0,
                co2_capacity_m=0.01,
                roof_vent=RoofVent(roof_to_floor_area_ratio=1.0, leakage_coefficient=0.0),
            )
        )
        co2_result = co2_unit.step(
            state,
            GreenhouseUnitInputs(
                outside_temperature_k=293.15,
                outside_relative_humidity_percent=70.0,
                outside_co2_mg_m3=0.0,
                wind_speed_m_s=20.0,
                roof_opening=1.0,
            ),
            dt_s=600.0,
        )

        self.assertEqual(co2_result.state.co2_mg_m3, 0.0)
        self.assertGreater(co2_result.fluxes.co2_clipping_mg_m3, 0.0)


if __name__ == "__main__":
    unittest.main()
