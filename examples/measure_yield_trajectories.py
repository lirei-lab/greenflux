"""Phase 2 measured base — the plant's yield trajectories, and the differenced daily-form verdict.

The measured yield response is not persisted anywhere in this repository:
``studies/planning_common.py::_measure_yield_response`` computes it in memory during a study run,
fits a :class:`~greenflux.analysis.yield_response.YieldResponse`, and throws the raw runs away.
That is why Phase 1's convexity gate had to substitute a synthetic saturating family, and it is the
single largest declared limit on its ``NON_CONVEX`` verdict. This script measures the plant on the
instance ``studies/offtake_two_layer/study.json`` declares and writes the raw runs to a git-tracked
artifact, so Phase 8 can reuse them without re-measuring.

Three measurements, one simulator budget:

* **Six constant-lamp trajectories** at the study's own levels, one forward run each, in parallel.
* **The differenced per-day curves**, obtained for free from those runs (see below).
* **Three varying profiles at matched total lamp energy** — the only trajectories on which the
  cumulative and per-day surrogate forms can be told apart for a planner's purposes, because on a
  constant-level run the daily gains telescope to the cumulative curve exactly.

RESULT
------
**The per-day form is NOT concave on the real plant: 19 of 112 daily curves are non-concave,
against 0 of 112 for the cumulative control.** Measured on ``studies/offtake_two_layer``
(``greenlight_led_bleiswijk``, 112 days from offset 0), 4 min 07 s wall clock on 16 cores.

    lamp W/m2   lamp mol   final kg/m2   marginal vs 0 W (kg/mol)
          0.0        0.0      0.063658   --
         24.0      537.6      0.251949   3.502434e-04
         48.0     1075.2      0.346446   2.630101e-04
         72.0     1612.8      0.404570   2.113792e-04
         96.0     2150.4      0.441910   1.758984e-04
        120.0     2688.0      0.464562   1.491459e-04

The marginal return falls 2.35x across the lamp range on this 112-day season, and 7.3x against the
first arm's own increment — the saturation that motivated the concave surrogate in the first place.

    varying profiles, 6720 W-days of lamp energy each
        constant      [0-112d @ 60W]                    0.378765 kg/m2
        front_loaded  [0-56d @ 120W] [56-112d @ 0W]     0.269150 kg/m2
        back_loaded   [0-56d @ 0W] [56-112d @ 120W]     0.251814 kg/m2
        path_dependence_bias                            0.504147  (50.4 %)

    concavity, CUMULATIVE form (control)    0 of 112 non-concave
    concavity, DAILY form (decisive)       19 of 112 non-concave
                                           worst relative slope increase 3.527263e+01 on day 97
                                           days 4, 11, 13, 20, 57, 61, 66, 71, 75, 79, 81, 84,
                                                85, 87, 95, 97, 98, 99, 110

**The daily form is refused with magnitude, not marginally.** The worst offending day's marginal
return *rises* by a factor of 35 between consecutive segments — this is not a float-noise reading
near the ``1e-9`` tolerance, and the cumulative control on the identical data is clean at every one
of the 112 days, so it is a property of the differencing rather than of the measurement. The
non-concave days are spread across the season (4 to 110) and concentrate in its second half, which
is the direction the ``(1 − 1/d)²`` argument below predicts: the constraint tightens as ``d`` grows.

The path-dependence bias of 50.4 % reproduces the repository's documented ~58 % on this season and
is the reference scale for any fidelity comparison: three trajectories carrying *identical* total
lamp energy spread by half, so cumulative light is not a sufficient statistic for cumulative yield
and no map from one to the other can do better than that floor.

Why ``daily_form`` is the decisive block
----------------------------------------
Differencing a concave cumulative curve does **not** generally give concave daily curves. With
``L_d(x) = C_d + d·(x − s_d)`` the chain rule gives

    g_d''(x) = d²·f''(L_d) − (d−1)²·f''(L_{d−1})

so concavity of the per-day form requires the plant's curvature to decay **slower** than
``(1 − 1/d)²`` per day, and the constraint tightens as ``d`` grows. Strong saturation decays faster.
Verified at planning time on a family calibrated to the plant's documented ~10x saturation:
**61 of 112 daily curves non-concave against 0 of 112 cumulative**.

If the real plant behaves the same way, the biomass-only reformulation Phase 2 exists to test fails
on its own terms — before any fidelity comparison is run — and Plan 02-03's verdict is settled by
this block alone. Concavity is therefore **reported for both forms, never enforced**: a refusal is a
finding, not a defect to tune away. ``main`` returns ``1`` when either form reports non-concave
days; that is a successful measurement of an uncooperative plant, not an error.

Usage: .venv/bin/python examples/measure_yield_trajectories.py
       .venv/bin/python examples/measure_yield_trajectories.py --horizon 7 --output /tmp/probe.json
"""

