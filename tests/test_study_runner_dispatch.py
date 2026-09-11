import unittest
from unittest import mock

from greenflux.analysis.receding_horizon import MODES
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


class SurrogateBiasTest(unittest.TestCase):
    """``surrogate_bias`` = macro mean minus physics mean, per mode.

    With ``options_off`` (``affine_rule`` and ``use_weather_process`` both false — the shipped
    default of every study that runs a physics sweep) the physics worker briefly skipped
    ``adaptive_mpc`` while the macro sweep still ran it. Indexing the physics dict by the macro
    key set then raised ``KeyError: 'adaptive_mpc'`` AFTER the hour-long parallel sweep had
    finished, discarding all 16-24 paths. Nothing in the suite covered a partial payload.
    """

    def _result(self, macro_modes):
        return {"monte_carlo": {"per_mode_mean": dict(macro_modes)}}

    def test_the_common_modes_are_differenced(self):
        from greenflux.studies.runners import _attach_surrogate_bias

        result = self._result({"open_loop": 1.0, "stochastic_mpc": 3.0})
        _attach_surrogate_bias(
            result, {"per_mode_mean": {"open_loop": 0.5, "stochastic_mpc": 1.0}}
        )
        self.assertEqual(result["surrogate_bias"], {"open_loop": 0.5, "stochastic_mpc": 2.0})
        self.assertNotIn("surrogate_bias_skipped_modes", result)

    def test_a_mode_the_physics_sweep_did_not_measure_does_not_raise(self):
        from greenflux.studies.runners import _attach_surrogate_bias

        result = self._result(
            {"open_loop": 1.0, "stochastic_mpc": 3.0, "adaptive_mpc": 3.0}
        )
        _attach_surrogate_bias(
            result,
            {
                "per_mode_mean": {"open_loop": 0.5, "stochastic_mpc": 1.0},
                "skipped_modes": {"adaptive_mpc": "skipped_options_off"},
            },
        )
        self.assertEqual(result["surrogate_bias"], {"open_loop": 0.5, "stochastic_mpc": 2.0})
        self.assertEqual(
            result["surrogate_bias_skipped_modes"], {"adaptive_mpc": "skipped_options_off"}
        )

    def test_an_unexplained_omission_is_still_named(self):
        """A silently shorter dict is the other half of the trap: the omission is stated even
        when the sweep recorded no reason for it."""

        from greenflux.studies.runners import _attach_surrogate_bias

        result = self._result({"open_loop": 1.0, "adaptive_mpc": 3.0})
        _attach_surrogate_bias(result, {"per_mode_mean": {"open_loop": 0.5}})
        self.assertEqual(list(result["surrogate_bias"]), ["open_loop"])
        self.assertIn("adaptive_mpc", result["surrogate_bias_skipped_modes"])
        self.assertIn("no reason", result["surrogate_bias_skipped_modes"]["adaptive_mpc"])


    # --- surrogate_rank_fidelity: the check a per-mode mean cannot make -----------------------

    def _paired(self, macro, physics):
        from greenflux.studies.runners import _attach_surrogate_bias

        result = {
            "monte_carlo": {
                "per_mode_mean": {m: sum(v) / len(v) for m, v in macro.items()},
                "per_path_margins": macro,
            }
        }
        per_path = {
            i: {m: {"realized_margin": values[i]} for m, values in physics.items()}
            for i in range(len(next(iter(physics.values()))))
        }
        _attach_surrogate_bias(
            result,
            {"per_mode_mean": {m: sum(v) / len(v) for m, v in physics.items()}},
            physics_per_path=per_path,
        )
        return result

    def test_equal_means_with_reversed_ordering_does_not_transfer(self):
        """The blind spot this check exists for: zero mean gap, opposite ordering."""

        result = self._paired(
            {"open_loop": [1.0, 2.0, 3.0, 4.0]}, {"open_loop": [4.0, 3.0, 2.0, 1.0]}
        )
        self.assertEqual(result["surrogate_bias"], {"open_loop": 0.0})
        fidelity = result["surrogate_rank_fidelity"]
        self.assertAlmostEqual(fidelity["control_spearman_rho"], -1.0)
        self.assertIs(fidelity["transfers"], False)

    def test_matching_ordering_transfers_and_reads_the_open_loop_control(self):
        result = self._paired(
            {"open_loop": [1.0, 2.0, 3.0, 4.0], "stochastic_mpc": [4.0, 3.0, 2.0, 1.0]},
            {"open_loop": [10.0, 20.0, 30.0, 40.0], "stochastic_mpc": [1.0, 2.0, 3.0, 4.0]},
        )
        fidelity = result["surrogate_rank_fidelity"]
        self.assertEqual(fidelity["control_mode"], "open_loop")
        self.assertAlmostEqual(fidelity["control_spearman_rho"], 1.0)
        self.assertIs(fidelity["transfers"], True)
        # a re-planning mode disagreeing does not move the verdict, which reads the control only
        self.assertAlmostEqual(fidelity["per_mode"]["stochastic_mpc"]["spearman_rho"], -1.0)
        self.assertEqual(fidelity["per_mode"]["open_loop"]["n_paired"], 4)

    def test_fewer_than_three_paired_paths_is_no_verdict(self):
        result = self._paired({"open_loop": [1.0, 2.0]}, {"open_loop": [2.0, 1.0]})
        fidelity = result["surrogate_rank_fidelity"]
        self.assertIsNone(fidelity["control_spearman_rho"])
        self.assertIsNone(fidelity["transfers"])

    def test_a_mode_skipped_on_the_physics_side_pairs_over_nothing_rather_than_raising(self):
        from greenflux.studies.runners import _attach_surrogate_bias

        result = {
            "monte_carlo": {
                "per_mode_mean": {"open_loop": 2.0, "adaptive_mpc": 2.0},
                "per_path_margins": {"open_loop": [1.0, 2.0, 3.0], "adaptive_mpc": [1.0, 2.0, 3.0]},
            }
        }
        per_path = {
            i: {"open_loop": float(i), "skipped_modes": {"adaptive_mpc": "skipped_options_off"}}
            for i in range(3)
        }
        _attach_surrogate_bias(
            result,
            {"per_mode_mean": {"open_loop": 1.0}, "skipped_modes": {"adaptive_mpc": "skipped_options_off"}},
            physics_per_path=per_path,
        )
        fidelity = result["surrogate_rank_fidelity"]
        self.assertEqual(fidelity["per_mode"]["adaptive_mpc"], {"spearman_rho": None, "n_paired": 0})
        self.assertAlmostEqual(fidelity["control_spearman_rho"], 1.0)

    def test_the_fidelity_block_is_attached_even_when_it_cannot_be_computed(self):
        """No study reports the mean gap without the check that qualifies it."""

        from greenflux.studies.runners import _attach_surrogate_bias

        result = self._result({"open_loop": 1.0})
        _attach_surrogate_bias(result, {"per_mode_mean": {"open_loop": 0.5}})
        fidelity = result["surrogate_rank_fidelity"]
        self.assertIs(fidelity["available"], False)
        self.assertIn("does not establish", fidelity["reason"])

