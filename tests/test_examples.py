import importlib.util
import unittest
from pathlib import Path

import pytest

from greenflux.systems.examples import (
    load_example_tables,
    run_global_system_1,
    run_global_system_2,
    run_greenhouse_1,
    run_greenhouse_2,
)

_GREENLIGHT_DATA_ROOT = Path("data/raw/greenlight_led_hps")


class ExamplesTest(unittest.TestCase):
    def test_modelica_resource_tables_load(self):
        weather, setpoints, screen_usable = load_example_tables()

        self.assertEqual(weather.width, 10)
        self.assertEqual(setpoints.width, 3)
        self.assertEqual(screen_usable.width, 2)
        self.assertGreater(len(weather.rows), 8000)

    def test_greenhouse_examples_are_coherent(self):
        for result in (run_greenhouse_1(), run_greenhouse_2()):
            self.assertEqual(result.validation_issues, ())
            self.assertGreater(result.heating_kwh_m2, 80)
            self.assertLess(result.heating_kwh_m2, 180)
            self.assertGreater(result.lighting_kwh_m2, 200)
            self.assertLess(result.lighting_kwh_m2, 300)
            self.assertGreater(result.peak_heating_w_m2, 50)
            self.assertLess(result.peak_heating_w_m2, 200)
            self.assertEqual(len(result.heating_power_w_m2), len(result.interval_duration_s))

    def test_global_examples_are_coherent(self):
        for result in (run_global_system_1(), run_global_system_2()):
            self.assertEqual(result.validation_issues, ())
            self.assertEqual(result.greenhouse.validation_issues, ())
            self.assertGreaterEqual(result.gas_chp_kwh, 0)
            self.assertGreaterEqual(result.electric_buy_kwh, 0)
            self.assertGreaterEqual(result.electric_sell_kwh, 0)
            supplied = result.thermal_chp_kwh + result.thermal_hp_kwh + result.auxiliary_thermal_kwh
            self.assertAlmostEqual(supplied, result.greenhouse.heating_kwh, delta=1.0)


class AuditOutOfSampleDeltaKeysTest(unittest.TestCase):
    @pytest.mark.xfail(
        reason="needle_reduction/ringing_reduction keys land with the IVP arm in Plan 05-04",
        strict=True,
    )
    def test_audit_payload_exposes_fixed_vs_ivp_delta_keys(self):
        if importlib.util.find_spec("scipy") is None:
            self.skipTest("scipy is required for the IVP audit arm")
        if not (_GREENLIGHT_DATA_ROOT / "Raw data").is_dir():
            self.skipTest("GreenLight measured dataset is not present")

        import examples.audit_calibration_out_of_sample as audit

        payload: dict[str, dict[str, object]] = {}
        for installation in ("HPS", "LED"):
            block = audit._run_installation(
                installation,
                data_root=_GREENLIGHT_DATA_ROOT,
                project_path=Path(f"projects/greenlight_{installation.lower()}_bleiswijk/project.json"),
                alt_parameters=None,
                period_days=1.0,
                stride_days=8.0,
                max_periods=2,
                canopy_node=False,
            )
            payload[installation] = block

        # NOTE: the assertion target MUST be the not-yet-existing fixed-vs-IVP delta keys
        # so this strict xfail stays a genuine XFAIL (not XPASS) until Plan 05-04 adds the
        # IVP audit arm and emits needle_reduction/ringing_reduction.
        for inst in ("HPS", "LED"):
            self.assertIn("needle_reduction", payload[inst])
            self.assertIn("ringing_reduction", payload[inst])


if __name__ == "__main__":
    unittest.main()