from __future__ import annotations

import argparse
import json
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from greenflux.analysis.scenarios import aggregate_weather_to_periods
from greenflux.analysis.yield_response import (
    YieldCurve,
    path_dependence_bias,
    response_from_constant_level_runs,
)
from greenflux.constants import celsius_to_kelvin
from greenflux.control.heating_actuator import HeatingActuator
from greenflux.control.heating_setpoint import ConstantSetpoint
from greenflux.control.pi_controller import PIControllerParameters
from greenflux.projects.builder import (
    GreenhouseUnitWeatherControls,
    greenhouse_unit_weather_input_schedule,
)
from greenflux.simulators.forward import simulate_forward
from greenflux.studies.params import PlanningStudyParams
from greenflux.studies.planning_common import (
    _biomass_kg_m2,
    _build_study_unit,
    _initial_crop_state,
    _resolve_project,
    _resolve_weather,
    _study_calibration_profile,
    _yield_trajectory_worker,
)

DEFAULT_STUDY = Path("studies/offtake_two_layer/study.json")
DEFAULT_PROJECTS_ROOT = Path("projects")
DEFAULT_DATA_ROOT = Path("data/raw")
DEFAULT_OUTPUT = Path("outputs/planning/yield_trajectories.json")

#: The setpoint ``_daily_yield_trajectory`` runs the constant-level arms at. The varying profiles
#: use the same one, so the two families are comparable.
SETPOINT_C = 18.0

#: The matched-total-light experiment: mean lamp power, and the high level the two swinging
#: profiles alternate with zero. ``60 W x 112 d = 6720 W-days`` for all three.
PROFILE_MEAN_LAMP_W_M2 = 60.0
PROFILE_HIGH_LAMP_W_M2 = 120.0

#: Floor for the denominator of a relative slope increase, so a slope that happens to pass through
#: zero cannot manufacture an infinite magnitude. Daily slopes are of order 1e-5 kg/mol, twelve
#: orders above this.
_TINY_SLOPE = 1e-12


# --- study setup ------------------------------------------------------------------------------


def _study_params(study_path: Path) -> tuple[dict, dict]:
    """The study document and its raw ``params`` mapping (kept raw: it is what workers pickle)."""

    document = json.loads(study_path.read_text())
    return document, dict(document["params"])


def _profile_definitions(horizon: int) -> tuple[tuple[str, tuple[tuple[float, float, float], ...]], ...]:
    """Three lamp profiles over ``horizon`` days carrying identical total lamp energy.

    At the study's 112-day horizon the breakpoint is day 56 and every profile integrates to
    ``6720 W-days``. The half point is kept as a float so an odd ``--horizon`` still matches
    exactly rather than silently breaking the experiment's one invariant.
    """

    half = horizon / 2.0
    end = float(horizon)
    return (
        ("constant", ((0.0, end, PROFILE_MEAN_LAMP_W_M2),)),
        ("front_loaded", ((0.0, half, PROFILE_HIGH_LAMP_W_M2), (half, end, 0.0))),
        ("back_loaded", ((0.0, half, 0.0), (half, end, PROFILE_HIGH_LAMP_W_M2))),
    )


def _total_lamp_w_days(segments) -> float:
    return sum((stop - start) * lamp for start, stop, lamp in segments)


# --- the varying-profile measurement ------------------------------------------------------------


