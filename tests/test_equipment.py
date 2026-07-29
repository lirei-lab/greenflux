import unittest

from greenflux.equipment import (
    Boiler,
    CO2DosingMemory,
    CO2LocalMixing,
    CO2Tank,
    CondensationSurface,
    Dehumidifier,
    DripperLine,
    EnvelopeAssembly,
    EnvelopeBoundary,
    FanVentilator,
    FertigationSolution,
    FlueGasCO2Source,
    FoggingSystem,
    InfiltrationLeakage,
    LampFixture,
    MovableScreen,
    PipeCircuit,
    PipeHeatingNetwork,
    RoofVent,
    ScreenMaterial,
)


class EquipmentTest(unittest.TestCase):
    def test_lamp_fixture_splits_power_and_clamps_dimming(self):
        lamp = LampFixture.led(100.0)

        output = lamp.output(0.5)
        off_output = lamp.output(-1.0)
        full_output = lamp.output(2.0)

        self.assertEqual(output.electric_power_w_m2, 50.0)
        self.assertAlmostEqual(output.par_w_m2, 22.5)
        self.assertAlmostEqual(output.radiant_heat_w_m2, 30.0)
        self.assertEqual(off_output.electric_power_w_m2, 0.0)
        self.assertEqual(full_output.electric_power_w_m2, 100.0)

    def test_lamp_fixture_rejects_invalid_fractions(self):
        with self.assertRaises(ValueError):
            LampFixture(100.0, 0.5, 0.5, 0.5, 0.0)

        with self.assertRaises(ValueError):
            LampFixture(-1.0, 0.2, 0.2, 0.2, 0.2)

    def test_boiler_meets_load_with_capacity_limit(self):
        boiler = Boiler(nominal_heat_power_w=1000.0, efficiency=0.8)

        result = boiler.meet_load(1200.0)

        self.assertEqual(result.delivered_heat_w, 1000.0)
        self.assertEqual(result.fuel_power_w, 1250.0)
        self.assertEqual(result.unmet_heat_w, 200.0)

    def test_pipe_circuit_exchanges_heat(self):
        circuit = PipeCircuit(ua_w_k=500.0)

        result = circuit.exchange(inlet_temperature_k=330.0, air_temperature_k=295.0, mass_flow_kg_s=0.2)

        self.assertGreater(result.heat_flow_w, 0.0)
        self.assertLess(result.outlet_temperature_k, 330.0)

    def test_pipe_circuit_handles_no_flow(self):
        circuit = PipeCircuit(ua_w_k=500.0)

        result = circuit.exchange(inlet_temperature_k=330.0, air_temperature_k=295.0, mass_flow_kg_s=0.0)

        self.assertEqual(result.heat_flow_w, 0.0)
        self.assertEqual(result.outlet_temperature_k, 330.0)

    def test_greenlight_pipe_network_presets_use_real_geometry(self):
        rail = PipeHeatingNetwork.greenlight_pipe_rail()
        grow = PipeHeatingNetwork.greenlight_grow_pipe()

        rail_output = rail.heat_output(pipe_temperature_k=323.15, air_temperature_k=293.15)
        grow_output = grow.heat_output(pipe_temperature_k=313.15, air_temperature_k=293.15)

        self.assertEqual(len(rail.segments), 3)
        self.assertEqual(len(grow.segments), 4)
        self.assertGreater(rail_output.heat_flux_w_m2, 0.0)
        self.assertGreater(grow_output.heat_flux_w_m2, 0.0)

    def test_envelope_assembly_aggregates_boundary_conductance(self):
        assembly = EnvelopeAssembly(
            floor_area_m2=144.0,
            boundaries=(
                EnvelopeBoundary(name="roof", area_m2=156.0, u_w_m2_k=1.8),
                EnvelopeBoundary(name="corridor_wall", area_m2=80.0, u_w_m2_k=4.0, outdoor_exposure_fraction=0.25),
            ),
        )

        self.assertAlmostEqual(assembly.total_conductance_w_k, 156.0 * 1.8 + 80.0 * 4.0 * 0.25)
        self.assertAlmostEqual(assembly.effective_u_w_m2_k, assembly.total_conductance_w_k / 144.0)
        self.assertAlmostEqual(
            assembly.heat_loss_w_m2(inside_temperature_k=293.15, outside_temperature_k=283.15),
            assembly.effective_u_w_m2_k * 10.0,
        )
        losses = assembly.boundary_heat_losses(inside_temperature_k=293.15, outside_temperature_k=283.15)

        self.assertEqual([loss.name for loss in losses], ["roof", "corridor_wall"])
        self.assertAlmostEqual(sum(loss.heat_loss_w_m2 for loss in losses), assembly.effective_u_w_m2_k * 10.0)

    def test_screen_material_effects(self):
        screen = MovableScreen(ScreenMaterial.blackout())

        open_effect = screen.effect(0.0)
        closed_effect = screen.effect(1.0)

        self.assertEqual(open_effect.transmitted_shortwave_fraction, 1.0)
        self.assertLess(closed_effect.transmitted_shortwave_fraction, 0.1)
        self.assertLess(closed_effect.light_pollution_fraction, 0.05)

    def test_roof_vent_and_fan_outputs_are_non_negative(self):
        vent = RoofVent()
        fan = FanVentilator(max_flow_m3_s=10.0, floor_area_m2=100.0)
        leakage = InfiltrationLeakage()

        natural = vent.exchange(
            opening=0.5,
            wind_speed_m_s=3.0,
            inside_temperature_k=295.0,
            outside_temperature_k=285.0,
            screen_closure=0.5,
            thermal_screen=True,
        )
        forced = fan.output(0.5)
        infiltration = leakage.output(wind_speed_m_s=2.0)

        self.assertGreaterEqual(natural.air_exchange_m3_m2_s, 0.0)
        self.assertGreaterEqual(natural.top_exchange_m3_m2_s, 0.0)
        self.assertAlmostEqual(forced.air_exchange_m3_m2_s, 0.05)
        self.assertGreater(forced.electric_power_w_m2, 0.0)
        self.assertGreater(infiltration.air_exchange_m3_m2_s, 0.0)

    def test_humidity_equipment_accounts_for_water_and_energy(self):
        dehumidifier = Dehumidifier(capacity_kg_m2_s=1.0e-5)
        fogging = FoggingSystem(capacity_kg_m2_s=2.0e-5)

        dry = dehumidifier.output(control=1.0, vapour_excess_kg_m2_s=4.0e-6)
        wet = fogging.output(0.5)

        self.assertEqual(dry.vapour_removed_kg_m2_s, 4.0e-6)
        self.assertGreater(dry.electric_power_w_m2, 0.0)
        self.assertAlmostEqual(wet.vapour_added_kg_m2_s, 1.0e-5)
        self.assertLess(wet.latent_power_w_m2, 0.0)

    def test_condensation_surface_removes_vapour_when_surface_is_cold(self):
        surface = CondensationSurface(enabled=True, area_fraction=1.0, air_temperature_weight=0.0)

        output = surface.step(
            surface_temperature_k=283.15,
            air_temperature_k=293.15,
            outside_temperature_k=283.15,
            vapour_pressure_air_pa=2500.0,
            wind_speed_m_s=2.0,
            floor_area_m2=100.0,
            dt_s=300.0,
        )

        self.assertGreater(output.vapour_removed_kg_m2_s, 0.0)
        self.assertAlmostEqual(output.surface_temperature_k, 283.15)
        self.assertGreater(output.heat_exchange_coefficient_w_m2_k, 0.0)

    def test_disabled_condensation_surface_updates_temperature_without_sink(self):
        surface = CondensationSurface(enabled=False, air_temperature_weight=0.5, time_constant_s=600.0)

        output = surface.step(
            surface_temperature_k=283.15,
            air_temperature_k=293.15,
            outside_temperature_k=283.15,
            vapour_pressure_air_pa=2500.0,
            wind_speed_m_s=0.0,
            floor_area_m2=100.0,
            dt_s=300.0,
        )

        self.assertEqual(output.vapour_removed_kg_m2_s, 0.0)
        self.assertGreater(output.surface_temperature_k, 283.15)

    def test_co2_sources_provide_capacity_and_contaminant_accounting(self):
        tank = CO2Tank(capacity_mg_m2_s=20.0, purity=0.99)
        flue = FlueGasCO2Source(co2_yield_mg_j=0.05, max_fuel_power_w_m2=100.0, contaminant_fraction=0.1)

        tank_output = tank.dose(0.5)
        flue_output = flue.dose(1.0)

        self.assertAlmostEqual(tank_output.co2_flow_mg_m2_s, 9.9)
        self.assertAlmostEqual(tank_output.contaminant_flow_mg_m2_s, 0.1)
        self.assertGreater(flue_output.co2_flow_mg_m2_s, 0.0)
        self.assertEqual(flue_output.fuel_power_w_m2, 100.0)

    def test_co2_dosing_memory_boosts_and_decays_pulses(self):
        memory = CO2DosingMemory(pulse_gain=0.5, time_constant_s=300.0)

        on = memory.step(control=1.0, memory_control=0.0, dt_s=300.0)
        off = memory.step(control=0.0, memory_control=on.memory_control, dt_s=300.0)

        self.assertGreater(on.effective_control, 1.0)
        self.assertGreater(off.effective_control, 0.0)
        self.assertLess(off.memory_control, on.memory_control)

        with self.assertRaises(ValueError):
            CO2DosingMemory(time_constant_s=0.0)

    def test_co2_local_mixing_reports_sensor_enrichment(self):
        mixing = CO2LocalMixing(
            local_volume_fraction=0.25,
            exchange_rate_s=1.0 / 600.0,
            injection_capture_fraction=0.5,
            sensor_global_weight=0.2,
        )

        output = mixing.step(
            global_co2_mg_m3=800.0,
            local_co2_mg_m3=800.0,
            co2_injection_mg_m2_s=20.0,
            co2_capacity_m=4.0,
            dt_s=60.0,
        )

        self.assertGreater(output.local_co2_mg_m3, 800.0)
        self.assertGreater(output.sensor_co2_mg_m3, 800.0)
        self.assertGreater(output.local_injection_gain_mg_m3_s, 0.0)

    def test_co2_local_mixing_defaults_follow_global_concentration(self):
        mixing = CO2LocalMixing()

        output = mixing.step(
            global_co2_mg_m3=850.0,
            local_co2_mg_m3=None,
            co2_injection_mg_m2_s=50.0,
            co2_capacity_m=4.0,
            dt_s=60.0,
        )

        self.assertAlmostEqual(output.local_co2_mg_m3, 850.0)
        self.assertAlmostEqual(output.sensor_co2_mg_m3, 850.0)
        self.assertAlmostEqual(output.local_injection_gain_mg_m3_s, 0.0)

    def test_co2_local_mixing_rejects_invalid_parameters(self):
        with self.assertRaises(ValueError):
            CO2LocalMixing(local_volume_fraction=0.0)

        with self.assertRaises(ValueError):
            CO2LocalMixing(exchange_rate_s=-1.0)

        with self.assertRaises(ValueError):
            CO2LocalMixing(injection_capture_fraction=1.1)

        with self.assertRaises(ValueError):
            CO2LocalMixing(sensor_global_weight=-0.1)

    def test_irrigation_line_generates_dose_with_solution_metadata(self):
        solution = FertigationSolution(ec_ds_m=2.5, ph=5.8, nutrient_concentration_mg_l={"N": 150.0})
        drippers = DripperLine(emitter_flow_l_h=2.0, emitters_per_m2=4.0, uniformity=0.9)

        output = drippers.irrigate(duration_s=300.0, control=0.5, solution=solution, drain_target_fraction=0.2)

        self.assertAlmostEqual(output.water_kg_m2, 0.3)
        self.assertEqual(output.solution.ec_ds_m, 2.5)
        self.assertEqual(output.drain_target_fraction, 0.2)


