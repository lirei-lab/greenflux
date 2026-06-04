import unittest

from greenflux.crop import StagedTomatoCropModel
from greenflux.equipment import EnvelopeAssembly, EnvelopeBoundary, RoofVent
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


if __name__ == "__main__":
    unittest.main()