def _varying_profile_trajectory(unit, weather, p, t0, segments, horizon, *, project=None):
    """Cumulative biomass at each day boundary under a piecewise-constant lamp profile.

    Follows ``runners.py::step_week``: one ``simulate_forward`` per segment, a fresh schedule and
    heating actuator per segment, and the previous segment's final state carried into the next.
    Segmenting only at profile breakpoints keeps three profiles to five forward runs in total.

    The heating setpoint is :data:`SETPOINT_C`, the same one ``_daily_yield_trajectory`` uses, so
    these trajectories are directly comparable with the constant-level arms.
    """

    state = _initial_crop_state(SETPOINT_C)
    times: list[float] = []
    states: list = []
    for index, (start_day, stop_day, lamp_w) in enumerate(segments):
        schedule = greenhouse_unit_weather_input_schedule(
            weather,
            controls=GreenhouseUnitWeatherControls(lighting_power_w_m2=lamp_w),
            project=project,
            calibration_profile=None if project is None else _study_calibration_profile(project),
        )
        actuator = HeatingActuator(
            rated_capacity_w_m2=p.rated_heat_w_m2,
            efficiency=p.boiler_efficiency,
            controller=PIControllerParameters(
                proportional_gain=150.0, integral_gain=0.25, output_max=p.rated_heat_w_m2
            ),
        )
        res = simulate_forward(
            unit,
            input_schedule=schedule,
            setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(SETPOINT_C)),
            heating_actuator=actuator,
            initial_state=state,
            start_s=t0 + start_day * 86400.0,
            stop_s=t0 + stop_day * 86400.0,
            dt_s=p.calibration_dt_s,
            solver="ivp",
        )
        segment_states, segment_times = res.states(), res.times_s
        # a carried segment repeats the previous one's final sample at the same instant; keeping
        # both would put two entries on one time and make the nearest-index search ambiguous
        first = 0 if index == 0 else 1
        states.extend(segment_states[first:])
        times.extend(segment_times[first:])
        state = segment_states[-1]

    base = _biomass_kg_m2(states[0])
    out = []
    for day in range(horizon + 1):
        target = t0 + day * 86400.0
        index = min(range(len(times)), key=lambda i: abs(times[i] - target))
        out.append(_biomass_kg_m2(states[index]) - base)
    return tuple(out)


def _varying_profile_worker(payload):
    """Worker: one varying profile, rebuilding its own project in the child process.

    Module-level and picklable, mirroring ``planning_common._yield_trajectory_worker``.
    """

    project_id, projects_root, data_root, params_mapping, segments, horizon = payload

    p = PlanningStudyParams.from_mapping(params_mapping)
    project = _resolve_project(project_id, projects_root=projects_root)
    weather = _resolve_weather(project, data_root=data_root, forcing_source=p.forcing_source)
    unit = _build_study_unit(project)
    t0 = weather.records[0].time_s + p.start_day_offset * 86400.0
    return _varying_profile_trajectory(
        unit, weather, p, t0, segments, horizon, project=project
    )


# --- the two concavity blocks -------------------------------------------------------------------


def _cumulative_concavity(
    *, cumulative_solar_mol, levels, runs, light_w_to_mol_m2_day
) -> dict:
    """The incumbent form's concavity: the control arm for the daily-form block below."""

    response = response_from_constant_level_runs(
        cumulative_solar_mol=tuple(cumulative_solar_mol),
        lamp_levels_w_m2=tuple(levels),
        daily_yield_kg_m2=tuple(runs),
        light_w_to_mol_m2_day=light_w_to_mol_m2_day,
    )
    return {
        "n_curve_days": len(response.curves),
        "non_concave_days": list(response.non_concave_days()),
    }


def _daily_form_concavity(
    *, cumulative_solar_mol, levels, runs, light_w_to_mol_m2_day, horizon
) -> dict:
    """**The decisive block.** Concavity of the per-day curves obtained by differencing the runs.

    For each day ``d`` the abscissa is today's light — ``solar_d − solar_{d−1}`` plus
    ``k·lamp_i`` — and the ordinate is today's gain ``run_i[d] − run_i[d−1]``, across lamp levels
    ``i``. This is exactly the per-day stage response a transition that does not carry cumulative
    light as a state would have to fit.

    Both a count and a **relative magnitude** are reported. ``YieldCurve.is_concave`` uses an
    absolute ``1e-9`` tolerance while daily gains are ~57x smaller than the cumulative yields they
    are differenced from, so a count alone cannot be read as a magnitude. The magnitude is the
    largest ``(slope[j+1] − slope[j]) / max(|slope[j]|, tiny)`` over consecutive segment slopes of
    an offending day.
    """

    non_concave: list[int] = []
    worst_increase = 0.0
    worst_day: int | None = None

    for day in range(1, horizon + 1):
        today_solar = cumulative_solar_mol[day] - cumulative_solar_mol[day - 1]
        curve = YieldCurve(
            day=day,
            cumulative_light_mol=tuple(
                today_solar + light_w_to_mol_m2_day * lamp for lamp in levels
            ),
            cumulative_yield_kg_m2=tuple(run[day] - run[day - 1] for run in runs),
        )
        if curve.is_concave():
            continue
        non_concave.append(day)
        slopes = curve.segment_slopes()
        increase = max(
            (b - a) / max(abs(a), _TINY_SLOPE) for a, b in zip(slopes, slopes[1:])
        )
        if increase > worst_increase:
            worst_increase, worst_day = increase, day

    return {
        "n_curve_days": horizon,
        "non_concave_days": non_concave,
        "n_non_concave": len(non_concave),
        "worst_relative_slope_increase": worst_increase,
        "worst_day": worst_day,
    }


