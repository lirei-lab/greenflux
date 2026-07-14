import unittest

from greenflux.constants import celsius_to_kelvin
from greenflux.control import ConstantSetpoint, HeatingActuator, PIControllerParameters
from greenflux.crop import StagedTomatoCropModel
from greenflux.projects.runs import (
    forward_result_to_simulation_result,
    resource_statistics_from_forward_ledger,
)
from greenflux.simulators.forward import ForwardConsumptionLedger, simulate_forward
from greenflux.systems.greenhouse_unit import (
    GreenhouseUnit,
    GreenhouseUnitInputs,
    GreenhouseUnitState,
)


def _sched(time_s, state):
    return GreenhouseUnitInputs(
        outside_temperature_k=celsius_to_kelvin(5.0),
        outside_relative_humidity_percent=80.0,
    )


class ForwardResultAdapterTest(unittest.TestCase):
    def test_adapter_recovers_fluxes(self):
        unit = GreenhouseUnit()
        state0 = GreenhouseUnitState(
            air_temperature_k=celsius_to_kelvin(12.0),
            vapour_pressure_pa=1200.0,
            co2_mg_m3=700.0,
            crop=StagedTomatoCropModel().initial_state(),
        )
        forward = simulate_forward(
            unit,
            input_schedule=_sched,
            setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(19.0)),
            heating_actuator=HeatingActuator(
                rated_capacity_w_m2=300.0,
                controller=PIControllerParameters(
                    proportional_gain=80.0, integral_gain=0.2, output_max=300.0
                ),
            ),
            initial_state=state0,
            start_s=0.0,
            stop_s=1800.0,
            dt_s=300.0,
            solver="fixed",
        )
        result = forward_result_to_simulation_result(unit, forward)
        self.assertEqual(len(result.records), len(forward.records))
        self.assertIsNone(result.records[0].step)
        self.assertIsNotNone(result.records[1].step)
        self.assertIsNotNone(result.records[1].step.fluxes)
        self.assertEqual(
            [r.state.air_temperature_k for r in result.records],
            [r.state.air_temperature_k for r in forward.records],
        )

    def test_resource_statistics_from_ledger(self):
        ledger = ForwardConsumptionLedger(
            heat_delivered_kwh_m2=2.0,
            fuel_gas_kwh_m2=2.2,
            heating_hours_at_capacity=0.0,
            fan_electricity_kwh_m2=0.1,
            ventilation_open_hours=1.0,
            ventilation_hours_at_capacity=0.0,
            co2_dosed_kg_m2=0.03,
            co2_source_fuel_kwh_m2=0.0,
            co2_dosing_hours=5.0,
        )
        stats = resource_statistics_from_forward_ledger(
            ledger, record_count=289, duration_days=1.0
        )
        self.assertEqual(stats.heat_kwh_m2, 2.0)
        self.assertEqual(stats.electricity_total_kwh_m2, 0.1)
        self.assertEqual(stats.co2_kg_m2, 0.03)
        self.assertAlmostEqual(stats.heat_daily_kwh_m2, 2.0)


if __name__ == "__main__":
    unittest.main()
