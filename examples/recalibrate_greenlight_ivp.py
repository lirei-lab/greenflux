"""Staged Optuna recalibration through the verified IVP replay path (CAL-01).

This drives ``calibrate_greenlight_multi_period(backend="optuna-staged",
max_periods>=12, ivp_options=ScipyIVPOptions(...))`` — the seam wired in Plan 05-01 —
for BOTH Bleiswijk installations (HPS, LED). The resulting IVP-specific parameter
sets are persisted as SEPARATE labelled artifacts
(``outputs/calibration/ivp_params_{hps,led}.json``) and NEVER written back into the
project ``measured_replay`` profiles (Open Question A4: keep the explicit baseline
intact and the change reversible — ``git diff --stat projects/`` must stay empty).

After producing each installation's IVP-fit parameters the script also runs the
EXPLICIT path (``ivp_options=None``, default ``integration_substeps``) twice over the
same out-of-sample period split — once with the pre-IVP baseline (the project
``measured_replay`` profile) and once with the new IVP-fit parameters — and records
the per-variable explicit OOS RMSE degradation ratio plus a ``within_15pct`` gate
(``EXPLICIT_DEGRADATION_REL_TOL = 1.15``, CAL-01 Success Criterion 2) into
``outputs/calibration/ivp_explicit_degradation.json``.

Budget (Pitfall 1): the staged Optuna run is the documented hours-scale risk. The
``trials`` count is sized from the measured single-trial IVP cost
(``examples/measure_ivp_trial_cost.py`` → ``seconds_per_trial``) so the total
recalibration wall-time across both installations stays inside a tractable bound; the
chosen ``trials`` and the projected wall-time are recorded in the stdout JSON. The
``--skip-optuna-if-cached`` flag reuses already-written
``ivp_params_{hps,led}.json`` so the degradation check can re-run without re-paying the
Optuna budget. ``import optuna`` / ``import scipy`` stay lazy/feature-gated (never
hoisted here).

This is a timed diagnostic driver (``main() -> int``), NOT a unit test.
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import replace as _dc_replace
from pathlib import Path
from typing import Any

from greenflux.analysis.greenlight_validation import (
    GreenLightCalibrationParameters,
    _greenlight_oos_mean_rmse,
)
from greenflux.analysis.multiperiod_calibration import (
    calibrate_greenlight_multi_period,
    write_greenlight_multi_period_calibration_outputs,
)
from greenflux.analysis.optimization import OptunaOptimizationOptions
from greenflux.io.calibration_data import load_greenlight_raw_records
from greenflux.projects.schema import GreenhouseProject
from greenflux.projects.store import load_project
from greenflux.simulators.scipy import ScipyIVPOptions

INSTALLATIONS = ("HPS", "LED")

# CAL-01 Success Criterion 2: the explicit path may degrade by at most 15% (ratio
# <= 1.15) on every variable when re-run with the new IVP-fit parameters, measured
# against the pre-IVP explicit baseline.
EXPLICIT_DEGRADATION_REL_TOL = 1.15

# Staged Optuna runs three physical stages (thermal_ventilation, co2_distribution,
# vapour_condensation); see multiperiod_calibration._optuna_parameter_groups.
_OPTUNA_STAGES = 3

# Total recalibration wall-time must stay inside this bound (Pitfall 1).
_BUDGET_SECONDS = 25.0 * 60.0


def _profile_parameters(project: GreenhouseProject) -> GreenLightCalibrationParameters:
    """Read the existing ``measured_replay`` calibration profile immutably."""

    profile = project.calibration_profile("measured_replay")
    return GreenLightCalibrationParameters(
        **{name: getattr(profile, name) for name in GreenLightCalibrationParameters.__dataclass_fields__}
    )


def _resolve_records_root(data_root: Path) -> Path:
    """Resolve the directory holding ``Raw data`` (descend one level if needed).

    The plan default is ``--data-root data/raw`` while the loader expects the directory
    containing ``Raw data/`` (``data/raw/greenlight_led_hps``). Both forms work.
    """

    if (data_root / "Raw data").is_dir():
        return data_root
    nested = data_root / "greenlight_led_hps"
    if (nested / "Raw data").is_dir():
        return nested
    return data_root


def _ivp_params_path(output_dir: Path, installation: str) -> Path:
    return output_dir / f"ivp_params_{installation.lower()}.json"


def _size_trials(seconds_per_trial: float, *, budget_seconds: float = _BUDGET_SECONDS) -> int:
    """Pick the largest ``trials`` whose projected wall-time stays inside the budget.

    The staged backend evaluates the objective ``trials`` times per stage across
    ``_OPTUNA_STAGES`` stages for each of the two installations, plus a fixed overhead
    of one initial baseline evaluation and up to one winner re-evaluation per stage per
    installation. Each objective evaluation costs roughly ``seconds_per_trial`` (one
    full >=12-period IVP replay).

    WR-02: the returned value is a worst-case *estimate*, not a wall-time guarantee.
    The overhead model assumes a winner re-eval at every stage, but the staged loop only
    re-evaluates on improvement, so the real run is usually faster than projected. The
    estimate is also only valid when ``seconds_per_trial`` was measured at the same
    ``max_periods``/``period_days``/``stride_days`` the run uses (``measure_ivp_trial_cost``
    and this driver both default to ``max_periods=12`` by convention, not enforcement). A
    user-supplied ``--trials`` bypasses this sizing entirely and is bounded only by the
    post-hoc ``budget_exceeded`` gate.
    """

    installations = len(INSTALLATIONS)
    fixed_overhead_trials = installations * (1 + _OPTUNA_STAGES)  # baseline + worst-case re-evals
    # trials * stages * installations + overhead <= budget / seconds_per_trial
    affordable = budget_seconds / max(seconds_per_trial, 1e-9)
    per_trial_units = _OPTUNA_STAGES * installations
    candidate = int((affordable - fixed_overhead_trials) // per_trial_units)
    return max(candidate, 1)


def _project_total_seconds(trials: int, seconds_per_trial: float) -> float:
    installations = len(INSTALLATIONS)
    objective_trials = trials * _OPTUNA_STAGES * installations
    fixed_overhead_trials = installations * (1 + _OPTUNA_STAGES)
    return (objective_trials + fixed_overhead_trials) * seconds_per_trial


def _recalibrate_installation(
    installation: str,
    *,
    records_root: Path,
    output_dir: Path,
    trials: int,
    max_periods: int,
    period_days: float,
    stride_days: float,
    ivp_options: ScipyIVPOptions,
) -> tuple[GreenLightCalibrationParameters, dict[str, Any]]:
    """Run staged Optuna through the IVP path for one installation; persist artifacts."""

    records = load_greenlight_raw_records(records_root, installation=installation, limit=None)
    project = load_project(Path(f"projects/greenlight_{installation.lower()}_bleiswijk/project.json"))
    baseline = _profile_parameters(project)

    result = calibrate_greenlight_multi_period(
        records,
        baseline,
        installation=installation,
        period_days=period_days,
        stride_days=stride_days,
        max_periods=max_periods,
        rounds=0,
        backend="optuna-staged",
        optuna_options=OptunaOptimizationOptions(trials=trials, sampler_seed=7),
        project=project,
        ivp_options=ivp_options,
    )

    # Persist the IVP-fit set as a SEPARATE labelled artifact (A4). Also keep the full
    # report alongside it for provenance, in a sibling directory that never touches
    # the project profiles.
    output_dir.mkdir(parents=True, exist_ok=True)
    params_path = _ivp_params_path(output_dir, installation)
    params_path.write_text(json.dumps(result.as_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")
    write_greenlight_multi_period_calibration_outputs(
        result, output_dir / f"ivp_{installation.lower()}_report"
    )

    meta = {
        "installation": result.installation,
        "score": result.score,
        "optimizer_backend": result.optimizer_backend,
        "optimizer_evaluations": result.optimizer_evaluations,
        "reliability_accepted": result.reliability_assessment.accepted,
        "params_path": str(params_path),
        "source": "recalibrated",
    }
    return result.parameters, meta


def _load_cached_params(output_dir: Path, installation: str) -> GreenLightCalibrationParameters:
    payload = json.loads(_ivp_params_path(output_dir, installation).read_text(encoding="utf-8"))
    fields = {name for name in GreenLightCalibrationParameters.__dataclass_fields__}
    return GreenLightCalibrationParameters(**{k: v for k, v in payload["parameters"].items() if k in fields})


def _oos_split(records_root: Path, installation: str, *, period_days: float, stride_days: float, max_periods: int):
    """Return the out-of-sample period split (period[1:]) mirroring the drift comparator."""

    # Lazy import avoids the analysis-layer import cycle.
    from greenflux.analysis.greenlight_periods import split_greenlight_records_into_periods

    records = load_greenlight_raw_records(records_root, installation=installation, limit=None)
    periods = split_greenlight_records_into_periods(
        records, period_days=period_days, stride_days=stride_days, max_periods=max_periods
    )
    return periods[1:]


def _explicit_degradation(
    installation: str,
    *,
    records_root: Path,
    baseline_params: GreenLightCalibrationParameters,
    new_params: GreenLightCalibrationParameters,
    period_days: float,
    stride_days: float,
    max_periods: int,
) -> dict[str, Any]:
    """Explicit-path OOS RMSE with new vs baseline params; per-variable ratio + gate.

    Both arms run the EXPLICIT path (``ivp_options=None``) with the default
    ``integration_substeps`` so the explicit path stays byte-deterministic (CLAUDE.md:
    dataset generation depends on it). No ``max(0.0, ...)`` guards are introduced; the
    comparison reuses the existing ``_greenlight_oos_mean_rmse`` metric container.
    """

    project = load_project(Path(f"projects/greenlight_{installation.lower()}_bleiswijk/project.json"))
    oos_periods = _oos_split(
        records_root, installation, period_days=period_days, stride_days=stride_days, max_periods=max_periods
    )
    baseline_rmse = _greenlight_oos_mean_rmse(
        oos_periods, baseline_params, installation=installation, project=project, ivp_options=None
    )
    new_rmse = _greenlight_oos_mean_rmse(
        oos_periods, new_params, installation=installation, project=project, ivp_options=None
    )
    ratio = {
        name: (new_rmse[name] / baseline_rmse[name]) if baseline_rmse[name] > 0.0 else 0.0
        for name in baseline_rmse
        if name in new_rmse
    }
    within_15pct = all(
        new_rmse[name] <= EXPLICIT_DEGRADATION_REL_TOL * baseline_rmse[name]
        for name in baseline_rmse
        if name in new_rmse
    )
    return {
        "baseline_rmse": baseline_rmse,
        "new_rmse": new_rmse,
        "ratio": ratio,
        "within_15pct": within_15pct,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Staged Optuna recalibration through the IVP path (CAL-01)")
    parser.add_argument("--data-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/calibration"))
    parser.add_argument("--ivp-method", type=str, default="RK45")
    parser.add_argument("--relative-tolerance", type=float, default=1e-6)
    parser.add_argument("--absolute-tolerance", type=float, default=1e-9)
    parser.add_argument("--period-days", type=float, default=1.0)
    parser.add_argument("--stride-days", type=float, default=8.0)
    parser.add_argument("--max-periods", type=int, default=12, help="CAL-01 minimum; do not inflate")
    parser.add_argument("--trials", type=int, default=None, help="override the budget-sized trials count")
    parser.add_argument("--seconds-per-trial", type=float, default=None, help="measured cost for budget sizing")
    parser.add_argument(
        "--skip-optuna-if-cached",
        action="store_true",
        help="reuse cached ivp_params_{hps,led}.json instead of re-running Optuna when both exist",
    )
    args = parser.parse_args()

    records_root = _resolve_records_root(args.data_root)
    output_dir = args.output_dir
    ivp_options = ScipyIVPOptions(
        method=args.ivp_method,
        relative_tolerance=args.relative_tolerance,
        absolute_tolerance=args.absolute_tolerance,
    )

    cached_available = all(_ivp_params_path(output_dir, inst).exists() for inst in INSTALLATIONS)
    use_cached = bool(args.skip_optuna_if_cached and cached_available)

    summary: dict[str, Any] = {
        "max_periods": args.max_periods,
        "ivp_method": ivp_options.method,
        "budget_seconds": _BUDGET_SECONDS,
        "installations": {},
    }

    new_params_by_installation: dict[str, GreenLightCalibrationParameters] = {}

    if use_cached:
        summary["mode"] = "cached"
        summary["trials"] = None
        summary["projected_wall_time_seconds"] = 0.0
        for installation in INSTALLATIONS:
            new_params_by_installation[installation] = _load_cached_params(output_dir, installation)
            summary["installations"][installation] = {
                "installation": installation,
                "source": "cached",
                "params_path": str(_ivp_params_path(output_dir, installation)),
            }
    else:
        if args.skip_optuna_if_cached and not cached_available:
            summary["cache_miss"] = True
        # Size the Optuna budget from the measured single-trial IVP cost (Pitfall 1).
        seconds_per_trial = args.seconds_per_trial
        if seconds_per_trial is None:
            raise SystemExit(
                "Refusing to launch the staged Optuna run without a measured --seconds-per-trial. "
                "Run examples/measure_ivp_trial_cost.py (full 12-period) first and pass its value."
            )
        trials = args.trials if args.trials is not None else _size_trials(seconds_per_trial)
        projected = _project_total_seconds(trials, seconds_per_trial)
        summary["mode"] = "recalibrated"
        summary["seconds_per_trial"] = seconds_per_trial
        summary["trials"] = trials
        summary["projected_wall_time_seconds"] = projected
        summary["projected_wall_time_minutes"] = projected / 60.0

        if projected > _BUDGET_SECONDS:
            summary["budget_exceeded"] = True
            print(json.dumps(summary, indent=2, sort_keys=True))
            raise SystemExit(
                f"EXECUTION BLOCKED: projected wall-time {projected / 60.0:.1f} min exceeds the "
                f"{_BUDGET_SECONDS / 60.0:.0f} min budget at trials={trials}, "
                f"seconds_per_trial={seconds_per_trial:.1f}."
            )

        run_start = time.perf_counter()
        for installation in INSTALLATIONS:
            new_params, meta = _recalibrate_installation(
                installation,
                records_root=records_root,
                output_dir=output_dir,
                trials=trials,
                max_periods=args.max_periods,
                period_days=args.period_days,
                stride_days=args.stride_days,
                ivp_options=ivp_options,
            )
            new_params_by_installation[installation] = new_params
            summary["installations"][installation] = meta
        summary["actual_wall_time_seconds"] = time.perf_counter() - run_start

    # Explicit-path degradation regression (Task 2): explicit-vs-explicit OOS RMSE.
    degradation: dict[str, Any] = {}
    for installation in INSTALLATIONS:
        project = load_project(Path(f"projects/greenlight_{installation.lower()}_bleiswijk/project.json"))
        baseline_params = _profile_parameters(project)
        degradation[installation] = _explicit_degradation(
            installation,
            records_root=records_root,
            baseline_params=baseline_params,
            new_params=new_params_by_installation[installation],
            period_days=args.period_days,
            stride_days=args.stride_days,
            max_periods=args.max_periods,
        )

    degradation_path = output_dir / "ivp_explicit_degradation.json"
    output_dir.mkdir(parents=True, exist_ok=True)
    degradation_path.write_text(json.dumps(degradation, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    summary["explicit_degradation_path"] = str(degradation_path)
    summary["within_15pct"] = {inst: degradation[inst]["within_15pct"] for inst in INSTALLATIONS}

    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0 if all(degradation[inst]["within_15pct"] for inst in INSTALLATIONS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