# --- assembly ------------------------------------------------------------------------------------


def _measure(
    *,
    study_path: Path,
    projects_root: Path,
    data_root: Path,
    horizon_override: int | None,
    levels_override: tuple[float, ...] | None,
) -> dict:
    """Run everything and assemble the artifact payload."""

    document, params = _study_params(study_path)
    project_id = str(document["project_id"])

    # study setup, copied from runners.py:270-282 (the slice length is the effective horizon)
    p = PlanningStudyParams.from_mapping(params)
    project = _resolve_project(project_id, projects_root=projects_root)
    weather = _resolve_weather(project, data_root=data_root, forcing_source=p.forcing_source)
    all_days = aggregate_weather_to_periods(weather, period_days=1.0)
    horizon = horizon_override if horizon_override is not None else p.horizon_days
    needed = p.start_day_offset + horizon
    if len(all_days) < needed:
        raise ValueError(
            f"weather covers {len(all_days)} days; the measurement needs {needed} "
            f"(start_day_offset {p.start_day_offset} + horizon {horizon})"
        )
    days = all_days[p.start_day_offset : needed]
    _build_study_unit(project)  # fail here rather than inside a worker if the project is broken

    levels = (
        tuple(sorted(levels_override))
        if levels_override
        else tuple(sorted(p.yield_response_lamp_levels))
    )
    if len(levels) < 2:
        raise ValueError("a yield response needs at least two lamp levels")

    cumulative_solar = [0.0]
    for day in days:
        cumulative_solar.append(cumulative_solar[-1] + day.solar_light_sum_mol_m2_day)

    profiles = _profile_definitions(horizon)
    totals = {name: _total_lamp_w_days(segments) for name, segments in profiles}
    matched = max(totals.values())
    offenders = {
        name: total
        for name, total in totals.items()
        if abs(total - matched) > 1e-9 * max(abs(matched), 1.0)
    }
    if offenders:
        raise ValueError(
            f"the varying profiles must carry identical total lamp energy; {offenders} "
            f"differ from {matched} W-days"
        )

    # `_yield_trajectory_worker` rather than `_measure_yield_response`: the latter returns a fitted
    # YieldResponse and discards the raw runs, and the raw runs are what this artifact exists to
    # preserve. The profiles join the same fan-out — nine independent tasks, so on a machine with
    # more cores than tasks the wall clock is one trajectory rather than two families in sequence.
    level_payloads = [
        (project_id, str(projects_root), str(data_root), params, lamp, horizon)
        for lamp in levels
    ]
    profile_payloads = [
        (project_id, str(projects_root), str(data_root), params, segments, horizon)
        for _name, segments in profiles
    ]
    workers = min(os.cpu_count() or 1, len(level_payloads) + len(profile_payloads))
    with ProcessPoolExecutor(max_workers=workers) as pool:
        level_futures = [pool.submit(_yield_trajectory_worker, load) for load in level_payloads]
        profile_futures = [
            pool.submit(_varying_profile_worker, load) for load in profile_payloads
        ]
        runs = tuple(future.result() for future in level_futures)
        profile_runs = tuple(future.result() for future in profile_futures)

    final_yields = [run[-1] for run in profile_runs]

    return {
        "provenance": {
            "study_id": str(document["study_id"]),
            "project_id": project_id,
            "horizon_days": horizon,
            "start_day_offset": p.start_day_offset,
            "forcing_source": p.forcing_source,
            "lamp_levels_w_m2": list(levels),
            "light_w_to_mol_m2_day": p.light_w_to_mol_m2_day,
            "data_root": str(data_root),
            "generated_by": "examples/measure_yield_trajectories.py",
        },
        "cumulative_solar_mol": cumulative_solar,
        "daily_cumulative_yield_kg_m2": [list(run) for run in runs],
        "concavity": _cumulative_concavity(
            cumulative_solar_mol=cumulative_solar,
            levels=levels,
            runs=runs,
            light_w_to_mol_m2_day=p.light_w_to_mol_m2_day,
        ),
        "daily_form": _daily_form_concavity(
            cumulative_solar_mol=cumulative_solar,
            levels=levels,
            runs=runs,
            light_w_to_mol_m2_day=p.light_w_to_mol_m2_day,
            horizon=horizon,
        ),
        "varying_profiles": {
            "matched_total_lamp_w_days": matched,
            "profiles": [
                {
                    "name": name,
                    "segments": [list(segment) for segment in segments],
                    "daily_cumulative_yield_kg_m2": list(run),
                }
                for (name, segments), run in zip(profiles, profile_runs)
            ],
            "final_yields_kg_m2": final_yields,
            "path_dependence_bias": path_dependence_bias(final_yields),
        },
    }


