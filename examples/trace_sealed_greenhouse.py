"""What the planning studies' sealed greenhouse costs the physics plant, and whether venting fixes it.

Named for what it measures. An earlier version of this file was called
``trace_bright_path_overheating.py``, on the reading that the damage was heat on bright seasons.
That reading was half right: heat is one channel and it is the MINOR one on a whole study. The
constant across both is that the greenhouse never exchanges air, which starves the crop of CO2
whether or not the season is bright.

`examples/decompose_bright_path_collapse.py` measured the effect: under ``open_loop`` — one plan
committed up front, so the SAME schedule on every path — the full-physics plant's realized biomass
falls with season light, ``rho(DLI, biomass) = -0.905`` over eight paths. That is a property of the
plant under identical control, not of anything the planner did.

The mechanism was read from the code and never checked. ``mpc_physics_sweep._run_one_path``'s
``step_week`` calls :func:`simulate_forward` with **no ventilation actuator**, so per that
function's own docstring ``roof_opening`` stays at the base forcing's value. That value is resolved
from ``record.vent_lee_percent`` / ``vent_wind_percent`` (``projects/builder.py:499-502``) — and
neither the ``agc:Reference`` forcing nor the GreenLight one this family's other study uses carries
those columns at all (0 non-null in 47738 and 32239 records respectively). So ``measured_roof`` is
``None``, the opening falls back to ``GreenhouseUnitWeatherControls.roof_opening``, and the studies
construct that object with ``lighting_power_w_m2`` alone — leaving its default. The default is
``0.0``.

The greenhouse is therefore **sealed for the whole season**, on every path, in every study that
goes through this worker. It is not "the vents follow the measured season"; there is no measured
vent trajectory, and nothing ever opens them.

The crop model supplies the rest of the chain: photosynthesis carries a high-temperature
deactivation term on ``Jmax`` (``crop/photosynthesis.py:38``) and maintenance respiration is
``2.0 ** (0.1 * (temperature_24h_c - 25.0))`` (``crop/model.py:208``), so above 25 C the plant
respires away assimilate it is decreasingly able to fix.

This script tests that chain in two steps:

1. **Trace.** Re-run ``open_loop`` day by day on paths spanning the light range, recording the
   indoor air temperature, the enclosure CO2, the roof opening actually applied, the crop's own
   24-hour temperature and the daily biomass gain.
2. **Counterfactual.** Re-run one path with a ventilation actuator wired in and nothing else
   changed. This is the part that decides it: if biomass recovers, the loss was the missing
   actuator; if it does not, the mechanism is elsewhere and the trace was a coincidence.

Both channels are recorded because measuring only the first one misleads. On
``offtake_two_layer_agc`` the bright paths do run hot (64 C, 21 days above 30 C) and the heat
story holds. On ``offtake_two_layer`` NOTHING runs hot -- 0 days above 25 C on every path measured
-- and venting still recovers +139 % of the biomass, which heat cannot explain. What both share is
CO2: the sealed enclosure sits at 131 and 269 ppm mean against 1041 and 649 ppm MEASURED in the two
real greenhouses, which were CO2-enriched. Below ~200 ppm a C3 crop is near its compensation point.

Read the CO2 numbers as a diagnosis, not as a clean treatment: concentration is endogenous. The
vented AGC run sits at LOWER mean CO2 than the sealed one (186 against 269 ppm) because it grows
nearly three times the crop and draws the enclosure down harder. Biomass and the sign of
rho(CO2, daily growth) are the readable quantities; the level is not.

Only ``open_loop`` runs (one of the worker's four modes), so a path here is roughly a quarter of
the ~950 CPU-seconds ``decompose_bright_path_collapse.py`` pays.

The no-vent arm reproduces rather than re-derives: its total biomass is checked against the
``open_loop`` season already recorded in the decomposition artifact, and a mismatch is reported
instead of being accepted, because a trace of a different season would prove nothing about this one.

Usage:

    uv run --frozen python examples/trace_bright_path_overheating.py
    uv run --frozen python examples/trace_bright_path_overheating.py --paths "18 17"
"""

