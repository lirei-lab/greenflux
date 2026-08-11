"""Capture — or verify — the pre-Phase-4 two-stage reference the parity gate measures against.

``outputs/planning/two_stage_reference.json`` is the measuring stick for
``examples/run_affine_parity_gate.py``'s ``two_stage_off_stable`` check: the recorded expected
margin and 112-regime plan the Phase-4 affine work must not move. Until this script existed the
reference had no capture procedure, no capture commit, no record of its data inputs and no
self-hash, so it could neither be regenerated nor distinguished from a hand-edited file — and the
gate read the *coefficients* out of the same file whose *margin* it then asserted, so a
consistent-but-wrong pair would have passed silently.

What this script pins
---------------------
* ``capture_commit`` — the pre-Phase-4 commit the reference describes. The recorded
  ``sha256_stochastic_planning_py`` / ``sha256_scenarios_py`` are the **blobs at that commit**
  (read with ``git show``), not the working tree, so the file is a reproducible statement about a
  fixed code state rather than about whenever it happened to be written.
* ``forcing`` — data root, resolver, start offset, and a SHA-256 over the exact 112-day weather
  series the instance was built from. That is the pipeline input; without it "re-capture it" is
  not a defined operation.
* ``coefficient_fit`` — every input to the macro-coefficient fit, so the four
  ``MacroCoefficients`` fields can be re-derived rather than trusted.
* ``sha256`` — SHA-256 of the canonical serialization of every other key. Tamper-evidence: the
  coefficients and the margin cannot be edited independently of each other without the hash
  moving, and the gate checks it before trusting either.

The numbers themselves (``expected_margin``, ``plan_*``, ``coefficients``) are NOT authored here:
they come from the pipeline, and ``--verify`` re-derives them.

Usage
-----
    .venv/bin/python examples/capture_two_stage_reference.py                # verify (no write)
    .venv/bin/python examples/capture_two_stage_reference.py --recalibrate  # + refit coefficients
    .venv/bin/python examples/capture_two_stage_reference.py --write --force

``--verify`` (the default) re-solves the LP with the recorded coefficients and compares the margin
and all three 112-regime plan vectors, checks the self-hash and the code pins, and exits non-zero
on any mismatch. It does **not** rewrite the tracked file. ``--recalibrate`` additionally re-runs
the forward-simulation calibration (slow: twelve 30-day IVP runs) and compares the fitted
coefficients. ``--write`` always recalibrates — a reference whose coefficients were copied from
the file it is replacing would re-create the circularity this script exists to break.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

STUDY_PATH = Path("studies/offtake_two_layer/study.json")
REFERENCE_PATH = Path("outputs/planning/two_stage_reference.json")
PROJECT_ID = "greenlight_led_bleiswijk"
DEFAULT_DATA_ROOT = Path("data/raw")
DEFAULT_PROJECTS_ROOT = Path("projects")

#: The commit the reference describes: the last commit before Plan 04-01 touched the LP
#: (``chore(legion): plan phase 4 — affine decision rules``). Its parent tree is irrelevant; what
#: matters is that ``src/greenflux/analysis/stochastic_planning.py`` at this commit is the
#: two-stage formulation the affine work must reproduce.
PRE_PHASE_4_COMMIT = "4cbd35f4ed295c1bdf070db2fc4c3b53e7230a66"

#: SHA-256 of ``src/greenflux/analysis/stochastic_planning.py`` at :data:`PRE_PHASE_4_COMMIT`.
#: The parity gate pins this literal so that a reference re-captured against a *post*-Phase-4 tree
#: is rejected rather than quietly becoming its own baseline.
PRE_PHASE_4_STOCHASTIC_PLANNING_SHA256 = (
    "5ade2d2410b099df684807a3e91b30af7488f225537fa62e1c17d185a217b477"
)

#: SHA-256 of ``src/greenflux/analysis/scenarios.py`` at :data:`PRE_PHASE_4_COMMIT`. Phase 4 was
#: forbidden from touching the sampler, so this must equal the working tree's hash today.
PRE_PHASE_4_SCENARIOS_SHA256 = (
    "e97e231b47158036ba1ceaaa3aacf93c2e837f47adde1c5188b273df09d5e065"
)

#: The key holding the self-hash; excluded from the canonical serialization it covers.
SELF_HASH_KEY = "sha256"

#: Comparison tolerance for the re-derived margin / plan vectors. Same value the gate uses.
CAPTURE_TOLERANCE = 1e-6

#: Verbatim historical provenance line, preserved so ``--write`` reproduces the tracked file.
CAPTURED_NOTE = (
    "pre-Phase-4 (before any stochastic_planning.py edit); coefficients repaired 2026-08-07 by "
    "full-pipeline re-capture to record the 4th field heating_offset_c_per_light_w (Task 0 "
    "recorded only 3 of 4; margin/plan bit-for-bit unchanged)"
)

UNITS = {
    "expected_margin": (
        "currency/m^2 over the 112-day horizon under the study's 'cost_and_penalty' objective "
        "(resource cost + off-take penalty, no revenue term), so it is negative; prices are in "
        "studies/offtake_two_layer/study.json"
    ),
    "plan_temperature_c": "degrees Celsius, one value per 1-day regime",
    "plan_light_w_m2": "W/m^2 supplemental lamp power, one value per 1-day regime",
    "plan_co2_ppm": "ppm above ambient, one value per 1-day regime",
    "coefficients": (
        "gas_kwh_per_degreeday_m2: kWh/(degree-day.m^2); biomass_kg_per_light_mol: kg/(mol/m^2); "
        "biomass_kg_per_co2_ppm: kg/(m^2.ppm.day); heating_offset_c_per_light_w: degC per W/m^2 "
        "of lamp power"
    ),
}


def canonical_serialization(reference: dict) -> str:
    """The exact text :func:`canonical_sha256` hashes: every key but the self-hash, sorted."""

    body = {key: value for key, value in reference.items() if key != SELF_HASH_KEY}
    return json.dumps(body, indent=2, sort_keys=True) + "\n"


def canonical_sha256(reference: dict) -> str:
    """SHA-256 of the reference's canonical serialization (self-hash key excluded)."""

    return hashlib.sha256(canonical_serialization(reference).encode("utf-8")).hexdigest()


