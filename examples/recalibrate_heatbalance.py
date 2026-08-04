"""Formal staged recalibration including the screen-insulation heat-balance knob.

Drives ``calibrate_greenlight_multi_period(backend="optuna-staged")`` with
``envelope_screen_insulation_factor`` now in the thermal_ventilation stage
(the heat-balance milestone notes (internal) mechanism #3). Runs per installation, writes
the recalibrated parameter set + reliability assessment as JSON artifacts, and
reports the achievable ``period_pass_fraction`` and mean/worst air-temperature
level bias against the baseline ``measured_replay`` profile.

Defaults to the explicit path (``--solver fixed``); fixed↔IVP parity means the
fitted parameters transfer to the adaptive solver. optuna/scipy are imported
lazily by the calibration/solver layers, so this module imports without them.

Recorded finding (see the doc): the formal recalibration does not beat baseline on
the metrics that matter — ``period_pass_fraction >= 0.65`` is structurally
unattainable by lumped-model tuning — so this driver is for reproducing that
result, not for promoting a set into ``projects/*/project.json``.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from statistics import mean
from typing import Any

from greenflux.analysis.greenlight_periods import split_greenlight_records_into_periods
from greenflux.analysis.greenlight_validation import (
    GreenLightCalibrationParameters,
    simulate_greenlight_open_loop,
)
from greenflux.analysis.multiperiod_calibration import calibrate_greenlight_multi_period
from greenflux.analysis.optimization import OptunaOptimizationOptions
from greenflux.analysis.reliability import GREENLIGHT_SHORT_REPLAY_RELIABILITY_THRESHOLDS
from greenflux.io.calibration_data import load_greenlight_raw_records
from greenflux.projects.schema import GreenhouseProject
from greenflux.projects.store import load_project

# Per-window state-accuracy limits (the reliability gate's per-metric mean bounds).
_PERIOD_PASS_LIMITS = {
    "air_temperature_c": 3.0,
    "relative_humidity_percent": 10.0,
    "vapour_pressure_pa": 400.0,
    "co2_ppm": 280.0,
}
# CO2 setpoint dosing gain is per-installation: HPS benefits, LED over-doses at any
# positive gain (see the uncertainty and residual-diagnostics notes (internal)).
_CO2_SETPOINT_GAIN = {"HPS": 0.03, "LED": 0.0}


def _profile_parameters(project: GreenhouseProject, name: str = "measured_replay") -> GreenLightCalibrationParameters:
    profile = project.calibration_profile(name)
    return GreenLightCalibrationParameters(
        **{field: getattr(profile, field) for field in GreenLightCalibrationParameters.__dataclass_fields__}
    )


def _period_pass_and_bias(
    parameters: GreenLightCalibrationParameters,
    periods: tuple,
    *,
    project: GreenhouseProject,
    installation: str,
) -> dict[str, float]:
    """Fraction of windows passing all state metrics, plus mean/worst T level bias."""
    gain = _CO2_SETPOINT_GAIN.get(installation.upper(), 0.0)
    kwargs = {field: getattr(parameters, field) for field in GreenLightCalibrationParameters.__dataclass_fields__}
    passed = 0
    biases = []
    for period_records in periods:
        result = simulate_greenlight_open_loop(
            period_records,
            installation=installation,
            project=project,
            co2_setpoint_gain_mg_m2_s_per_ppm=gain,
            **kwargs,
        )
        if all(result.metrics[key].rmse <= limit for key, limit in _PERIOD_PASS_LIMITS.items()):
            passed += 1
        biases.append(mean(s.simulated_air_temperature_c - s.measured_air_temperature_c for s in result.samples))
    return {
        "period_pass_fraction": passed / len(periods),
        "period_pass_count": passed,
        "period_count": len(periods),
        "mean_air_temperature_bias_c": mean(biases),
        "worst_abs_air_temperature_bias_c": max(abs(b) for b in biases),
    }


def _recalibrate_installation(
    installation: str,
    *,
    data_root: Path,
    project_path: Path,
    period_days: float,
    stride_days: float,
    max_periods: int,
    trials: int,
    sampler_seed: int,
    use_ivp: bool,
) -> dict[str, Any]:
    project = load_project(str(project_path))
    baseline = _profile_parameters(project)
    records = load_greenlight_raw_records(str(data_root), installation=installation, limit=None)
    periods = split_greenlight_records_into_periods(
        records, period_days=period_days, stride_days=stride_days, max_periods=max_periods
    )

    ivp_options = None
    if use_ivp:
        from greenflux.simulators.scipy import ScipyIVPOptions

        ivp_options = ScipyIVPOptions(method="RK45", relative_tolerance=1e-6, absolute_tolerance=1e-9)

    result = calibrate_greenlight_multi_period(
        records,
        baseline,
        installation=installation,
        period_days=period_days,
        stride_days=stride_days,
        max_periods=max_periods,
        backend="optuna-staged",
        optuna_options=OptunaOptimizationOptions(trials=trials, sampler_seed=sampler_seed),
        reliability_thresholds=GREENLIGHT_SHORT_REPLAY_RELIABILITY_THRESHOLDS,
        project=project,
        ivp_options=ivp_options,
    )
    return {
        "installation": installation,
        "result": result,
        "baseline_metrics": _period_pass_and_bias(baseline, periods, project=project, installation=installation),
        "recalibrated_metrics": _period_pass_and_bias(result.parameters, periods, project=project, installation=installation),
        "baseline_parameters": baseline,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path("data/raw/greenlight_led_hps"))
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/calibration"))
    parser.add_argument("--installations", nargs="+", default=["HPS", "LED"])
    parser.add_argument("--period-days", type=float, default=1.0)
    parser.add_argument("--stride-days", type=float, default=8.0)
    parser.add_argument("--max-periods", type=int, default=12)
    parser.add_argument("--trials", type=int, default=15)
    parser.add_argument("--sampler-seed", type=int, default=7)
    parser.add_argument("--solver", choices=("fixed", "ivp"), default="fixed")
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    exit_code = 0
    for installation in args.installations:
        block = _recalibrate_installation(
            installation,
            data_root=args.data_root,
            project_path=Path(f"projects/greenlight_{installation.lower()}_bleiswijk/project.json"),
            period_days=args.period_days,
            stride_days=args.stride_days,
            max_periods=args.max_periods,
            trials=args.trials,
            sampler_seed=args.sampler_seed,
            use_ivp=args.solver == "ivp",
        )
        result = block["result"]
        out_path = args.output_dir / f"heatbalance_params_{installation.lower()}.json"
        out_path.write_text(json.dumps(result.as_dict(), indent=2, sort_keys=True) + "\n", encoding="utf-8")

        base_m, new_m = block["baseline_metrics"], block["recalibrated_metrics"]
        base_p, new_p = block["baseline_parameters"], result.parameters
        print(f"\n===== {installation} =====")
        print(f"  score {result.score_history[0][1]:.3f} -> {result.score:.3f}  reliability_accepted={result.reliability_assessment.accepted}")
        print(f"  baseline : period_pass={base_m['period_pass_count']}/{base_m['period_count']} "
              f"meanTerr={base_m['mean_air_temperature_bias_c']:+.2f} worst|Terr|={base_m['worst_abs_air_temperature_bias_c']:.2f}")
        print(f"  recalib  : period_pass={new_m['period_pass_count']}/{new_m['period_count']} "
              f"meanTerr={new_m['mean_air_temperature_bias_c']:+.2f} worst|Terr|={new_m['worst_abs_air_temperature_bias_c']:.2f}")
        print(f"  thermal  : screen {base_p.envelope_screen_insulation_factor:.3f}->{new_p.envelope_screen_insulation_factor:.3f}  "
              f"pipe {base_p.pipe_heat_transfer_multiplier:.3f}->{new_p.pipe_heat_transfer_multiplier:.3f}  "
              f"U {base_p.effective_envelope_u_w_m2_k:.3f}->{new_p.effective_envelope_u_w_m2_k:.3f}")
        print(f"  artifact : {out_path}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
