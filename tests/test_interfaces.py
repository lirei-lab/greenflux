import unittest

from greenflux.interfaces import (
    CO2Port,
    HeatPort,
    ThermalPort,
    VapourPort,
    co2_connection_residual,
    heat_connection_residual,
    heat_port_to_thermal_port,
    thermal_port_to_heat_ports,
    vapour_connection_residual,
)


class InterfacesTest(unittest.TestCase):
    def test_connection_residuals_for_ports(self):
        heat = heat_connection_residual(HeatPort(300.0, 10.0), HeatPort(300.0, -10.0))
        vapour = vapour_connection_residual(VapourPort(2000.0, 0.1), VapourPort(2000.0, -0.1))
        co2 = co2_connection_residual(CO2Port(800.0, 2.0), CO2Port(800.0, -2.0))

        self.assertEqual(heat.potential_delta, 0.0)
        self.assertEqual(heat.flow_balance, 0.0)
        self.assertEqual(vapour.potential_delta, 0.0)
        self.assertEqual(vapour.flow_balance, 0.0)
        self.assertEqual(co2.potential_delta, 0.0)
        self.assertEqual(co2.flow_balance, 0.0)

    def test_heat_and_thermal_port_converters(self):
        thermal = heat_port_to_thermal_port(HeatPort(300.0, 100.0), area_m2=10.0)
        self.assertEqual(thermal.temperatures_k, (300.0,))
        self.assertEqual(thermal.heat_fluxes_w_m2, (-10.0,))

        ports = thermal_port_to_heat_ports(ThermalPort((300.0, 310.0), (-10.0, -20.0)), area_m2=10.0)
        self.assertEqual(tuple(port.temperature_k for port in ports.ports), (300.0, 310.0))
        self.assertEqual(tuple(port.heat_flow_w for port in ports.ports), (50.0, 100.0))

    def test_thermal_port_rejects_mismatched_lengths(self):
        with self.assertRaises(ValueError):
            ThermalPort((300.0,), (1.0, 2.0))


if __name__ == "__main__":
    unittest.main()
