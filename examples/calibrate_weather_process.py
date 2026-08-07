"""Calibrate the weather process and attribute its heating-degree-day spread.

RESULT
------
**CALIBRATED, with a stagewise-floor finding.** The model's within-season noise alone has HDD CV
**0.050855**, exceeding the declared interannual target **0.047000** before any season factor is
added.

    sigma       cv_total   cv_season_only   cv_stagewise_only
     0.00        0.050855          0.000000            0.050855
     0.10        0.052517          0.013405            0.050855
     0.25        0.060476          0.033395            0.050855
     0.35        0.068438          0.046724            0.050855
     0.50        0.082833          0.066705            0.050855
     1.00        0.139900          0.132728            0.050855
     2.00        0.261939          0.261139            0.050855

    stagewise floor at sigma=0: 0.0508552368 against 0.047; exceeds=True
    calibrated season sigma: 0.3521728515625 C (0.352 C rounded)
    achieved season-only CV: 0.0470136206

The share of forecast spread attributable to the season factor declines as observations consume
the prior. Every additivity control passes its fixed 0.05 tolerance:

    replan day   season share   control residual   passed
         0          0.455611         0.007712       True
        14          0.407039         0.003049       True
        28          0.336589         0.006983       True
        56          0.202638         0.014431       True

Phase 5 handoff: sensitivity sigmas are ``[0.0, 0.3521728515625, 1.0, 2.0]``.
Phase 5 handoff: both arms must use the same sampler; otherwise R6 measures sampler-plus-planner.
Phase 5 handoff: resolve ``_forecast_center`` mean-shift double-counting and the ``path=None`` call
sites at ``runners.py:411`` and ``runners.py:647`` before integrating the process.

Nothing here is wired into a study. ``sample_scenarios`` remains the only sampler any study runs
until Phase 4 changes ``_sample_planning_scenarios`` and its call sites. This is a deliberate scope
boundary, and Phase 4 opens on it.

The declared 4.7 % target describes interannual dispersion: variation between seasons. It is
therefore calibrated against the season component. Reading it as total ensemble spread would mix
between-season variation with within-season AR(1) noise and is infeasible on this instance because
the stagewise floor already exceeds the target.

That floor is a finding: the model's within-season day-to-day noise alone produces more
heating-degree-day dispersion than a decade of winters is claimed to. The season share is not a
bound on what an affine rule can achieve. Temperature, light, and CO2 are first-stage levers in
``stochastic_planning.py:175-177``; an affine rule adds control adaptivity that is absent today.

Phase 3 has no separate realized path, so the share curve advances with the base as both observed
and expected weather. ``offset_hat`` stays at its prior while the observation count grows. The
curve measures how remaining uncertainty shrinks, not how an estimated season offset moves.

Usage: .venv/bin/python examples/calibrate_weather_process.py [--output PATH]
"""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import replace
from pathlib import Path

import numpy as np

from greenflux.analysis.scenarios import (
    PeriodWeather,
    aggregate_weather_to_periods,
    estimate_weather_variability,
)
from greenflux.analysis.weather_process import WeatherProcess, WeatherProcessState
from greenflux.studies.params import PlanningStudyParams
from greenflux.studies.planning_common import _resolve_project, _resolve_weather


STUDY_PATH = Path("studies/offtake_two_layer/study.json")
DEFAULT_OUTPUT_PATH = Path("outputs/planning/weather_process.json")
PROJECT_ID = "greenlight_led_bleiswijk"
N_SCENARIOS = 4000
SEED = 7
SEASON_SIGMAS_C = (0.0, 0.1, 0.25, 0.35, 0.5, 1.0, 2.0)
REPLAN_DAYS = (0, 14, 28, 56)

# External assumption with no source in this repository; calibrated to, not verified here.
HDD_CV_TARGET = 0.047
CALIBRATION_BRACKET_C = (0.0, 5.0)
CALIBRATION_RELATIVE_TOLERANCE = 1e-3
CALIBRATION_MAX_ITERATIONS = 60
REFERENCE_RELATIVE_TOLERANCE = 0.10
REFERENCE_CV_TOTAL = {0.0: 0.0495, 2.0: 0.262}
CONTROL_RESIDUAL_TOLERANCE = 0.05