class OptionsOffPhysicsSweepTest(unittest.TestCase):
    """The exact H1 trigger, end to end through ``run_stochastic_mpc_study``.

    ``n_realized_paths > 1 and n_physics_paths > 0 and not (affine_rule or
    use_weather_process)`` — the configuration all three tracked studies ship. Only the parallel
    sweep itself is stubbed (it costs a full-physics season per path); everything that consumes
    its payload is real.
    """

    def _run(self, physics_payload, **params_over):
        from greenflux.studies.planning_common import _resolve_project
        from greenflux.studies.runners import run_stochastic_mpc_study

        project = _resolve_project(
            "greenlight_led_bleiswijk", projects_root="projects"
        )
        # the smallest configuration that still hits the trigger: >1 realized path, >0 physics
        # paths, both option toggles off. One 7-day regime keeps the real forward simulation to
        # one week per mode.
        params = _mpc_params(
            horizon_days=7, regime_length_days=7, cdd_required=30.0,
            calibration_window_days=2.0, calibration_dt_s=3600.0, calibration_windows=1,
            n_realized_paths=3, n_physics_paths=2, n_scenarios=3,
            contracts=[{"quantity_kg_m2": 0.01, "due_day": 7, "price_per_kg": 80.0,
                        "shortfall_penalty_per_kg": 95.0}],
            **params_over,
        )
        # the real sweep, asked for its per-path rows, returns (aggregate, per_path) -- the stub
        # has to honour that contract or the pairing below is tested against a shape that
        # cannot occur
        per_path = {
            index: {mode: {"realized_margin": float(index)} for mode in physics_payload["per_mode_mean"]}
            for index in range(2)
        }
        with mock.patch(
            "greenflux.studies.mpc_physics_sweep.run_physics_sweep",
            return_value=(physics_payload, per_path),
        ):
            return run_stochastic_mpc_study(
                project, params, data_root="data/raw",
                project_id="greenlight_led_bleiswijk", projects_root="projects",
            )

    def test_the_four_mode_payload_yields_a_four_mode_bias(self):
        payload = {
            "n_paths": 2,
            "per_mode_mean": {
                "open_loop": 0.0, "stochastic_mpc": 0.0,
                "deterministic_mpc": 0.0, "adaptive_mpc": 0.0,
            },
        }
        result = self._run(payload)
        self.assertEqual(sorted(result["surrogate_bias"]), sorted(MODES))
        self.assertNotIn("surrogate_bias_skipped_modes", result)
        # the macro sweep really serialised its per-path margins (three realized paths), and the
        # fidelity block really paired them against the two physics paths -- two pairs is below
        # the three a rank correlation needs, so it reports no verdict rather than a number
        self.assertEqual(len(result["monte_carlo"]["per_path_margins"]["open_loop"]), 3)
        fidelity = result["surrogate_rank_fidelity"]
        self.assertIs(fidelity["available"], True)
        self.assertEqual(fidelity["per_mode"]["open_loop"]["n_paired"], 2)
        self.assertIsNone(fidelity["transfers"])

    def test_a_three_mode_payload_no_longer_kills_the_run(self):
        payload = {
            "n_paths": 2,
            "per_mode_mean": {
                "open_loop": 0.0, "stochastic_mpc": 0.0, "deterministic_mpc": 0.0,
            },
            "skipped_modes": {"adaptive_mpc": "skipped_options_off"},
        }
        result = self._run(payload)
        self.assertNotIn("adaptive_mpc", result["surrogate_bias"])
        self.assertEqual(
            result["surrogate_bias_skipped_modes"], {"adaptive_mpc": "skipped_options_off"}
        )
        # the rest of the study is intact — the sweep's work is not discarded
        self.assertIn("physics_monte_carlo", result)
        self.assertEqual(len(result["surrogate_bias"]), 3)


if __name__ == "__main__":
    unittest.main()
