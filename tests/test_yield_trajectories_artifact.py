"""Guards on the Phase 2 measured-trajectory artifact: provenance, shape and honesty.

The artifact is expensive to regenerate (a few minutes of full-physics forward runs) and is the
empirical base Phase 1's convexity gate had to substitute a synthetic family for, so what is
checked here is that the *record* is trustworthy — that it matches the study instance it claims,
that its arrays are mutually consistent, and that the concavity results it reports are the ones its
own arrays produce. Nothing here asserts that the plant cooperated: a non-concave result is a
finding, and a test that required concavity would convert that finding into a failure.
"""

import importlib.util
import json
import unittest
from pathlib import Path

from greenflux.analysis.yield_response import YieldCurve, response_from_constant_level_runs

_REPO_ROOT = Path(__file__).resolve().parents[1]
_ARTIFACT = _REPO_ROOT / "outputs" / "planning" / "yield_trajectories.json"
_STUDY = _REPO_ROOT / "studies" / "offtake_two_layer" / "study.json"
_GATE = _REPO_ROOT / "examples" / "run_reformulation_gate.py"


def _load_gate_module():
    spec = importlib.util.spec_from_file_location("reformulation_gate_for_test", _GATE)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _differenced_concavity(payload: dict) -> tuple[list[int], float, int | None]:
    """Recompute the per-day form's non-concave days from the stored arrays.

    Deliberately a second, independent implementation of what
    ``examples/measure_yield_trajectories.py`` records: today's light against today's gain, across
    lamp levels, one curve per day.
    """

    solar = payload["cumulative_solar_mol"]
    runs = payload["daily_cumulative_yield_kg_m2"]
    levels = payload["provenance"]["lamp_levels_w_m2"]
    k = payload["provenance"]["light_w_to_mol_m2_day"]

    out = []
    worst, worst_day = 0.0, None
    for day in range(1, payload["provenance"]["horizon_days"] + 1):
        today_solar = solar[day] - solar[day - 1]
        curve = YieldCurve(
            day=day,
            cumulative_light_mol=tuple(today_solar + k * lamp for lamp in levels),
            cumulative_yield_kg_m2=tuple(run[day] - run[day - 1] for run in runs),
        )
        if not curve.is_concave():
            out.append(day)
        slopes = curve.segment_slopes()
        for before, after in zip(slopes, slopes[1:]):
            if after <= before:
                continue
            relative = (after - before) / abs(before) if before != 0.0 else float("inf")
            if relative > worst:
                worst, worst_day = relative, day
    return out, worst, worst_day