from __future__ import annotations

import argparse
import json
import pickle
import statistics
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

#: Brightest, dimmest and the decomposition's control path — the light axis at its two ends plus
#: the middle, which is the least that can show a trend rather than a difference.
DEFAULT_PATHS = (18, 21, 17)

#: The path the counterfactual runs on: the brightest in the draw and the worst collapse.
DEFAULT_COUNTERFACTUAL = 18

#: Descriptive thresholds for the temperature summary, in Celsius. 25 is where the crop model's
#: own maintenance-respiration Q10 term crosses 1.0 (``2 ** (0.1 * (T24 - 25))``), so it is the
#: model's own hinge rather than a horticultural convention; 30 is reported beside it as the
#: coarser "clearly too hot" count.
HOT_THRESHOLDS_C = (25.0, 30.0)

#: Ventilation setpoint for the counterfactual, in Celsius: vent to hold air at the crop model's
#: own respiration hinge. Deliberately not tuned -- the question is whether venting AT ALL recovers
#: the biomass, and a tuned setpoint would confound "venting helps" with "this setpoint helps".
COUNTERFACTUAL_VENT_SETPOINT_C = 25.0

DEFAULT_CONTEXT = Path(
    "outputs/planning/_offtake_replication_pilot/offtake_two_layer_agc/plant_context.pkl"
)
DEFAULT_DECOMPOSITION = Path("outputs/planning/agc_bright_path_decomposition.json")
DEFAULT_OUTPUT = Path("outputs/planning/agc_sealed_greenhouse.json")

LOOKBACK_REGIMES = 1