def _git_blob_sha256(commit: str, path: str) -> str:
    """SHA-256 of ``path`` as of ``commit`` — the code state the reference describes."""

    blob = subprocess.run(
        ["git", "show", f"{commit}:{path}"],
        check=True,
        capture_output=True,
    ).stdout
    return hashlib.sha256(blob).hexdigest()


def days_sha256(days) -> str:
    """SHA-256 over the exact daily weather series the instance was built from."""

    payload = json.dumps(
        [
            [float(d.mean_outdoor_temperature_c), float(d.solar_light_sum_mol_m2_day)]
            for d in days
        ],
        sort_keys=True,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_instance(*, data_root: Path, projects_root: Path):
    """``(p, project, weather, days, t0)`` for the study's real 112-day instance."""

    from greenflux.analysis.scenarios import aggregate_weather_to_periods
    from greenflux.studies.params import PlanningStudyParams
    from greenflux.studies.planning_common import _resolve_project, _resolve_weather

    study = json.loads(STUDY_PATH.read_text())
    p = PlanningStudyParams.from_mapping(study["params"])
    project = _resolve_project(PROJECT_ID, projects_root=projects_root)
    weather = _resolve_weather(project, data_root=data_root, forcing_source=p.forcing_source)
    all_days = aggregate_weather_to_periods(weather, period_days=1.0)
    needed = p.start_day_offset + p.horizon_days
    if len(all_days) < needed:
        raise ValueError(
            f"weather covers {len(all_days)} days, the instance needs {needed}"
        )
    days = tuple(all_days[p.start_day_offset : needed])
    t0 = weather.records[0].time_s + p.start_day_offset * 86400.0
    return p, project, weather, days, t0


def solve_two_stage(p, coefficients, days):
    """The two-stage LP with both Phase-4 options off — the baseline the gate reproduces."""

    from greenflux.analysis.stochastic_planning import solve_stochastic_plan
    from greenflux.studies.planning_common import _planning_inputs, _sample_planning_scenarios

    scenarios = _sample_planning_scenarios(days, p, seed=p.seed)
    inputs = _planning_inputs(
        p,
        coefficients,
        scenarios,
        n_days=p.horizon_days,
        contracts=p.contracts,
        cdd_required_per_contract={c.due_period: p.cdd_required for c in p.contracts},
    )
    return solve_stochastic_plan(inputs)


def calibrate_coefficients(p, project, weather, days, t0):
    """Re-derive the four macro coefficients from forward simulator runs (slow)."""

    from greenflux.studies.planning_common import _build_study_unit, _calibrate_macro

    unit = _build_study_unit(project)
    coefficients, _start, _stop, _outdoor = _calibrate_macro(
        unit, weather, days, p, t0, project=project
    )
    return coefficients


def _forcing_block(p, project, weather, days, *, data_root: Path, projects_root: Path) -> dict:
    return {
        "data_root": str(data_root),
        "projects_root": str(projects_root),
        "resolver": "greenflux.studies.planning_common._resolve_weather",
        "study_forcing_source": p.forcing_source,
        "project_first_case_forcing_source": (
            project.simulations[0].forcing_source if project.simulations else None
        ),
        "site_weather_source": project.site.weather_source,
        "aggregation": "greenflux.analysis.scenarios.aggregate_weather_to_periods",
        "period_days": 1.0,
        "start_day_offset": p.start_day_offset,
        "n_weather_records": len(weather.records),
        "first_record_time_s": float(weather.records[0].time_s),
        "last_record_time_s": float(weather.records[-1].time_s),
        "n_days": len(days),
        "days_sha256": days_sha256(days),
    }


def _coefficient_fit_block(p, project) -> dict:
    return {
        "function": "greenflux.studies.planning_common._calibrate_macro",
        "fitter": "greenflux.analysis.planning_surrogate.fit_macro_coefficients",
        "unit_builder": "greenflux.studies.planning_common._build_study_unit",
        "calibration_profile": project.default_calibration_profile,
        "calibration_window_days": p.calibration_window_days,
        "calibration_windows": p.calibration_windows,
        "calibration_setpoints_c": list(p.calibration_setpoints_c),
        "calibration_light_w_m2": list(p.calibration_light_w_m2),
        "calibration_dt_s": p.calibration_dt_s,
        "rated_heat_w_m2": p.rated_heat_w_m2,
        "boiler_efficiency": p.boiler_efficiency,
        "base_temperature_c": p.base_temperature_c,
        "forward_solver": "ivp",
        "heating_offset_search_grid": "numpy.arange(0.0, 0.3001, 0.001)",
        "window_selection": (
            "warmest calibration_window_days window, plus the coldest when "
            "calibration_windows > 1; observations pooled before the fit"
        ),
    }


def build_reference(
    p, project, weather, days, coefficients, plan, *, capture_commit: str,
    data_root: Path, projects_root: Path,
) -> dict:
    """Assemble the reference mapping, self-hash last."""

    reference = {
        "affine_rule": False,
        "captured": CAPTURED_NOTE,
        "capture_commit": capture_commit,
        "coefficient_fit": _coefficient_fit_block(p, project),
        "coefficients": {
            "biomass_kg_per_co2_ppm": float(coefficients.biomass_kg_per_co2_ppm),
            "biomass_kg_per_light_mol": float(coefficients.biomass_kg_per_light_mol),
            "gas_kwh_per_degreeday_m2": float(coefficients.gas_kwh_per_degreeday_m2),
            "heating_offset_c_per_light_w": float(coefficients.heating_offset_c_per_light_w),
        },
        "expected_margin": float(plan.expected_margin),
        "first_regime": {
            "co2_ppm": float(plan.co2_ppm[0]),
            "light_w_m2": float(plan.light_w_m2[0]),
            "temperature_c": float(plan.temperature_c[0]),
        },
        "forcing": _forcing_block(
            p, project, weather, days, data_root=data_root, projects_root=projects_root
        ),
        "generated_by": "examples/capture_two_stage_reference.py",
        "n_days": p.horizon_days,
        "n_regimes": len(plan.temperature_c),
        "n_scenarios": p.n_scenarios,
        "objective": p.objective,
        "plan_co2_ppm": [float(x) for x in plan.co2_ppm],
        "plan_light_w_m2": [float(x) for x in plan.light_w_m2],
        "plan_temperature_c": [float(x) for x in plan.temperature_c],
        "project_id": PROJECT_ID,
        "regime_length_days": p.regime_length_days,
        "scenario_disturbances": None,
        "seed": p.seed,
        "settlement": p.settlement,
        "sha256_scenarios_py": _git_blob_sha256(
            capture_commit, "src/greenflux/analysis/scenarios.py"
        ),
        "sha256_stochastic_planning_py": _git_blob_sha256(
            capture_commit, "src/greenflux/analysis/stochastic_planning.py"
        ),
        "status": plan.status,
        "study": str(STUDY_PATH),
        "study_id": "offtake_two_layer",
        "units": UNITS,
    }
    reference[SELF_HASH_KEY] = canonical_sha256(reference)
    return reference


def verify_reference_integrity(reference: dict) -> dict:
    """Structural checks that need no solve: self-hash, code pins, required fields.

    Imported by ``examples/run_affine_parity_gate.py`` so the gate and the capture script agree on
    what "the reference is intact" means; a second implementation would be a second definition.
    """

    findings: list[str] = []
    recorded = reference.get(SELF_HASH_KEY)
    computed = canonical_sha256(reference)
    if recorded is None:
        findings.append(
            f"reference has no '{SELF_HASH_KEY}' self-hash; re-capture it with "
            "examples/capture_two_stage_reference.py --write"
        )
    elif recorded != computed:
        findings.append(
            f"reference self-hash mismatch: recorded {recorded}, computed {computed} — the "
            "file has been edited without re-capturing"
        )
    planning_sha = reference.get("sha256_stochastic_planning_py")
    if planning_sha != PRE_PHASE_4_STOCHASTIC_PLANNING_SHA256:
        findings.append(
            "reference sha256_stochastic_planning_py "
            f"{planning_sha!r} != the pinned pre-Phase-4 blob "
            f"{PRE_PHASE_4_STOCHASTIC_PLANNING_SHA256!r}; the baseline was captured against a "
            "post-Phase-4 tree and would be certifying the change under test"
        )
    scenarios_sha = reference.get("sha256_scenarios_py")
    if scenarios_sha != PRE_PHASE_4_SCENARIOS_SHA256:
        findings.append(
            f"reference sha256_scenarios_py {scenarios_sha!r} != the pinned "
            f"{PRE_PHASE_4_SCENARIOS_SHA256!r}"
        )
    for field in (
        "gas_kwh_per_degreeday_m2",
        "biomass_kg_per_light_mol",
        "biomass_kg_per_co2_ppm",
        "heating_offset_c_per_light_w",
    ):
        if field not in reference.get("coefficients", {}):
            findings.append(
                f"reference is missing coefficient field '{field}'; the Task-0 capture originally "
                "dropped heating_offset_c_per_light_w and defaulting it to 0.0 moved the margin "
                "from -22.82 to -29.88"
            )
    for field in ("capture_commit", "generated_by", "forcing", "coefficient_fit", "units"):
        if field not in reference:
            findings.append(f"reference is missing provenance field '{field}'")
    for field in ("plan_temperature_c", "plan_light_w_m2", "plan_co2_ppm"):
        vector = reference.get(field)
        if not isinstance(vector, list) or len(vector) != reference.get("n_regimes"):
            findings.append(
                f"reference '{field}' is not a list of n_regimes={reference.get('n_regimes')!r}"
            )
    return {
        "self_hash_recorded": recorded,
        "self_hash_computed": computed,
        "self_hash_ok": recorded == computed,
        "pinned_pre_phase_4_commit": PRE_PHASE_4_COMMIT,
        "code_pin_ok": (
            planning_sha == PRE_PHASE_4_STOCHASTIC_PLANNING_SHA256
            and scenarios_sha == PRE_PHASE_4_SCENARIOS_SHA256
        ),
        "intact": not findings,
        "findings": findings,
    }


def _plan_deltas(reference: dict, plan) -> dict:
    def _max_delta(recorded, computed):
        if len(recorded) != len(computed):
            return float("inf")
        return max((abs(a - b) for a, b in zip(recorded, computed)), default=0.0)

    return {
        "margin_delta": abs(float(plan.expected_margin) - reference["expected_margin"]),
        "temperature_delta": _max_delta(reference["plan_temperature_c"], plan.temperature_c),
        "light_delta": _max_delta(reference["plan_light_w_m2"], plan.light_w_m2),
        "co2_delta": _max_delta(reference["plan_co2_ppm"], plan.co2_ppm),
    }


def _verify(args) -> int:
    from greenflux.analysis.planning_surrogate import MacroCoefficients

    reference = json.loads(args.reference.read_text())
    integrity = verify_reference_integrity(reference)
    print(f"reference       : {args.reference}")
    print(f"  self_hash_ok  : {integrity['self_hash_ok']}")
    print(f"  code_pin_ok   : {integrity['code_pin_ok']}")
    for finding in integrity["findings"]:
        print(f"  FINDING: {finding}")

    p, project, weather, days, t0 = build_instance(
        data_root=args.data_root, projects_root=args.projects_root
    )
    days_sha = days_sha256(days)
    recorded_days_sha = reference.get("forcing", {}).get("days_sha256")
    days_ok = recorded_days_sha == days_sha
    print(f"  days_sha256   : {days_sha} (recorded {recorded_days_sha}) ok={days_ok}")

    coefficients = MacroCoefficients(**reference["coefficients"])
    plan = solve_two_stage(p, coefficients, days)
    deltas = _plan_deltas(reference, plan)
    numbers_ok = plan.status == "optimal" and all(
        value <= CAPTURE_TOLERANCE for value in deltas.values()
    )
    print(f"  status        : {plan.status}")
    print(f"  expected_margin: {plan.expected_margin!r} (recorded {reference['expected_margin']!r})")
    for key, value in sorted(deltas.items()):
        print(f"  {key:<14}: {value!r}")

    coefficients_ok = True
    if args.recalibrate:
        refit = calibrate_coefficients(p, project, weather, days, t0)
        for field, recorded in sorted(reference["coefficients"].items()):
            computed = float(getattr(refit, field))
            match = abs(computed - recorded) <= CAPTURE_TOLERANCE * max(1.0, abs(recorded))
            coefficients_ok = coefficients_ok and match
            print(f"  coeff {field:<30}: {computed!r} vs {recorded!r} ok={match}")
    else:
        print(
            "  coefficients  : NOT re-derived (pass --recalibrate to refit from the simulator; "
            "twelve 30-day IVP runs)"
        )

    ok = integrity["intact"] and days_ok and numbers_ok and coefficients_ok
    print(f"verdict         : {'OK' if ok else 'MISMATCH'} (no file was written)")
    return 0 if ok else 1


def _write(args) -> int:
    if args.reference.exists() and not args.force:
        print(
            f"refusing to overwrite {args.reference} without --force: it is the tracked measuring "
            "stick the parity gate compares against, and regenerating it silently would let the "
            "phase certify its own change",
            file=sys.stderr,
        )
        return 2
    p, project, weather, days, t0 = build_instance(
        data_root=args.data_root, projects_root=args.projects_root
    )
    print("recalibrating macro coefficients from forward simulator runs (slow)...")
    coefficients = calibrate_coefficients(p, project, weather, days, t0)
    plan = solve_two_stage(p, coefficients, days)
    if plan.status != "optimal":
        print(f"refusing to write a reference from a {plan.status!r} solve", file=sys.stderr)
        return 2
    if args.reference.exists():
        previous = json.loads(args.reference.read_text())
        deltas = _plan_deltas(previous, plan)
        moved = {k: v for k, v in deltas.items() if v > CAPTURE_TOLERANCE}
        if moved and not args.allow_baseline_move:
            print(
                f"refusing to write: the re-derived solve moves the tracked baseline {moved!r}. "
                "The measuring stick may only move deliberately — re-read the diff, decide whether "
                "the LP or the pipeline changed, and pass --allow-baseline-move if the new numbers "
                "are the ones you mean to certify against.",
                file=sys.stderr,
            )
            return 2
    reference = build_reference(
        p,
        project,
        weather,
        days,
        coefficients,
        plan,
        capture_commit=args.capture_commit,
        data_root=args.data_root,
        projects_root=args.projects_root,
    )
    integrity = verify_reference_integrity(reference)
    if not integrity["intact"]:
        for finding in integrity["findings"]:
            print(f"FINDING: {finding}", file=sys.stderr)
        if not args.allow_code_drift:
            print(
                "refusing to write: pass --allow-code-drift only if you intend to move the "
                "baseline deliberately",
                file=sys.stderr,
            )
            return 2
    args.reference.parent.mkdir(parents=True, exist_ok=True)
    args.reference.write_text(json.dumps(reference, indent=2, sort_keys=True) + "\n")
    print(f"wrote {args.reference}")
    print(f"  expected_margin: {reference['expected_margin']!r}")
    print(f"  sha256         : {reference[SELF_HASH_KEY]}")
    return 0


def main() -> int:
    """Verify (default) or re-capture the two-stage reference; zero only on success."""

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--reference", type=Path, default=REFERENCE_PATH)
    parser.add_argument("--data-root", type=Path, default=DEFAULT_DATA_ROOT)
    parser.add_argument("--projects-root", type=Path, default=DEFAULT_PROJECTS_ROOT)
    parser.add_argument("--capture-commit", default=PRE_PHASE_4_COMMIT)
    parser.add_argument(
        "--recalibrate",
        action="store_true",
        help="verify mode: also refit the macro coefficients from the simulator (slow)",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="re-capture the reference (always recalibrates); refuses to clobber without --force",
    )
    parser.add_argument("--force", action="store_true", help="allow overwriting the reference")
    parser.add_argument(
        "--allow-baseline-move",
        action="store_true",
        help="write even when the re-derived margin/plan differs from the tracked baseline",
    )
    parser.add_argument(
        "--allow-code-drift",
        action="store_true",
        help="write even when the capture commit's code hashes miss the pinned pre-Phase-4 blobs",
    )
    args = parser.parse_args()
    return _write(args) if args.write else _verify(args)


if __name__ == "__main__":
    raise SystemExit(main())
