"""Tests for named calibration-profile selection on project runs.

Covers three behaviours of the ``--calibration-profile`` seam added for the
``measured_replay_ivp`` profile:

1. Resolution: the ``measured_replay_ivp`` profile resolves for both the HPS and
   LED committed project files and carries the IVP-fit parameter values.
2. Load-bearing: applying ``measured_replay_ivp`` instead of the
   ``measured_replay`` default changes an applied control value (roof_opening via
   ``ventilation_opening_scale``), proving the flag is not inert.
3. Unknown name: an explicitly-requested absent profile name raises a clear
   error naming the requested profile and listing the available names.
"""

import json
import unittest
from datetime import datetime
from pathlib import Path

from greenflux.io.calibration_data import CalibrationClimateRecord
from greenflux.projects.builder import (
    GreenhouseUnitWeatherControls,
    _resolve_calibration_profile,
    greenhouse_unit_weather_input_schedule,
    initial_greenhouse_unit_state,
)
from greenflux.projects.store import load_project
from greenflux.weather import WeatherDataset, WeatherRecord

_HPS_PROJECT = "projects/greenlight_hps_bleiswijk/project.json"
_LED_PROJECT = "projects/greenlight_led_bleiswijk/project.json"
_HPS_ARTIFACT = "outputs/calibration/ivp_params_hps.json"
_LED_ARTIFACT = "outputs/calibration/ivp_params_led.json"


def _artifact_parameters(path: str) -> dict:
    return json.loads(Path(path).read_text())["parameters"]


def _measured_record() -> CalibrationClimateRecord:
    """A measured-control record where the differing multiplier moves roof_opening."""

    return CalibrationClimateRecord(
        time_s=0.0,
        timestamp=datetime(2009, 10, 19, 15, 15),
        source="greenlight:test",
        outside_temperature_c=10.0,
        outside_relative_humidity_percent=60.0,
        global_radiation_w_m2=100.0,
        wind_speed_m_s=3.0,
        indoor_temperature_c=22.0,
        indoor_relative_humidity_percent=70.0,
        indoor_co2_ppm=650.0,
        lighting_percent=50.0,
        energy_screen_percent=20.0,
        blackout_screen_percent=0.0,
        vent_lee_percent=40.0,
        vent_wind_percent=40.0,
        pipe_grow_temperature_c=35.0,
        pipe_low_temperature_c=45.0,
        co2_injection=1.0,
    )


def _roof_opening_for_profile(project, profile_name: str) -> float:
    """Run the applied-controls seam once and return the resulting roof_opening."""

    dataset = WeatherDataset(
        records=(
            WeatherRecord(
                time_s=0.0,
                timestamp=None,
                source="measured",
                temperature_c=5.0,
                relative_humidity_percent=80.0,
            ),
        )
    )
    measured = _measured_record()
    schedule = greenhouse_unit_weather_input_schedule(
        dataset,
        controls=GreenhouseUnitWeatherControls(roof_opening=0.0),
        project=project,
        measured_controls=type(
            "Controls", (), {"record_at": lambda _self, _time_s: measured}
        )(),
        calibration_profile=project.calibration_profile(profile_name),
    )
    inputs = schedule(0.0, initial_greenhouse_unit_state(project))
    return inputs.roof_opening


class CalibrationProfileResolutionTest(unittest.TestCase):
    def test_measured_replay_ivp_resolves_for_hps(self):
        project = load_project(_HPS_PROJECT)
        params = _artifact_parameters(_HPS_ARTIFACT)
        profile = project.calibration_profile("measured_replay_ivp")
        self.assertEqual(profile.name, "measured_replay_ivp")
        self.assertAlmostEqual(
            profile.effective_envelope_u_w_m2_k,
            params["effective_envelope_u_w_m2_k"],
            places=12,
        )
        self.assertIs(profile.dynamic_condensation_enabled, True)
        self.assertEqual(profile.dynamic_condensation_enabled, params["dynamic_condensation_enabled"])
        self.assertAlmostEqual(
            profile.co2_injection_duty_factor,
            params["co2_injection_duty_factor"],
            places=12,
        )

    def test_measured_replay_ivp_resolves_for_led(self):
        project = load_project(_LED_PROJECT)
        params = _artifact_parameters(_LED_ARTIFACT)
        profile = project.calibration_profile("measured_replay_ivp")
        self.assertEqual(profile.name, "measured_replay_ivp")
        self.assertAlmostEqual(
            profile.effective_envelope_u_w_m2_k,
            params["effective_envelope_u_w_m2_k"],
            places=12,
        )
        self.assertIs(profile.dynamic_condensation_enabled, False)
        self.assertEqual(profile.dynamic_condensation_enabled, params["dynamic_condensation_enabled"])
        self.assertAlmostEqual(
            profile.co2_injection_duty_factor,
            params["co2_injection_duty_factor"],
            places=12,
        )


class CalibrationProfileLoadBearingTest(unittest.TestCase):
    def test_selecting_ivp_profile_changes_applied_roof_opening_hps(self):
        project = load_project(_HPS_PROJECT)
        default_roof = _roof_opening_for_profile(project, "measured_replay")
        ivp_roof = _roof_opening_for_profile(project, "measured_replay_ivp")
        # ventilation_opening_scale differs between the profiles, so the applied
        # roof_opening must differ -- proving the selection is load-bearing.
        self.assertGreater(default_roof, 0.0)
        self.assertGreater(ivp_roof, 0.0)
        self.assertNotAlmostEqual(default_roof, ivp_roof, places=6)

    def test_selecting_ivp_profile_changes_applied_roof_opening_led(self):
        project = load_project(_LED_PROJECT)
        default_roof = _roof_opening_for_profile(project, "measured_replay")
        ivp_roof = _roof_opening_for_profile(project, "measured_replay_ivp")
        self.assertGreater(default_roof, 0.0)
        self.assertGreater(ivp_roof, 0.0)
        self.assertNotAlmostEqual(default_roof, ivp_roof, places=6)


class CalibrationProfileUnknownNameTest(unittest.TestCase):
    def test_resolver_raises_keyerror_on_absent_name(self):
        project = load_project(_HPS_PROJECT)
        with self.assertRaises(KeyError):
            project.calibration_profile("does_not_exist")

    def test_builder_resolution_raises_valueerror_listing_available(self):
        project = load_project(_HPS_PROJECT)
        with self.assertRaises(ValueError) as ctx:
            _resolve_calibration_profile(project, "does_not_exist")
        message = str(ctx.exception)
        self.assertIn("does_not_exist", message)
        self.assertIn("measured_replay", message)
        self.assertIn("measured_replay_ivp", message)

    def test_default_name_stays_lenient(self):
        # The default name preserves the lenient missing->None fallback; for the
        # real project files it resolves to the existing measured_replay profile.
        project = load_project(_HPS_PROJECT)
        profile = _resolve_calibration_profile(project, "measured_replay")
        self.assertIsNotNone(profile)
        self.assertEqual(profile.name, "measured_replay")


if __name__ == "__main__":
    unittest.main()
