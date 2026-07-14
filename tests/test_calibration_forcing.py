import unittest

from greenflux.constants import celsius_to_kelvin
from greenflux.flows.mass_transfer import (
    cover_condensation_vapour_sink_kg_m2_s,
    vapour_condensation_flow,
)


class CoverCondensationSinkTest(unittest.TestCase):
    def _sink(self, **overrides):
        base = dict(
            floor_area_m2=144.0,
            air_temperature_k=celsius_to_kelvin(20.0),
            vapour_pressure_air_pa=1800.0,
            outside_temperature_c=5.0,
            wind_speed_m_s=3.0,
            multiplier=1.0,
        )
        base.update(overrides)
        return cover_condensation_vapour_sink_kg_m2_s(**base)

    def test_zero_or_negative_multiplier_is_no_sink(self):
        self.assertEqual(self._sink(multiplier=0.0), 0.0)
        self.assertEqual(self._sink(multiplier=-1.0), 0.0)

    def test_matches_manual_computation(self):
        # cover_temp = 0.65*5 + 0.35*20 = 10.25 C ; hxc = 2.8 + 1.2*3 = 6.4
        from greenflux.equations.psychrometrics import saturated_vapour_pressure

        surface = saturated_vapour_pressure(10.25)
        flow = vapour_condensation_flow(
            floor_area_m2=144.0,
            vapour_pressure_air_pa=1800.0,
            vapour_pressure_surface_pa=surface,
            heat_exchange_coefficient_w_m2_k=6.4,
        )
        expected = 0.5 * flow / 144.0
        self.assertAlmostEqual(self._sink(multiplier=0.5), expected)

    def test_scales_linearly_with_multiplier(self):
        self.assertAlmostEqual(self._sink(multiplier=0.32), 2.0 * self._sink(multiplier=0.16))

    def test_no_sink_when_air_drier_than_cover(self):
        self.assertEqual(self._sink(vapour_pressure_air_pa=1.0), 0.0)


class BuilderCondensationParityTest(unittest.TestCase):
    def test_apply_measured_controls_includes_condensation_sink(self):
        from pathlib import Path

        from greenflux.constants import celsius_to_kelvin
        from greenflux.crop import StagedTomatoCropModel
        from greenflux.io.calibration_data import load_greenlight_raw_records
        from greenflux.projects.builder import (
            GreenhouseUnitWeatherControls,
            _apply_measured_controls,
        )
        from greenflux.projects.store import load_project
        from greenflux.systems.greenhouse_unit import (
            GreenhouseUnitInputs,
            GreenhouseUnitState,
        )

        if not Path("data/raw/greenlight_led_hps").exists():
            self.skipTest("dataset not present")

        project = load_project("projects/greenlight_hps_bleiswijk/project.json")
        profile = project.calibration_profile("measured_replay")
        records = load_greenlight_raw_records(
            "data/raw/greenlight_led_hps", installation="HPS", limit=5
        )
        record = records[1]
        state = GreenhouseUnitState(
            air_temperature_k=celsius_to_kelvin(20.0),
            vapour_pressure_pa=1800.0,
            co2_mg_m3=700.0,
            crop=StagedTomatoCropModel().initial_state(),
        )
        base = GreenhouseUnitInputs(
            outside_temperature_k=celsius_to_kelvin(record.outside_temperature_c),
            outside_relative_humidity_percent=record.outside_relative_humidity_percent,
        )

        expected = cover_condensation_vapour_sink_kg_m2_s(
            floor_area_m2=project.geometry.floor_area_m2,
            air_temperature_k=state.air_temperature_k,
            vapour_pressure_air_pa=state.vapour_pressure_pa,
            outside_temperature_c=record.outside_temperature_c,
            wind_speed_m_s=record.wind_speed_m_s or 0.0,
            multiplier=profile.condensation_multiplier,
        )
        self.assertGreater(expected, 0.0)  # measured_replay multiplier is ~0.16

        inputs = _apply_measured_controls(
            project,
            base,
            record,
            state,
            controls=GreenhouseUnitWeatherControls(),
            calibration_profile=profile,
        )
        self.assertAlmostEqual(inputs.vapour_sink_kg_m2_s, expected)


class SharedCalibrationTransformTest(unittest.TestCase):
    def test_builder_and_shared_helper_agree(self):
        # The builder's profile wrapper must delegate to the shared helper, so both
        # produce byte-identical calibrated projects (guards against re-divergence).
        from greenflux.projects.builder import (
            _apply_profile_to_project,
            apply_greenlight_calibration_to_project,
        )
        from greenflux.projects.store import load_project

        project = load_project("projects/greenlight_hps_bleiswijk/project.json")
        profile = project.calibration_profile("measured_replay_physical")
        via_wrapper = _apply_profile_to_project(project, profile)
        via_helper = apply_greenlight_calibration_to_project(
            project,
            **{
                n: getattr(profile, n)
                for n in (
                    "effective_envelope_u_w_m2_k",
                    "vent_area_multiplier",
                    "vent_discharge_coefficient",
                    "vent_flow_resistance_coefficient",
                    "wind_pressure_coefficient",
                    "co2_capacity_multiplier",
                    "co2_ventilation_loss_multiplier",
                    "co2_local_volume_fraction",
                    "co2_local_exchange_rate_s",
                    "co2_local_injection_capture_fraction",
                    "co2_sensor_global_weight",
                    "dynamic_condensation_enabled",
                    "cover_condensation_area_fraction",
                    "cover_condensation_air_temperature_weight",
                    "cover_condensation_time_constant_s",
                    "cover_condensation_heat_exchange_base_w_m2_k",
                    "cover_condensation_wind_heat_exchange_gain_w_m2_k_per_m_s",
                )
            },
        )
        self.assertEqual(via_wrapper.envelope, via_helper.envelope)
        self.assertEqual(via_wrapper.equipment.ventilation, via_helper.equipment.ventilation)
        self.assertEqual(via_wrapper.equipment.co2_mixing, via_helper.equipment.co2_mixing)
        # Profile has no humidity capacities -> left as the project defines them.
        self.assertEqual(via_wrapper.equipment.humidity, project.equipment.humidity)
        # The vent area multiplier really scaled the roof ratio.
        self.assertNotEqual(
            via_wrapper.equipment.ventilation.roof_to_floor_area_ratio,
            project.equipment.ventilation.roof_to_floor_area_ratio,
        )


if __name__ == "__main__":
    unittest.main()
