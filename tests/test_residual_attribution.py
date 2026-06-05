import unittest
from dataclasses import replace

from greenflux.analysis.residual_attribution import attribute_greenhouse_unit_residual
from greenflux.components.air import GreenhouseAirParameters
from greenflux.crop import StagedTomatoCropModel
from greenflux.systems.greenhouse_unit import (
    GreenhouseUnit,
    GreenhouseUnitInputs,
    GreenhouseUnitParameters,
    GreenhouseUnitState,
)


class ResidualAttributionTest(unittest.TestCase):
    def test_attribute_greenhouse_unit_residual_converts_state_errors_to_hidden_fluxes(self):
        parameters = GreenhouseUnitParameters(floor_area_m2=100.0, height_m=4.0)
        unit = GreenhouseUnit(parameters)
        state = GreenhouseUnitState(
            air_temperature_k=293.15,
            vapour_pressure_pa=1800.0,
            co2_mg_m3=900.0,
            crop=StagedTomatoCropModel().initial_state(),
        )
        step = unit.step(
            state,
            GreenhouseUnitInputs(
                outside_temperature_k=291.15,
                outside_relative_humidity_percent=70.0,
                outside_co2_mg_m3=700.0,
                global_radiation_w_m2=100.0,
                wind_speed_m_s=1.0,
                roof_opening=0.05,
            ),
            dt_s=60.0,
        )
        observed = replace(
            step.state,
            air_temperature_k=step.state.air_temperature_k + 1.0,
            vapour_pressure_pa=step.state.vapour_pressure_pa + 100.0,
            co2_mg_m3=step.state.co2_mg_m3 + 20.0,
        )

        residual = attribute_greenhouse_unit_residual(state, observed, step, parameters, dt_s=60.0)

        air_capacity = GreenhouseAirParameters(floor_area_m2=100.0, height_m=4.0).heat_capacity_j_k
        self.assertAlmostEqual(residual.temperature_error_k, 1.0)
        self.assertAlmostEqual(residual.inferred_heat_correction_w_m2, air_capacity / 60.0 / 100.0)
        self.assertAlmostEqual(residual.vapour_pressure_error_pa, 100.0)
        self.assertAlmostEqual(residual.inferred_vapour_source_kg_m2_s, 100.0 / 60.0 / parameters.vapour_capacity_pa_s_kg)
        self.assertEqual(residual.inferred_vapour_sink_kg_m2_s, 0.0)
        self.assertAlmostEqual(residual.co2_error_mg_m3, 20.0)
        self.assertAlmostEqual(residual.inferred_co2_source_mg_m2_s, 20.0 * parameters.co2_capacity_m / 60.0)
        self.assertEqual(residual.inferred_co2_sink_mg_m2_s, 0.0)

    def test_attribute_greenhouse_unit_residual_exposes_missing_sinks(self):
        parameters = GreenhouseUnitParameters(floor_area_m2=100.0, height_m=4.0)
        unit = GreenhouseUnit(parameters)
        state = GreenhouseUnitState(
            air_temperature_k=293.15,
            vapour_pressure_pa=1800.0,
            co2_mg_m3=900.0,
            crop=StagedTomatoCropModel().initial_state(),
        )
        step = unit.step(
            state,
            GreenhouseUnitInputs(outside_temperature_k=293.15, outside_relative_humidity_percent=70.0),
            dt_s=60.0,
        )
        observed = replace(
            step.state,
            vapour_pressure_pa=step.state.vapour_pressure_pa - 80.0,
            co2_mg_m3=step.state.co2_mg_m3 - 10.0,
        )

        residual = attribute_greenhouse_unit_residual(state, observed, step, parameters, dt_s=60.0)

        self.assertLess(residual.inferred_vapour_source_kg_m2_s, 0.0)
        self.assertAlmostEqual(residual.inferred_vapour_sink_kg_m2_s, -residual.inferred_vapour_source_kg_m2_s)
        self.assertLess(residual.inferred_co2_source_mg_m2_s, 0.0)
        self.assertAlmostEqual(residual.inferred_co2_sink_mg_m2_s, -residual.inferred_co2_source_mg_m2_s)

    def test_attribute_greenhouse_unit_residual_rejects_non_positive_dt(self):
        parameters = GreenhouseUnitParameters(floor_area_m2=100.0, height_m=4.0)
        state = GreenhouseUnitState(
            air_temperature_k=293.15,
            vapour_pressure_pa=1800.0,
            co2_mg_m3=900.0,
            crop=StagedTomatoCropModel().initial_state(),
        )
        step = GreenhouseUnit(parameters).step(
            state,
            GreenhouseUnitInputs(outside_temperature_k=293.15, outside_relative_humidity_percent=70.0),
            dt_s=60.0,
        )

        with self.assertRaises(ValueError):
            attribute_greenhouse_unit_residual(state, step.state, step, parameters, dt_s=0.0)


if __name__ == "__main__":
    unittest.main()
