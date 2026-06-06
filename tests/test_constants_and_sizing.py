import unittest

from greenflux.constants import (
    CO2_PPM_TO_MG_M3,
    KELVIN_OFFSET_C,
    co2_mg_m3_to_ppm,
    co2_ppm_to_mg_m3,
    celsius_to_kelvin,
    kelvin_to_celsius,
)
from greenflux.equipment.sizing import FloorAreaSizingBasis, capacity_per_floor_area, total_capacity_from_floor_area


class ConstantsAndSizingTest(unittest.TestCase):
    def test_temperature_and_co2_conversions_are_reversible(self):
        self.assertAlmostEqual(celsius_to_kelvin(0.0), KELVIN_OFFSET_C)
        self.assertAlmostEqual(kelvin_to_celsius(KELVIN_OFFSET_C + 21.5), 21.5)
        self.assertAlmostEqual(co2_ppm_to_mg_m3(400.0), 400.0 * CO2_PPM_TO_MG_M3)
        self.assertAlmostEqual(co2_mg_m3_to_ppm(co2_ppm_to_mg_m3(850.0)), 850.0)

    def test_floor_area_sizing_basis_converts_capacities(self):
        basis = FloorAreaSizingBasis(floor_area_m2=144.0)

        self.assertAlmostEqual(basis.per_area(720.0), 5.0)
        self.assertAlmostEqual(basis.total(5.0), 720.0)
        self.assertAlmostEqual(capacity_per_floor_area(1.44e-3, 144.0), 1.0e-5)
        self.assertAlmostEqual(total_capacity_from_floor_area(1.0e-5, 144.0), 1.44e-3)

    def test_sizing_rejects_invalid_values(self):
        with self.assertRaises(ValueError):
            FloorAreaSizingBasis(floor_area_m2=0.0)
        with self.assertRaises(ValueError):
            capacity_per_floor_area(-1.0, 144.0)
        with self.assertRaises(ValueError):
            total_capacity_from_floor_area(1.0, -144.0)


if __name__ == "__main__":
    unittest.main()