def _instance() -> tuple[PlanningStudyParams, tuple[PeriodWeather, ...]]:
    """Load exactly the project, forcing, and 112-day slice used by the off-take study."""

    study = json.loads(STUDY_PATH.read_text())
    p = PlanningStudyParams.from_mapping(study["params"])
    project = _resolve_project(PROJECT_ID, projects_root="projects")
    weather = _resolve_weather(project, data_root="data/raw", forcing_source=p.forcing_source)
    periods = aggregate_weather_to_periods(weather, period_days=1.0)
    days = periods[p.start_day_offset : p.start_day_offset + p.horizon_days]
    if len(days) < p.horizon_days:
        raise ValueError(
            f"weather provides {len(days)} usable study days; {p.horizon_days} are required"
        )
    return p, tuple(days)


def _process(
    p: PlanningStudyParams,
    *,
    temperature_daily_sigma_c: float,
    temperature_season_sigma_c: float,
    solar_relative_sigma: float,
) -> WeatherProcess:
    """Construct the process with the study's unchanged sampler parameters."""

    return WeatherProcess(
        temperature_ar1_rho=p.temperature_ar1_rho,
        temperature_daily_sigma_c=temperature_daily_sigma_c,
        temperature_season_sigma_c=temperature_season_sigma_c,
        solar_relative_sigma=solar_relative_sigma,
        solar_season_sigma=p.solar_season_sigma,
        gas_price_mean=p.gas_price_mean,
        gas_price_sigma_log=0.0,
        spot_price_mean=None,
        spot_price_sigma_log=0.0,
        forecast_day1_sigma_c=p.forecast_day1_sigma_c,
    )


def _hdd(ensemble, *, base_temperature_c: float) -> np.ndarray:
    """Return one cumulative heating-degree-day value per sampled scenario."""

    return np.asarray(
        [
            sum(max(0.0, base_temperature_c - value) for value in scenario.period_outdoor_temperature_c)
            for scenario in ensemble
        ],
        dtype=float,
    )


def _sample_hdd(
    process: WeatherProcess,
    state: WeatherProcessState,
    *,
    base_periods: tuple[PeriodWeather, ...],
    base_temperature_c: float,
    forecast_skill_days: float,
) -> np.ndarray:
    """Draw the fixed-seed ensemble through Plan 03-01's public sampler and reduce it to HDD."""

    ensemble = process.sample_ensemble(
        state,
        base_periods=base_periods,
        n_scenarios=N_SCENARIOS,
        seed=SEED,
        forecast_skill_days=forecast_skill_days,
    )
    return _hdd(ensemble, base_temperature_c=base_temperature_c)


def _cv(values: np.ndarray) -> float:
    """Population coefficient of variation, with zero returned for a zero mean."""

    mean = float(np.mean(values))
    return 0.0 if mean == 0.0 else float(np.std(values) / mean)