def _print_report(payload: dict) -> None:
    """One line per lamp level, one per profile, and the two concavity lines."""

    provenance = payload["provenance"]
    levels = provenance["lamp_levels_w_m2"]
    horizon = provenance["horizon_days"]
    k = provenance["light_w_to_mol_m2_day"]
    runs = payload["daily_cumulative_yield_kg_m2"]
    baseline = runs[0][-1]

    print("Phase 2 measured yield trajectories")
    print(
        f"  instance: {provenance['study_id']} / {provenance['project_id']}, "
        f"{horizon} days from offset {provenance['start_day_offset']}"
    )
    print("")
    print(f"  {'lamp W/m2':>10} {'lamp mol':>10} {'final kg/m2':>13} {'marginal kg/mol':>17}")
    for lamp, run in zip(levels, runs):
        lamp_mol = k * lamp * horizon
        marginal = (run[-1] - baseline) / lamp_mol if lamp_mol > 0.0 else float("nan")
        print(f"  {lamp:>10.1f} {lamp_mol:>10.2f} {run[-1]:>13.6f} {marginal:>17.6e}")

    profiles = payload["varying_profiles"]
    print("")
    print(
        f"  varying profiles at matched total light "
        f"({profiles['matched_total_lamp_w_days']:.1f} W-days each)"
    )
    for profile in profiles["profiles"]:
        segments = " ".join(
            f"[{start:g}-{stop:g}d @ {lamp:g}W]" for start, stop, lamp in profile["segments"]
        )
        print(
            f"  {profile['name']:>14} {profile['daily_cumulative_yield_kg_m2'][-1]:>13.6f}  "
            f"{segments}"
        )
    print(f"  {'path_dependence_bias':>14} {profiles['path_dependence_bias']:>13.6f}")

    cumulative, daily = payload["concavity"], payload["daily_form"]
    print("")
    print(
        f"  concavity, CUMULATIVE form (control):  "
        f"{len(cumulative['non_concave_days'])} of {cumulative['n_curve_days']} non-concave"
    )
    print(
        f"  concavity, DAILY form (decisive):      "
        f"{daily['n_non_concave']} of {daily['n_curve_days']} non-concave, "
        f"worst relative slope increase {daily['worst_relative_slope_increase']:.6e} "
        f"on day {daily['worst_day']}"
    )


def main(argv=None) -> int:
    """Measure, write, report. Returns 1 when either form reports non-concave days.

    A non-concave result is a successful measurement of a plant that refuses a surrogate family,
    not a failure of the measurement — but it is the outcome Phase 2 turns on, so it earns an exit
    code rather than being buried in the artifact.
    """

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--study", type=Path, default=DEFAULT_STUDY)
    parser.add_argument("--projects-root", type=Path, default=DEFAULT_PROJECTS_ROOT)
    parser.add_argument("--data-root", type=Path, default=DEFAULT_DATA_ROOT)
    parser.add_argument(
        "--horizon", type=int, default=None, help="override the study's horizon_days"
    )
    parser.add_argument(
        "--levels",
        type=str,
        default=None,
        help="comma-separated lamp levels (W/m2) overriding the study's",
    )
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args(argv)

    levels_override = (
        tuple(float(x) for x in args.levels.split(",")) if args.levels else None
    )
    payload = _measure(
        study_path=args.study,
        projects_root=args.projects_root,
        data_root=args.data_root,
        horizon_override=args.horizon,
        levels_override=levels_override,
    )

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")

    _print_report(payload)
    print(f"  written to {args.output}")

    refused = bool(payload["concavity"]["non_concave_days"]) or bool(
        payload["daily_form"]["non_concave_days"]
    )
    return 1 if refused else 0


if __name__ == "__main__":
    raise SystemExit(main())