def _run_open_loop_traced(payload):
    """Worker: run ``open_loop`` on one path, returning a per-day trace.

    Rebuilds the project, unit and realized path exactly the way
    ``mpc_physics_sweep._run_one_path`` does — same imports, same helpers, same ``step_week`` shape
    — and then runs the ``open_loop`` branch of ``receding_horizon.run_closed_loop`` inline
    (``open_schedule[week]`` every week, state threaded forward) rather than calling it, because
    the states have to be kept and ``run_closed_loop`` returns only the season's totals.

    ``with_ventilation`` is the whole counterfactual: it passes a ventilation actuator to
    :func:`simulate_forward`, which then overrides ``roof_opening`` instead of leaving it at the
    measured season's value. Everything else is identical, including the committed plan.
    """

    (project_id, projects_root, data_root, params_mapping, coeffs, yield_response,
     path_index, n_paths, seed, with_ventilation, hot_thresholds_c, vent_setpoint_c) = payload

    from greenflux.analysis.receding_horizon import WeekSetpoints
    from greenflux.analysis.scenarios import (
        aggregate_weather_to_periods,
        estimate_weather_variability,
        sample_scenarios,
    )
    from greenflux.analysis.stochastic_planning import solve_stochastic_plan
    from greenflux.analysis.weather_paths import perturb_weather_to_path
    from greenflux.constants import celsius_to_kelvin, co2_mg_m3_to_ppm, kelvin_to_celsius
    from greenflux.control.climate_setpoint import (
        ConstantHumiditySetpoint,
        ConstantVentilationSetpoint,
    )
    from greenflux.control.heating_actuator import HeatingActuator
    from greenflux.control.heating_setpoint import ConstantSetpoint
    from greenflux.control.pi_controller import PIControllerParameters
    from greenflux.control.ventilation_actuator import VentilationActuator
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
        _planning_inputs,
        _resolve_project,
        _resolve_weather,
        _sample_planning_scenarios,
        _study_calibration_profile,
    )

    p = PlanningStudyParams.from_mapping(params_mapping)
    project = _resolve_project(project_id, projects_root=projects_root)
    weather = _resolve_weather(project, data_root=data_root, forcing_source=p.forcing_source)
    days = aggregate_weather_to_periods(weather, period_days=1.0)[: p.horizon_days]
    unit = _build_study_unit(project)

    tsig, ssig = estimate_weather_variability(days)
    paths = sample_scenarios(
        days,
        n_scenarios=n_paths,
        seed=seed,
        temperature_season_sigma_c=p.temperature_season_sigma_c,
        temperature_ar1_rho=p.temperature_ar1_rho,
        temperature_daily_sigma_c=tsig,
        solar_relative_sigma=ssig,
        solar_season_sigma=p.solar_season_sigma,
        gas_price_mean=p.gas_price_mean,
        gas_price_sigma_log=p.gas_price_sigma_log,
    )
    path = paths[path_index]
    realized_weather = perturb_weather_to_path(
        weather, base_days=days, path=path, horizon_days=p.horizon_days
    )
    t0 = realized_weather.records[0].time_s
    n_weeks = p.horizon_days // p.regime_length_days

    ventilation_actuator = ventilation_setpoint = humidity_setpoint = None
    if with_ventilation:
        # output_max >= 2.0 is required for the fan stage to be reachable at all (see
        # VentilationActuator's own docstring); forced_ventilation_flow_m3_s stays 0 because this
        # greenhouse has natural vents, so the command never leaves the roof half of the range.
        controller = PIControllerParameters(
            proportional_gain=0.5, integral_gain=0.01, output_max=2.0
        )
        ventilation_actuator = VentilationActuator(
            temperature_controller=controller,
            humidity_controller=controller,
            forced_ventilation_flow_m3_s=0.0,
        )
        ventilation_setpoint = ConstantVentilationSetpoint(
            temperature_k=celsius_to_kelvin(vent_setpoint_c)
        )
        # inert: 100 % RH never demands ventilation, so the humidity controller cannot contribute
        # to the opening and the counterfactual isolates the temperature channel
        humidity_setpoint = ConstantHumiditySetpoint(relative_humidity_percent=100.0)

    # the open-loop plan: identical construction to the worker's, and independent of the realized
    # path by design -- it is what "one plan committed up front" means
    scenarios = _sample_planning_scenarios(days, p, seed=p.seed)
    plan = solve_stochastic_plan(
        _planning_inputs(
            p,
            coeffs,
            scenarios,
            n_days=p.horizon_days,
            contracts=p.contracts,
            cdd_required_per_contract={c.due_period: p.cdd_required for c in p.contracts},
        )
    )
    open_schedule = tuple(
        WeekSetpoints(plan.temperature_c[i], plan.light_w_m2[i], plan.co2_ppm[i])
        for i in range(n_weeks)
    )

    state = _initial_crop_state()
    trace = []
    total_biomass = 0.0
    for week in range(n_weeks):
        setpoints = open_schedule[week]
        week_start = t0 + week * p.regime_length_days * 86400.0
        schedule = greenhouse_unit_weather_input_schedule(
            realized_weather,
            controls=GreenhouseUnitWeatherControls(lighting_power_w_m2=setpoints.light_w_m2),
            project=project,
            calibration_profile=_study_calibration_profile(project),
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
            setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(setpoints.temperature_c)),
            heating_actuator=actuator,
            initial_state=state,
            start_s=week_start,
            stop_s=week_start + p.regime_length_days * 86400.0,
            dt_s=p.calibration_dt_s,
            solver="ivp",
            ventilation_actuator=ventilation_actuator,
            ventilation_setpoint=ventilation_setpoint,
            humidity_setpoint=humidity_setpoint,
        )
        states = res.states()
        air_c = [kelvin_to_celsius(s.air_temperature_k) for s in states]
        # a sealed greenhouse does not only trap heat -- it also stops exchanging CO2 with the
        # outside, and the crop draws the enclosure down as it photosynthesises. Recorded because
        # the first trace found ventilation recovering biomass on a season that never ran hot,
        # which heat alone cannot explain.
        co2_ppm = [co2_mg_m3_to_ppm(s.co2_mg_m3) for s in states]
        # the run's first record is the initial state, sampled before any inputs were applied, so
        # its `inputs` is None (ForwardRecord.inputs defaults to None) -- the opening it carries
        # does not exist and averaging over it would be averaging over nothing
        openings = [r.inputs.roof_opening for r in res.records if r.inputs is not None]
        gain = _biomass_kg_m2(states[-1]) - _biomass_kg_m2(states[0])
        total_biomass += gain
        trace.append(
            {
                "day": week,
                "outdoor_dli_mol_m2_day": path.period_solar_light_sum_mol_m2_day[week],
                "outdoor_temperature_c": path.period_outdoor_temperature_c[week],
                "mean_air_temperature_c": statistics.mean(air_c),
                "max_air_temperature_c": max(air_c),
                "fraction_of_day_above_c": {
                    str(t): sum(1 for v in air_c if v >= t) / len(air_c)
                    for t in hot_thresholds_c
                },
                "mean_roof_opening": statistics.mean(openings) if openings else None,
                "mean_co2_ppm": statistics.mean(co2_ppm),
                "min_co2_ppm": min(co2_ppm),
                "crop_temperature_24h_c": states[-1].crop.temperature_24h_c,
                "maintenance_q10": 2.0 ** (0.1 * (states[-1].crop.temperature_24h_c - 25.0)),
                "biomass_gain_kg_m2": gain,
                "heating_gas_kwh_m2": res.ledger.fuel_gas_kwh_m2,
            }
        )
        state = states[-1]

    return path_index, with_ventilation, total_biomass, trace