def _ablation_ensembles(
    process: WeatherProcess,
    state: WeatherProcessState,
    *,
    base_periods: tuple[PeriodWeather, ...],
    base_temperature_c: float,
    forecast_skill_days: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Draw total, season-only, and stagewise-only HDD ensembles with common random numbers."""

    total_hdd = _sample_hdd(
        process,
        state,
        base_periods=base_periods,
        base_temperature_c=base_temperature_c,
        forecast_skill_days=forecast_skill_days,
    )

    # Freeze the posterior season uncertainty as a new prior for this ablation. Reusing ``state``
    # with a zero observation sigma would collapse it after one observation, which would remove
    # the uncertainty being attributed rather than only remove the daily component.
    remaining_season_sigma_c = process.remaining_season_sigma_c(state)
    season_process = replace(
        process,
        temperature_daily_sigma_c=0.0,
        temperature_season_sigma_c=remaining_season_sigma_c,
        forecast_day1_sigma_c=0.0,
    )
    season_state = season_process.initial_state(day_index=state.day_index)
    season_hdd = _sample_hdd(
        season_process,
        season_state,
        base_periods=base_periods,
        base_temperature_c=base_temperature_c,
        forecast_skill_days=forecast_skill_days,
    )

    stagewise_process = replace(process, temperature_season_sigma_c=0.0)
    stagewise_state = replace(
        state,
        temperature_season_offset_c=0.0,
        temperature_residual_sum_c=0.0,
    )
    stagewise_hdd = _sample_hdd(
        stagewise_process,
        stagewise_state,
        base_periods=base_periods,
        base_temperature_c=base_temperature_c,
        forecast_skill_days=forecast_skill_days,
    )
    return total_hdd, season_hdd, stagewise_hdd


def _variance_split(
    total_hdd: np.ndarray,
    season_hdd: np.ndarray,
    stagewise_hdd: np.ndarray,
) -> dict:
    """Measure component variances, season share, and the additivity control."""

    var_total = float(np.var(total_hdd))
    var_season = float(np.var(season_hdd))
    var_stagewise = float(np.var(stagewise_hdd))
    component_total = var_season + var_stagewise
    if var_total == 0.0:
        share = 0.0
        residual = 0.0
        control_passed = False
    else:
        share = var_season / component_total if component_total > 0.0 else 0.0
        residual = abs(var_total - component_total) / var_total
        control_passed = residual <= CONTROL_RESIDUAL_TOLERANCE
    return {
        "var_total": var_total,
        "var_season": var_season,
        "var_stagewise": var_stagewise,
        "season_share": share,
        "control_residual": residual,
        "control_tolerance": CONTROL_RESIDUAL_TOLERANCE,
        "control_passed": control_passed,
    }


def _spread_table(
    p: PlanningStudyParams,
    days: tuple[PeriodWeather, ...],
    *,
    temperature_daily_sigma_c: float,
    solar_relative_sigma: float,
) -> list[dict]:
    """Sweep the season sigma and record total plus both temperature ablations."""

    rows = []
    for season_sigma_c in SEASON_SIGMAS_C:
        process = _process(
            p,
            temperature_daily_sigma_c=temperature_daily_sigma_c,
            temperature_season_sigma_c=season_sigma_c,
            solar_relative_sigma=solar_relative_sigma,
        )
        total, season, stagewise = _ablation_ensembles(
            process,
            process.initial_state(),
            base_periods=days,
            base_temperature_c=p.base_temperature_c,
            forecast_skill_days=p.forecast_skill_days,
        )
        rows.append(
            {
                "temperature_season_sigma_c": season_sigma_c,
                "mean_hdd": float(np.mean(total)),
                "cv_total": _cv(total),
                "cv_season_only": _cv(season),
                "cv_stagewise_only": _cv(stagewise),
            }
        )
    return rows


def _calibrate_season(
    p: PlanningStudyParams,
    days: tuple[PeriodWeather, ...],
    *,
    solar_relative_sigma: float,
) -> dict:
    """Bisect season sigma until the season-only HDD CV reproduces the declared target."""

    def evaluate(sigma_c: float) -> float:
        process = replace(
            _process(
                p,
                temperature_daily_sigma_c=0.0,
                temperature_season_sigma_c=sigma_c,
                solar_relative_sigma=solar_relative_sigma,
            ),
            # Match _ablation_ensembles' season-only arm: zero the day-1 forecast error so the
            # calibrated season-only CV is directly comparable to the spread table's
            # cv_season_only. Keeping forecast_day1_sigma_c here would mix a transient/stagewise
            # error into the season component and the two definitions would drift apart.
            forecast_day1_sigma_c=0.0,
        )
        values = _sample_hdd(
            process,
            process.initial_state(),
            base_periods=days,
            base_temperature_c=p.base_temperature_c,
            forecast_skill_days=p.forecast_skill_days,
        )
        return _cv(values)

    low, high = CALIBRATION_BRACKET_C
    low_cv, high_cv = evaluate(low), evaluate(high)
    record = {
        "target_cv": HDD_CV_TARGET,
        "target_description": "external interannual heating-degree-day dispersion assumption",
        "verified_from_repository_data": False,
        "calibrated_against": "season_component",
        "why": (
            "Interannual dispersion is variation between seasons, which the season factor "
            "represents. Total spread also contains within-season AR(1) noise."
        ),
        "alternative_total_spread_reading": (
            "Infeasible on this instance because the stagewise-only floor already exceeds the "
            "target."
        ),
        "bracket_temperature_season_sigma_c": [low, high],
        "bracket_cv_season_only": [low_cv, high_cv],
        "relative_tolerance": CALIBRATION_RELATIVE_TOLERANCE,
        "max_iterations": CALIBRATION_MAX_ITERATIONS,
    }
    if not low_cv <= HDD_CV_TARGET <= high_cv:
        record.update(
            {
                "root_bracketed": False,
                "solved_temperature_season_sigma_c": None,
                "achieved_cv_season_only": None,
                "iterations": 0,
            }
        )
        return record

    achieved = low_cv
    iterations = 0
    for iterations in range(1, CALIBRATION_MAX_ITERATIONS + 1):
        midpoint = 0.5 * (low + high)
        achieved = evaluate(midpoint)
        if abs(achieved - HDD_CV_TARGET) / HDD_CV_TARGET <= CALIBRATION_RELATIVE_TOLERANCE:
            low = high = midpoint
            break
        if achieved < HDD_CV_TARGET:
            low = midpoint
        else:
            high = midpoint
    solved = 0.5 * (low + high)
    if low != high:
        achieved = evaluate(solved)
    record.update(
        {
            "root_bracketed": True,
            "solved_temperature_season_sigma_c": solved,
            "achieved_cv_season_only": achieved,
            "iterations": iterations,
        }
    )
    return record


def _share_curve(
    p: PlanningStudyParams,
    days: tuple[PeriodWeather, ...],
    *,
    temperature_daily_sigma_c: float,
    temperature_season_sigma_c: float,
    solar_relative_sigma: float,
) -> list[dict]:
    """Measure the remaining component split after 0, 14, 28, and 56 base observations."""

    process = _process(
        p,
        temperature_daily_sigma_c=temperature_daily_sigma_c,
        temperature_season_sigma_c=temperature_season_sigma_c,
        solar_relative_sigma=solar_relative_sigma,
    )
    state = process.initial_state()
    rows = []
    for day in range(max(REPLAN_DAYS) + 1):
        if day in REPLAN_DAYS:
            remaining = days[day:]
            total, season, stagewise = _ablation_ensembles(
                process,
                state,
                base_periods=remaining,
                base_temperature_c=p.base_temperature_c,
                forecast_skill_days=p.forecast_skill_days,
            )
            row = {
                "replan_day": day,
                "remaining_days": len(remaining),
                "n_observed": state.n_observed,
                "offset_hat_temperature_c": state.temperature_season_offset_c,
                "observation_equals_base": True,
                "interpretation": (
                    "Remaining uncertainty after this observation count; the estimate itself "
                    "does not move because Phase 3 has no separate realized path."
                ),
            }
            row.update(_variance_split(total, season, stagewise))
            rows.append(row)
        if day < max(REPLAN_DAYS):
            observed = days[day]
            state = process.advance(
                state,
                observed_temperature_c=observed.mean_outdoor_temperature_c,
                observed_solar_mol_m2_day=observed.solar_light_sum_mol_m2_day,
                base=observed,
            )
    return rows


def _reference_mismatches(spread_table: list[dict]) -> list[str]:
    """Return planning-time reference departures beyond the fixed 10 % relative gate."""

    rows = {row["temperature_season_sigma_c"]: row for row in spread_table}
    mismatches = []
    for sigma_c, reference in REFERENCE_CV_TOTAL.items():
        measured = rows[sigma_c]["cv_total"]
        relative = abs(measured - reference) / reference
        if relative > REFERENCE_RELATIVE_TOLERANCE:
            mismatches.append(
                f"sigma={sigma_c}: cv_total={measured} differs from reference={reference} "
                f"by {relative:.3%}"
            )
    return mismatches


def _payload(
    p: PlanningStudyParams,
    days: tuple[PeriodWeather, ...],
    *,
    temperature_daily_sigma_c: float,
    solar_relative_sigma: float,
) -> dict:
    """Assemble the complete deterministic calibration and Phase 5 handoff record."""

    corrected_daily_sigma_c = temperature_daily_sigma_c / math.sqrt(
        1.0 - p.temperature_ar1_rho
    )
    spread_table = _spread_table(
        p,
        days,
        temperature_daily_sigma_c=temperature_daily_sigma_c,
        solar_relative_sigma=solar_relative_sigma,
    )
    stagewise_row = spread_table[0]
    corrected_process = _process(
        p,
        temperature_daily_sigma_c=corrected_daily_sigma_c,
        temperature_season_sigma_c=0.0,
        solar_relative_sigma=solar_relative_sigma,
    )
    corrected_hdd = _sample_hdd(
        corrected_process,
        corrected_process.initial_state(),
        base_periods=days,
        base_temperature_c=p.base_temperature_c,
        forecast_skill_days=p.forecast_skill_days,
    )
    stagewise_floor = {
        "target_cv": HDD_CV_TARGET,
        "cv_stagewise_only": stagewise_row["cv_stagewise_only"],
        "exceeds_target": stagewise_row["cv_stagewise_only"] >= HDD_CV_TARGET,
        "finding": (
            "The model's within-season day-to-day noise alone produces more heating-degree-day "
            "dispersion than a decade of winters is claimed to. Either the quantities are not "
            "comparable or the daily variability is too large."
        ),
        "as_consumed": {
            "temperature_daily_sigma_c": temperature_daily_sigma_c,
            "cv_stagewise_only": stagewise_row["cv_stagewise_only"],
        },
        "ar1_marginal_corrected": {
            "temperature_daily_sigma_c": corrected_daily_sigma_c,
            "cv_stagewise_only": _cv(corrected_hdd),
        },
    }
    calibration = _calibrate_season(
        p,
        days,
        solar_relative_sigma=solar_relative_sigma,
    )
    blockers = _reference_mismatches(spread_table)
    if not calibration["root_bracketed"]:
        blockers.append(
            "season-only root is not bracketed by [0.0, 5.0]; endpoint CVs are recorded"
        )

    share_curve = []
    solved = calibration["solved_temperature_season_sigma_c"]
    if solved is not None and not blockers:
        share_curve = _share_curve(
            p,
            days,
            temperature_daily_sigma_c=temperature_daily_sigma_c,
            temperature_season_sigma_c=solved,
            solar_relative_sigma=solar_relative_sigma,
        )

    phase_5_handoff = {
        "sensitivity_sigmas": [0.0, solved, 1.0, 2.0],
        "sensitivity_reason": (
            "Report R6 across this range rather than one point: the calibrated value derives "
            "from an unsourced target and asymmetric 95/19 per-kg penalties make hedging cost "
            "scale with spread. The 0.0 arm falsifies season-factor-only learning claims."
        ),
        "both_arms_same_sampler": True,
        "both_arms_same_sampler_reason": (
            "R6 is a paired difference between planning modes. If only the affine arm uses "
            "WeatherProcess, the result measures sampler-plus-planner. sample_scenarios remains "
            "the reproducibility anchor for published runs, not one arm of R6."
        ),
        "forecast_center_double_count_risk": True,
        "forecast_center_double_count_reason": (
            "blend_forecast_center already re-centres the base on the realized path while "
            "sample_forward applies the learned offset_hat at full strength at every lead "
            "(it is no longer skill-ramped). Phase 4 must choose one so an observation does "
            "not move the mean twice."
        ),
        "day0_persistence_point_risk": True,
        "day0_persistence_point_reason": (
            "At n_observed > 0 under forecast skill, sample_forward's first forecast day is a "
            "persistence point with zero cross-scenario variance — a declared approximation "
            "(docstring) pinned by test_a_carried_state_day_zero_is_a_persistence_point_under_skill. "
            "Phase 5's R6 near-term hedging should treat day-0 spread as a lower bound, not a "
            "measured one."
        ),
        "path_none_call_sites": [
            "src/greenflux/studies/runners.py:411",
            "src/greenflux/studies/runners.py:647",
        ],
        "path_none_reason": (
            "make_plan_remaining(stochastic) receives no path at these sites; without explicit "
            "handling the process never advances and silently degenerates to the incumbent."
        ),
    }
    payload = {
        "provenance": {
            "generated_by": "examples/calibrate_weather_process.py",
            "study": str(STUDY_PATH),
            "project_id": PROJECT_ID,
            "phase": "03-stagewise-weather-process",
            "plan": "03-02",
            "requirements": ["R2", "R3"],
            "horizon_days": len(days),
            "start_day_offset": p.start_day_offset,
            "n_scenarios": N_SCENARIOS,
            "seed": SEED,
            "base_temperature_c": p.base_temperature_c,
            "forecast_skill_days": p.forecast_skill_days,
        },
        "estimated_from_data": {
            "temperature_daily_sigma_c_diff_based": temperature_daily_sigma_c,
            "solar_relative_sigma": solar_relative_sigma,
            "temperature_daily_sigma_c_consumed_as_marginal": temperature_daily_sigma_c,
            "temperature_daily_sigma_c_ar1_marginal_corrected": corrected_daily_sigma_c,
            "ar1_rho": p.temperature_ar1_rho,
            "diff_based_to_marginal_scaling": 1.0 / math.sqrt(1.0 - p.temperature_ar1_rho),
        },
        "spread_table": spread_table,
        "stagewise_floor": stagewise_floor,
        "hdd_cv_target": calibration,
        "season_share_over_season": share_curve,
        "phase_5_handoff": phase_5_handoff,
        "status": "BLOCKED" if blockers else "CALIBRATED",
        "caveats": [
            "1. The 4.7 % target is an external assumption with no source in this repository, "
            "which holds 113 weather days and only one partial season. Calibration reproduces "
            "the target; it does not verify it.",
            "2. Calibration uses the season component because interannual dispersion is "
            "between-season variation. Under a total-spread reading the target is infeasible "
            "because the stagewise floor already exceeds it; both readings are recorded.",
            "3. Season share is not a bound on affine-rule value. Temperature, light, and CO2 "
            "are first-stage levers today (stochastic_planning.py:175-177), so an affine rule "
            "adds adaptivity whose value is not limited by weather predictability.",
            "4. offset_hat is pinned at its prior because Phase 3 has no realized path. The curve "
            "describes shrinking remaining uncertainty with observation count, not movement of "
            "the estimate.",
            "5. estimate_weather_variability returns std(diff)/sqrt(2), which under AR(1) equals "
            "sigma*sqrt(1-rho), or 0.548*sigma at rho=0.7. Both samplers consume it as marginal "
            "sd, understating stagewise sd by about 1.83x. The floor is reported under both "
            "scalings without changing scenarios.py.",
            "6. Heating degree days clip at max(0, base-T), and 23 of 112 base days exceed the "
            "10 C base. Component variances therefore need not add exactly; a small control "
            "residual is partly a clipping artefact, not proof of independence.",
            "7. The fixed 4,000-scenario ensemble has Monte Carlo error. Common seeds reduce "
            "comparison noise, but the displayed values are estimates rather than identities.",
            "8. advance floors zero solar observations at the smallest positive float "
            "(2^-1022, the smallest normal double), so a single genuinely 0-solar realized day in "
            "Phase 4 contributes a log-ratio near -710 and would dominate the solar season "
            "estimate. Phase 3 never hits this because the observation equals the base; the "
            "realized path Phase 4 feeds in may.",
        ],
    }
    if blockers:
        payload["blocked_reasons"] = blockers
    failed_controls = [
        row["replan_day"] for row in share_curve if not row["control_passed"]
    ]
    if failed_controls:
        payload["caveats"].append(
            "8. The additivity control exceeds its declared tolerance at replan days "
            f"{failed_controls}; shares remain reported beside the failed controls."
        )
    return payload


def _print_report(payload: dict) -> None:
    """Print the spread table, floor, calibrated sigma, and share curve."""

    print("Phase 3 weather-process calibration")
    print("")
    print(
        f"  {'sigma':>7} {'mean HDD':>11} {'cv_total':>10} "
        f"{'cv_season':>11} {'cv_stagewise':>13}"
    )
    for row in payload["spread_table"]:
        print(
            f"  {row['temperature_season_sigma_c']:>7.2f} {row['mean_hdd']:>11.3f} "
            f"{row['cv_total']:>10.6f} {row['cv_season_only']:>11.6f} "
            f"{row['cv_stagewise_only']:>13.6f}"
        )
    floor = payload["stagewise_floor"]
    print("")
    print(
        f"  stagewise floor: {floor['cv_stagewise_only']:.6f} vs "
        f"target {floor['target_cv']:.6f}; exceeds={floor['exceeds_target']}"
    )
    target = payload["hdd_cv_target"]
    if target["solved_temperature_season_sigma_c"] is not None:
        print(
            f"  calibrated season sigma: {target['solved_temperature_season_sigma_c']:.6f} C "
            f"-> cv_season_only={target['achieved_cv_season_only']:.6f}"
        )
    print("")
    print("  remaining season share")
    for row in payload["season_share_over_season"]:
        print(
            f"    day {row['replan_day']:>2}: share={row['season_share']:.6f} "
            f"control_residual={row['control_residual']:.6f} "
            f"passed={row['control_passed']}"
        )
    for reason in payload.get("blocked_reasons", []):
        print(f"  BLOCKED: {reason}")
    print(f"  status: {payload['status']}")


def main() -> int:
    """Run the deterministic analysis and return zero only for a calibrated artifact."""

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    args = parser.parse_args()

    p, days = _instance()
    temperature_daily_sigma_c, solar_relative_sigma = estimate_weather_variability(days)
    payload = _payload(
        p,
        days,
        temperature_daily_sigma_c=temperature_daily_sigma_c,
        solar_relative_sigma=solar_relative_sigma,
    )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")
    _print_report(payload)
    print(f"  written to {args.output}")
    return 0 if payload["status"] == "CALIBRATED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
