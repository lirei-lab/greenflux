import unittest

from greenflux.rootzone import RootZoneParameters, RootZoneState, SubstrateWaterBalance


class RootZoneTest(unittest.TestCase):
    def test_substrate_water_balance_updates_water_drainage_and_stress(self):
        model = SubstrateWaterBalance(RootZoneParameters(capacity_kg_m2=10.0, readily_available_fraction=0.5))

        step = model.step(RootZoneState(4.0), irrigation_kg_m2=7.0, transpiration_kg_m2=1.0)

        self.assertEqual(step.state.water_kg_m2, 9.5)
        self.assertEqual(step.drainage_kg_m2, 0.5)
        self.assertEqual(step.water_stress, 1.0)

    def test_substrate_water_balance_reports_water_stress(self):
        model = SubstrateWaterBalance(RootZoneParameters(capacity_kg_m2=10.0, readily_available_fraction=0.5))

        step = model.step(RootZoneState(2.5), irrigation_kg_m2=0.0, transpiration_kg_m2=0.5)

        self.assertAlmostEqual(step.water_stress, 0.4)

    def test_rootzone_rejects_invalid_inputs(self):
        with self.assertRaises(ValueError):
            RootZoneParameters(capacity_kg_m2=0.0)

        model = SubstrateWaterBalance(RootZoneParameters(capacity_kg_m2=10.0))
        with self.assertRaises(ValueError):
            model.step(RootZoneState(5.0), irrigation_kg_m2=-1.0, transpiration_kg_m2=0.0)


if __name__ == "__main__":
    unittest.main()