def _rank_correlation(xs: list[float], ys: list[float]) -> float | None:
    """Spearman rho, ties averaged; ``None`` when undefined (n < 3, or a constant sample)."""

    n = len(xs)
    if n < 3 or len(ys) != n:
        return None

    def _ranks(values: list[float]) -> list[float]:
        order = sorted(range(len(values)), key=lambda i: values[i])
        out = [0.0] * len(values)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and values[order[j + 1]] == values[order[i]]:
                j += 1
            shared = (i + j) / 2.0 + 1.0
            for k in range(i, j + 1):
                out[order[k]] = shared
            i = j + 1
        return out

    rx, ry = _ranks(xs), _ranks(ys)
    mx, my = statistics.mean(rx), statistics.mean(ry)
    sx, sy = statistics.stdev(rx), statistics.stdev(ry)
    if sx == 0.0 or sy == 0.0:
        return None
    return sum((a - mx) * (b - my) for a, b in zip(rx, ry)) / ((n - 1) * sx * sy)


def _summarise(trace: list[dict], *, thresholds: tuple[float, ...]) -> dict:
    """Season-level view of one traced run, plus the within-path temperature/growth relation."""

    air = [d["mean_air_temperature_c"] for d in trace]
    gain = [d["biomass_gain_kg_m2"] for d in trace]
    opening = [d["mean_roof_opening"] for d in trace if d["mean_roof_opening"] is not None]
    return {
        "mean_co2_ppm": statistics.mean(d["mean_co2_ppm"] for d in trace),
        "min_co2_ppm": min(d["min_co2_ppm"] for d in trace),
        "days_below_200_ppm": sum(1 for d in trace if d["mean_co2_ppm"] < 200.0),
        "rho_co2_vs_daily_growth": _rank_correlation(
            [d["mean_co2_ppm"] for d in trace], gain
        ),
        "mean_air_temperature_c": statistics.mean(air),
        "max_air_temperature_c": max(d["max_air_temperature_c"] for d in trace),
        "days_above_c": {
            str(t): sum(1 for d in trace if d["mean_air_temperature_c"] >= t) for t in thresholds
        },
        "mean_fraction_of_time_above_c": {
            str(t): statistics.mean(d["fraction_of_day_above_c"][str(t)] for d in trace)
            for t in thresholds
        },
        "mean_roof_opening": statistics.mean(opening) if opening else None,
        "roof_opening_responds_to_temperature": (
            _rank_correlation(air, opening) if len(opening) == len(air) else None
        ),
        "mean_maintenance_q10": statistics.mean(d["maintenance_q10"] for d in trace),
        "within_path_rho_air_temperature_vs_daily_growth": _rank_correlation(air, gain),
        "total_gas_kwh_m2": sum(d["heating_gas_kwh_m2"] for d in trace),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--paths", type=str, default=None, help="space-separated path indices")
    parser.add_argument(
        "--counterfactual",
        type=int,
        default=DEFAULT_COUNTERFACTUAL,
        help="path to additionally re-run WITH a ventilation actuator (-1 to skip)",
    )
    parser.add_argument("--context", type=Path, default=DEFAULT_CONTEXT)
    parser.add_argument("--decomposition", type=Path, default=DEFAULT_DECOMPOSITION)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--max-workers", type=int, default=None)
    parser.add_argument(
        "--rerun", action="store_true", help="re-run traces already present in --output"
    )
    args = parser.parse_args()

    from greenflux.studies.multistage_value import TRUTH_SEED_OFFSET, cell_params_mapping
    from greenflux.studies.params import PlanningStudyParams

    indices = (
        list(DEFAULT_PATHS) if args.paths is None else [int(x) for x in args.paths.split()]
    )
    context = pickle.loads(args.context.read_bytes())
    mapping = cell_params_mapping(
        context.params_mapping,
        lookback_regimes=LOOKBACK_REGIMES,
        n_paths=len(indices),
        full_draw_size=int(context.params_mapping["n_realized_paths"]),
    )
    params = PlanningStudyParams.from_mapping(mapping)
    seed = params.seed + TRUTH_SEED_OFFSET

    def payload(index: int, *, with_ventilation: bool) -> tuple:
        return (
            context.project_id,
            str(context.projects_root),
            str(context.data_root),
            dict(mapping),
            context.coefficients,
            context.yield_response,
            index,
            int(mapping["n_realized_paths"]),
            seed,
            with_ventilation,
            HOT_THRESHOLDS_C,
            COUNTERFACTUAL_VENT_SETPOINT_C,
        )

    wanted = [(i, False) for i in indices]
    if args.counterfactual >= 0:
        wanted.append((args.counterfactual, True))

    # each traced run is ~240 CPU-seconds, so re-reporting keeps what is on disk; --rerun forces it
    existing: dict[str, dict] = {}
    if args.output.exists() and not args.rerun:
        existing = json.loads(args.output.read_text()).get("runs", {})
    jobs = [
        payload(i, with_ventilation=vented)
        for i, vented in wanted
        if f"{i}{'_vented' if vented else ''}" not in existing
    ]
    if existing:
        print(f"keeping {len(existing)} already-traced run(s); running {len(jobs)}")

    started = time.perf_counter()
    workers = args.max_workers or min(max(len(jobs), 1), 8)
    if not jobs:
        results = []
    elif workers == 1:
        results = [_run_open_loop_traced(job) for job in jobs]
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(_run_open_loop_traced, jobs))

    # the tracked open_loop biomass for each path, so a trace of a different season is caught
    recorded = {}
    if args.decomposition.exists():
        for key, row in json.loads(args.decomposition.read_text())["paths"].items():
            recorded[int(key)] = row["arms"]["open_loop"]["realized_biomass_kg_m2"]

    runs: dict[str, dict] = dict(existing)
    for index, vented, biomass, trace in results:
        key = f"{index}{'_vented' if vented else ''}"
        runs[key] = {
            "path_index": index,
            "with_ventilation": vented,
            "total_biomass_kg_m2": biomass,
            "recorded_open_loop_biomass_kg_m2": None if vented else recorded.get(index),
            "reproduces_recorded_biomass": (
                None
                if vented or index not in recorded
                else abs(biomass - recorded[index]) <= 1e-9
            ),
            "season": _summarise(trace, thresholds=HOT_THRESHOLDS_C),
            "trace": trace,
        }

    verdict = None
    if args.counterfactual >= 0:
        base = runs.get(str(args.counterfactual))
        vented = runs.get(f"{args.counterfactual}_vented")
        if base and vented:
            recovered = vented["total_biomass_kg_m2"] - base["total_biomass_kg_m2"]
            verdict = {
                "counterfactual_path": args.counterfactual,
                "vent_setpoint_c": COUNTERFACTUAL_VENT_SETPOINT_C,
                "biomass_without_ventilation_kg_m2": base["total_biomass_kg_m2"],
                "biomass_with_ventilation_kg_m2": vented["total_biomass_kg_m2"],
                "biomass_recovered_kg_m2": recovered,
                "biomass_recovered_fraction": recovered / base["total_biomass_kg_m2"],
                "reading": (
                    "ventilation recovers biomass on the bright path, so the loss measured under "
                    "open_loop is the missing actuator"
                    if recovered > 0.0
                    else "ventilation does not recover biomass, so the loss has another cause and "
                    "the overheating chain is not established"
                ),
            }

    record = {
        "what": (
            "does the physics plant's biomass loss on bright paths come from being unable to "
            "vent? -- trace plus a ventilation counterfactual, open_loop only"
        ),
        "runs": runs,
        "verdict": verdict,
        "sources": {"context": str(args.context), "decomposition": str(args.decomposition)},
        "wall_s": time.perf_counter() - started,
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(record, indent=2, sort_keys=True, allow_nan=False) + "\n")

    for key in sorted(runs, key=lambda k: (runs[k]["with_ventilation"], runs[k]["path_index"])):
        run = runs[key]
        s = run["season"]
        tag = "  [VENTED]" if run["with_ventilation"] else ""
        ok = run["reproduces_recorded_biomass"]
        flag = "" if ok is not False else "  <- DOES NOT REPRODUCE THE RECORDED BIOMASS"
        # a constant opening leaves the rank correlation undefined -- which is not a gap in the
        # measurement but the measurement itself, so it is named rather than formatted away
        responds = s["roof_opening_responds_to_temperature"]
        responds_text = (
            "CONSTANT (never responds)" if responds is None else f"rho(air temp, opening)={responds:+.3f}"
        )
        print(
            f"\npath {run['path_index']}{tag}  biomass={run['total_biomass_kg_m2']:.4f}{flag}"
            f"\n  air temperature  mean={s['mean_air_temperature_c']:.2f} C"
            f"  max={s['max_air_temperature_c']:.2f} C"
            f"  days>=25C={s['days_above_c']['25.0']}  days>=30C={s['days_above_c']['30.0']}"
            f"  time>=25C={s['mean_fraction_of_time_above_c']['25.0']:.1%}"
            f"\n  roof opening     mean={s['mean_roof_opening']:.4f}  {responds_text}"
            f"\n  CO2              mean={s['mean_co2_ppm']:.1f} ppm  min={s['min_co2_ppm']:.1f} ppm"
            f"  days<200ppm={s['days_below_200_ppm']}"
            f"  rho(CO2, daily growth)={s['rho_co2_vs_daily_growth']:+.3f}"
            f"\n  crop             mean Q10={s['mean_maintenance_q10']:.3f}"
            f"  rho(air temp, daily growth)={s['within_path_rho_air_temperature_vs_daily_growth']:+.3f}"
        )
    if verdict is not None:
        print(
            f"\ncounterfactual on path {verdict['counterfactual_path']}"
            f" (vent at {verdict['vent_setpoint_c']:.0f} C):"
            f" {verdict['biomass_without_ventilation_kg_m2']:.4f}"
            f" -> {verdict['biomass_with_ventilation_kg_m2']:.4f} kg/m2"
            f" ({verdict['biomass_recovered_fraction']:+.1%})"
            f"\n  {verdict['reading']}"
        )
    print(f"\nwritten {args.output}  ({record['wall_s']:.1f} s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