@unittest.skipUnless(
    _ARTIFACT.exists(),
    f"{_ARTIFACT} is not present; regenerate with "
    "examples/measure_yield_trajectories.py (a few minutes of simulator time)",
)
class MeasuredTrajectoryArtifactTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.payload = json.loads(_ARTIFACT.read_text())
        cls.study = json.loads(_STUDY.read_text())

    def test_provenance_matches_the_study_instance(self):
        provenance = self.payload["provenance"]
        params = self.study["params"]

        self.assertEqual(self.study["study_id"], provenance["study_id"])
        self.assertEqual(self.study["project_id"], provenance["project_id"])
        self.assertEqual(params["horizon_days"], provenance["horizon_days"])
        self.assertEqual(
            [float(x) for x in params["yield_response_lamp_levels"]],
            provenance["lamp_levels_w_m2"],
        )
        self.assertEqual(
            float(params["light_w_to_mol_m2_day"]), provenance["light_w_to_mol_m2_day"]
        )

    def test_shapes_are_consistent(self):
        payload = self.payload
        horizon = payload["provenance"]["horizon_days"]
        levels = payload["provenance"]["lamp_levels_w_m2"]

        self.assertEqual(horizon + 1, len(payload["cumulative_solar_mol"]))
        self.assertEqual(0.0, payload["cumulative_solar_mol"][0])
        self.assertEqual(len(levels), len(payload["daily_cumulative_yield_kg_m2"]))
        for run in payload["daily_cumulative_yield_kg_m2"]:
            self.assertEqual(horizon + 1, len(run))
            self.assertEqual(0.0, run[0])

        profiles = payload["varying_profiles"]["profiles"]
        self.assertEqual(3, len(profiles))
        self.assertEqual(
            ["constant", "front_loaded", "back_loaded"], [p["name"] for p in profiles]
        )
        for profile in profiles:
            self.assertEqual(horizon + 1, len(profile["daily_cumulative_yield_kg_m2"]))
            self.assertEqual(0.0, profile["daily_cumulative_yield_kg_m2"][0])
        self.assertEqual(
            [p["daily_cumulative_yield_kg_m2"][-1] for p in profiles],
            payload["varying_profiles"]["final_yields_kg_m2"],
        )

    def test_the_artifact_rebuilds_a_yield_response(self):
        payload = self.payload
        response = response_from_constant_level_runs(
            cumulative_solar_mol=tuple(payload["cumulative_solar_mol"]),
            lamp_levels_w_m2=tuple(payload["provenance"]["lamp_levels_w_m2"]),
            daily_yield_kg_m2=tuple(
                tuple(run) for run in payload["daily_cumulative_yield_kg_m2"]
            ),
            light_w_to_mol_m2_day=payload["provenance"]["light_w_to_mol_m2_day"],
        )
        self.assertEqual(payload["provenance"]["horizon_days"], len(response.curves))

    def test_recorded_concavity_matches_a_fresh_computation(self):
        payload = self.payload
        response = response_from_constant_level_runs(
            cumulative_solar_mol=tuple(payload["cumulative_solar_mol"]),
            lamp_levels_w_m2=tuple(payload["provenance"]["lamp_levels_w_m2"]),
            daily_yield_kg_m2=tuple(
                tuple(run) for run in payload["daily_cumulative_yield_kg_m2"]
            ),
            light_w_to_mol_m2_day=payload["provenance"]["light_w_to_mol_m2_day"],
        )

        # the cumulative form, i.e. the control arm
        self.assertEqual(
            list(response.non_concave_days()), payload["concavity"]["non_concave_days"]
        )
        self.assertEqual(len(response.curves), payload["concavity"]["n_curve_days"])

        # the differenced per-day form, i.e. the block Phase 2's verdict turns on. Whether either
        # list is empty is a property of the plant and is NOT asserted here.
        daily = payload["daily_form"]
        days, worst, worst_day = _differenced_concavity(payload)
        self.assertEqual(days, daily["non_concave_days"])
        self.assertEqual(len(daily["non_concave_days"]), daily["n_non_concave"])
        self.assertEqual(payload["provenance"]["horizon_days"], daily["n_curve_days"])
        if daily["n_non_concave"]:
            self.assertEqual(worst_day, daily["worst_day"])
            self.assertAlmostEqual(worst, daily["worst_relative_slope_increase"], places=12)
        else:
            self.assertIsNone(daily["worst_day"])
            self.assertEqual(0.0, daily["worst_relative_slope_increase"])

    def test_stale_daily_concavity_metadata_blocks_the_gate(self):
        payload = json.loads(json.dumps(self.payload))
        payload["daily_form"]["worst_day"] = 1
        gate = _load_gate_module()
        cumulative, daily = gate._fit_both(payload)
        concavity = gate._concavity(payload, cumulative, daily)

        verdict, reasons = gate._verdict(
            concavity,
            {"path_dependence_bias": 1.0, "daily_minus_cumulative_mean_relative_error": 0.0},
            {"control_passed": True},
            {"status": "optimal"},
        )

        self.assertFalse(concavity["metadata_validation"]["matches_recomputation"])
        self.assertIn("worst_day", concavity["metadata_validation"]["mismatched_fields"])
        self.assertEqual("BLOCKED", verdict)
        self.assertTrue(any("stale or corrupt" in reason for reason in reasons))

    def test_the_profiles_carry_matched_total_light(self):
        profiles = self.payload["varying_profiles"]
        totals = [
            sum((stop - start) * lamp for start, stop, lamp in profile["segments"])
            for profile in profiles["profiles"]
        ]
        for total in totals:
            self.assertAlmostEqual(profiles["matched_total_lamp_w_days"], total, places=9)
        for total in totals[1:]:
            self.assertAlmostEqual(totals[0], total, places=9)

    def test_yield_is_non_decreasing_in_lamp_level(self):
        finals = [run[-1] for run in self.payload["daily_cumulative_yield_kg_m2"]]
        self.assertEqual(sorted(finals), finals)


if __name__ == "__main__":
    unittest.main()