if __name__ == "__main__":
    unittest.main()


class DehumidifierEnergyClosureTest(unittest.TestCase):
    """A dehumidifier's latent heat must reach the air, not vanish.

    Water condensing on a coil inside the greenhouse releases its latent heat there; only the
    water mass drains away. The model computed `latent_power_w_m2`, surfaced it as a flux, and
    no balance ever read it -- 24.5 W/m2 deleted at full control on the one shipped project
    with a non-zero capacity. `sensible_heat_fraction` is the share of the unit's TOTAL heat
    rejection that stays indoors, so it applies to electric + latent.
    """

    def test_air_receives_the_latent_heat_as_well_as_the_electric_input(self):
        from greenflux.equipment.humidity import Dehumidifier

        unit = Dehumidifier(
            capacity_kg_m2_s=1.0e-5,
            electric_power_w_per_kg_s=1.2e6,
            sensible_heat_fraction=1.0,
            latent_heat_j_kg=2.45e6,
        )

        result = unit.output(control=1.0)

        expected = result.electric_power_w_m2 + result.latent_power_w_m2
        self.assertAlmostEqual(result.sensible_heat_w_m2, expected)
        self.assertGreater(result.latent_power_w_m2, result.electric_power_w_m2)

    def test_the_fraction_splits_total_rejection_not_just_the_electric_input(self):
        from greenflux.equipment.humidity import Dehumidifier

        unit = Dehumidifier(
            capacity_kg_m2_s=1.0e-5,
            electric_power_w_per_kg_s=1.2e6,
            sensible_heat_fraction=0.65,
            latent_heat_j_kg=2.45e6,
        )

        result = unit.output(control=1.0)

        total = result.electric_power_w_m2 + result.latent_power_w_m2
        self.assertAlmostEqual(result.sensible_heat_w_m2, 0.65 * total)
