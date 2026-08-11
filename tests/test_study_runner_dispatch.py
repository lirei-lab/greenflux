import unittest
from unittest import mock

from greenflux.studies.runners import run_study
from greenflux.studies.schema import StudyDefinition


def _mpc_params(**over):
    """A minimal but VALID stochastic_mpc parameter bag.

    The dispatch tests below run the real ``run_stochastic_mpc_study``, which parses and
    validates this before it touches any data — so it has to be genuinely well-formed.
    """

    base = dict(
        horizon_days=14, regime_length_days=7, calibration_window_days=7.0,
        base_temperature_c=10.0, boiler_efficiency=0.9, rated_heat_w_m2=300.0,
        calibration_dt_s=900.0, calibration_setpoints_c=[18.0], calibration_light_w_m2=[0.0],
        min_temperature_c=16.0, max_temperature_c=24.0, max_light_w_m2=120.0,
        light_w_to_mol_m2_day=0.2, max_co2_ppm=0.0, electricity_price_per_kwh=0.05,
        co2_price_per_kg=0.08, spot_price_per_kg=95.0, light_kwh_per_w=0.024,
        co2_kg_per_ppm=1e-4, cdd_required=100.0, n_scenarios=4,
        temperature_season_sigma_c=2.0, temperature_ar1_rho=0.7, solar_season_sigma=0.3,
        gas_price_mean=0.06, gas_price_sigma_log=0.3, seed=7,
        contracts=[{"quantity_kg_m2": 0.1, "due_day": 14, "price_per_kg": 80.0,
                    "shortfall_penalty_per_kg": 95.0}],
    )
    base.update(over)
    return base


class DispatchTest(unittest.TestCase):
    def _study(self, study_type, params=None):
        return StudyDefinition(
            study_id="s", name="n", project_id="greenlight_led_bleiswijk",
            type=study_type, params={} if params is None else params,
        )

    def test_dispatches_planning(self):
        with mock.patch("greenflux.studies.runners._resolve_project", return_value="PROJ"), \
             mock.patch("greenflux.studies.runners.run_planning_study", return_value={"ok": "plan"}) as plan, \
             mock.patch("greenflux.studies.runners.run_anomaly_study") as anom:
            record = run_study(self._study("stochastic_planning"),
                               projects_root="projects", data_root="data/raw")
        plan.assert_called_once()
        anom.assert_not_called()
        self.assertEqual(record["result"]["ok"], "plan")
        self.assertEqual(record["provenance"]["kind"], "study")
        self.assertEqual(record["provenance"]["run_id"], "s")

    def test_dispatches_anomaly(self):
        with mock.patch("greenflux.studies.runners._resolve_project", return_value="PROJ"), \
             mock.patch("greenflux.studies.runners.run_anomaly_study", return_value={"ok": "anom"}) as anom, \
             mock.patch("greenflux.studies.runners.run_planning_study") as plan:
            record = run_study(self._study("anomaly_detection"),
                               projects_root="projects", data_root="data/raw")
        anom.assert_called_once()
        plan.assert_not_called()
        self.assertEqual(record["result"]["ok"], "anom")
        self.assertEqual(record["provenance"]["kind"], "study")

    def test_dispatches_stochastic_mpc(self):
        with mock.patch("greenflux.studies.runners._resolve_project", return_value="PROJ"), \
             mock.patch("greenflux.studies.runners.run_stochastic_mpc_study", return_value={"ok": "mpc"}) as mpc:
            record = run_study(self._study("stochastic_mpc"),
                               projects_root="projects", data_root="data/raw")
        mpc.assert_called_once()
        self.assertEqual(record["result"]["ok"], "mpc")
        self.assertEqual(record["provenance"]["kind"], "study")

    def test_unknown_type_raises(self):
        study = StudyDefinition(study_id="s", name="n", project_id="p", type="x", params={})
        with self.assertRaises(ValueError):
            run_study(study, projects_root="projects", data_root="data/raw")


class RealStochasticMpcDispatchTest(unittest.TestCase):
    """Dispatch into the REAL ``run_stochastic_mpc_study``.

    ``DispatchTest`` patches that function out entirely, so it proves only that a name is
    called — it cannot see anything the runner does with the study's parameters. These tests
    stop at the first I/O boundary (weather resolution) instead, so everything before it (param
    parsing, validation, the new option fields) really executes.
    """

    def _study(self, **over):
        return StudyDefinition(
            study_id="s", name="n", project_id="greenlight_led_bleiswijk",
            type="stochastic_mpc", params=_mpc_params(**over),
        )

    def _run_to_weather(self, study):
        marker = RuntimeError("weather resolution reached")
        with mock.patch("greenflux.studies.runners._resolve_project", return_value="PROJ"), \
             mock.patch(
                 "greenflux.studies.runners._resolve_weather", side_effect=marker
             ) as weather:
            with self.assertRaises(RuntimeError) as ctx:
                run_study(study, projects_root="projects", data_root="data/raw")
        self.assertIs(ctx.exception, marker)
        return weather

    def test_the_real_runner_parses_the_study_params(self):
        weather = self._run_to_weather(self._study())
        weather.assert_called_once()
        self.assertEqual(weather.call_args.kwargs["forcing_source"], None)

    def test_the_real_runner_accepts_the_phase_4_option_fields(self):
        """Both new toggles are INDEPENDENT, so all four combinations must parse."""

        for affine in (False, True):
            for process in (False, True):
                with self.subTest(affine_rule=affine, use_weather_process=process):
                    self._run_to_weather(
                        self._study(affine_rule=affine, use_weather_process=process)
                    )

    def test_the_real_runner_rejects_invalid_params(self):
        with mock.patch("greenflux.studies.runners._resolve_project", return_value="PROJ"), \
             mock.patch("greenflux.studies.runners._resolve_weather") as weather:
            with self.assertRaisesRegex(ValueError, "affine_lookback_regimes"):
                run_study(self._study(affine_lookback_regimes=0),
                          projects_root="projects", data_root="data/raw")
        weather.assert_not_called()


if __name__ == "__main__":
    unittest.main()
