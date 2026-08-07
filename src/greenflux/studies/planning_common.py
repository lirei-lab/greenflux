"""Shared building blocks for the planning-family studies.

Extracted from ``runners.py`` so that both the sequential runners and the parallel physics-sweep
workers can use them without an import cycle: project/weather resolution, the crop-state and
forward-run helpers, macro calibration, and the LP input construction.
"""

from __future__ import annotations

import math
import statistics
from dataclasses import replace
from pathlib import Path

import numpy as np

from greenflux.analysis.planning_surrogate import MacroObservation, fit_macro_coefficients
from greenflux.analysis.scenarios import (
    PeriodWeather,
    blend_forecast_center,
    estimate_weather_variability,
    sample_scenarios,
)
from greenflux.analysis.stochastic_planning import (
    N_DISTURBANCE_CHANNELS,
    PlanningInputs,
)
from greenflux.analysis.weather_process import WeatherProcess, WeatherProcessState
from greenflux.analysis.yield_response import response_from_constant_level_runs
from greenflux.constants import celsius_to_kelvin, kelvin_to_celsius
from greenflux.control.heating_actuator import HeatingActuator
from greenflux.control.heating_setpoint import ConstantSetpoint
from greenflux.control.pi_controller import PIControllerParameters
from greenflux.crop.model import StagedTomatoCropModel
from greenflux.projects.builder import (
    GreenhouseUnitWeatherControls,
    _apply_profile_to_project,
    _resolve_forcing_source,
    build_greenhouse_unit,
    greenhouse_unit_weather_input_schedule,
    resolve_project_weather,
)
from greenflux.projects.store import load_project
from greenflux.simulators.forward import simulate_forward
from greenflux.studies.params import PlanningStudyParams
from greenflux.systems.greenhouse_unit import GreenhouseUnitState


def _resolve_project(project_id: str, *, projects_root: str | Path):
    path = Path(projects_root) / project_id / "project.json"
    if not path.exists():
        raise FileNotFoundError(f"project not found for study: {path}")
    return load_project(path)


def _resolve_weather(project, *, data_root, forcing_source=None):
    """Resolve the season the study runs on.

    ``forcing_source`` overrides the project's own forcing. A study asks a question of a
    greenhouse; which season it asks it about is a property of the question, not of the
    greenhouse, so replaying the same plant against a different measured season must not require
    editing (or cloning) the project.
    """

    # prefer the explicit override, then the project's first-case forcing; fall back to a direct
    # greenlight source so the study gets the full-season dataset rather than a single-day subset.
    source = forcing_source
    if not source and project.simulations:
        source = project.simulations[0].forcing_source
    if not source:
        source = project.site.weather_source or "greenlight:LED"
    if ":" not in source:
        # a bare weather_source label (e.g. "greenlight_led_hps") -> use the greenlight LED feed
        source = "greenlight:LED"
    resolved = _resolve_forcing_source(source, data_root=Path(data_root))
    if resolved is not None:
        return resolved
    return resolve_project_weather(project, data_root=data_root)


def _degree_days(states, times_s, base_c):
    total = 0.0
    for i in range(1, len(states)):
        t_air = kelvin_to_celsius(states[i - 1].air_temperature_k)
        total += max(t_air - base_c, 0.0) * (times_s[i] - times_s[i - 1]) / 86400.0
    return total


def _mean_air_temperature_c(states):
    return statistics.mean(kelvin_to_celsius(s.air_temperature_k) for s in states)


def _biomass_kg_m2(state):
    crop = state.crop
    fruit = float(np.sum(crop.fruit.fruit_biomass_mg_m2))
    return (
        crop.buffer_mg_m2 + crop.leaf_mg_m2 + crop.stem_mg_m2 + fruit + crop.harvested_mg_m2
    ) / 1e6


def _study_calibration_profile(project):
    """The project's declared default calibration profile, or None if it declares none.

    Studies build their input schedules from weather alone, so without this the profile's
    control-side fields — notably ``condensation_multiplier`` — never reach the plant and
    the study runs a greenhouse with no passive dehumidification.
    """

    try:
        return project.calibration_profile(project.default_calibration_profile)
    except KeyError:
        return None


def _build_study_unit(project):
    """Build the unit with the project's default calibration profile applied.

    ``build_greenhouse_unit(project)`` alone leaves the profile's definition-level fields
    out, and ``_apply_profile_to_project`` documents the consequence: the unit then
    under-vents relative to the validated path. A study built that way runs physics the
    GreenLight replay validation never checked.
    """

    profile = _study_calibration_profile(project)
    source = project if profile is None else _apply_profile_to_project(project, profile)
    return build_greenhouse_unit(source)


def _planning_forward(
    unit, weather, setpoint_c, lamp_w, start_s, stop_s, p: PlanningStudyParams, *, project=None
):
    actuator = HeatingActuator(
        rated_capacity_w_m2=p.rated_heat_w_m2,
        efficiency=p.boiler_efficiency,
        controller=PIControllerParameters(
            proportional_gain=150.0, integral_gain=0.25, output_max=p.rated_heat_w_m2
        ),
    )
    schedule = greenhouse_unit_weather_input_schedule(
        weather,
        controls=GreenhouseUnitWeatherControls(lighting_power_w_m2=lamp_w),
        project=project,
        calibration_profile=None if project is None else _study_calibration_profile(project),
    )
    state0 = GreenhouseUnitState(
        air_temperature_k=celsius_to_kelvin(setpoint_c),
        vapour_pressure_pa=1200.0,
        co2_mg_m3=700.0,
        crop=StagedTomatoCropModel().initial_state(),
    )
    return simulate_forward(
        unit,
        input_schedule=schedule,
        setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(setpoint_c)),
        heating_actuator=actuator,
        initial_state=state0,
        start_s=start_s,
        stop_s=stop_s,
        dt_s=p.calibration_dt_s,
        solver="ivp",
    )


def _initial_crop_state(temperature_c: float = 18.0):
    return GreenhouseUnitState(
        air_temperature_k=celsius_to_kelvin(temperature_c),
        vapour_pressure_pa=1200.0,
        co2_mg_m3=700.0,
        crop=StagedTomatoCropModel().initial_state(),
    )


def _calibrate_macro(unit, weather, days, p, t0, *, project=None):
    """Fit the macro coefficients from forward runs on representative window(s).

    With ``calibration_windows == 1`` this fits on the warmest window (least heating saturation).
    With 2 it also runs the coldest window and pools the observations, so the fit sees the cold,
    lamp-free conditions where a single warm-window coefficient badly under-predicts heating.

    Returns ``(coeffs, calib_start, calib_stop, calib_outdoor)`` for the FIRST (warm) window,
    which downstream validation reporting uses.
    """

    window = int(round(p.calibration_window_days))
    span = max(1, len(days) - window + 1)

    def _window_mean(start):
        return sum(d.mean_outdoor_temperature_c for d in days[start : start + window])

    warm_start = max(range(span), key=_window_mean)
    starts = [warm_start]
    if p.calibration_windows > 1:
        cold_start = min(range(span), key=_window_mean)
        if cold_start != warm_start:
            starts.append(cold_start)

    observations = []
    first = None
    for start in starts:
        win_days = days[start : start + window]
        win_start = t0 + start * 86400.0
        win_stop = win_start + p.calibration_window_days * 86400.0
        outdoor = statistics.mean(d.mean_outdoor_temperature_c for d in win_days)
        solar_dli = statistics.mean(d.solar_light_sum_mol_m2_day for d in win_days)
        if first is None:
            first = (win_start, win_stop, outdoor)
        for setpoint_c, lamp_w in zip(p.calibration_setpoints_c, p.calibration_light_w_m2):
            res = _planning_forward(
                unit, weather, setpoint_c, lamp_w, win_start, win_stop, p, project=project
            )
            states = res.states()
            observations.append(
                MacroObservation(
                    target_temperature_c=_mean_air_temperature_c(states),
                    outdoor_temperature_c=outdoor,
                    light_sum_mol_m2_day=solar_dli + p.light_w_to_mol_m2_day * lamp_w,
                    co2_ppm_above_ambient=0.0,
                    days=p.calibration_window_days,
                    gas_kwh_m2=res.ledger.fuel_gas_kwh_m2,
                    biomass_gain_kg_m2=_biomass_kg_m2(states[-1]) - _biomass_kg_m2(states[0]),
                    light_w_m2=lamp_w,
                )
            )
    coeffs = fit_macro_coefficients(observations)
    calib_start, calib_stop, calib_outdoor = first
    return coeffs, calib_start, calib_stop, calib_outdoor


def _yield_trajectory_worker(payload):
    """Worker: one constant-lamp trajectory, rebuilding its own project in the child process.

    Module-level and picklable, mirroring ``mpc_physics_sweep._run_one_path``. Each level is an
    independent forward run, so measuring the response is embarrassingly parallel — and at six
    levels over a 120-day cycle the sequential cost is ~40 min, which is worth avoiding.
    """

    project_id, projects_root, data_root, params_mapping, lamp_w, horizon = payload

    from greenflux.analysis.scenarios import aggregate_weather_to_periods
    from greenflux.studies.params import PlanningStudyParams

    p = PlanningStudyParams.from_mapping(params_mapping)
    project = _resolve_project(project_id, projects_root=projects_root)
    weather = _resolve_weather(project, data_root=data_root, forcing_source=p.forcing_source)
    unit = _build_study_unit(project)
    # the same slice the caller took, so the trajectories line up day for day
    aggregate_weather_to_periods(weather, period_days=1.0)
    t0 = weather.records[0].time_s + p.start_day_offset * 86400.0
    return _daily_yield_trajectory(unit, weather, p, t0, lamp_w, horizon, project=project)


def _daily_yield_trajectory(unit, weather, p, t0, lamp_w, horizon, *, project=None):
    """Cumulative biomass at each day of the cycle under a constant supplemental-light level."""

    res = _planning_forward(
        unit, weather, 18.0, lamp_w, t0, t0 + horizon * 86400.0, p, project=project
    )
    states, times = res.states(), res.times_s
    base = _biomass_kg_m2(states[0])
    out = []
    for day in range(horizon + 1):
        target = t0 + day * 86400.0
        index = min(range(len(times)), key=lambda i: abs(times[i] - target))
        out.append(_biomass_kg_m2(states[index]) - base)
    return tuple(out)


def _measure_yield_response(
    unit,
    weather,
    days,
    p,
    t0,
    *,
    project=None,
    project_id=None,
    projects_root=None,
    data_root=None,
    params_mapping=None,
    max_workers=None,
):
    """Measure the plant's yield response by running it at several constant lamp levels.

    The sibling of :func:`_calibrate_macro`: same idea — drive the simulator and fit what the
    planner will believe — but it fits a **shape** rather than a coefficient. The linear
    ``biomass = a · DLI`` form is refuted by the plant (the marginal return falls ~8x across the
    lamp range), so the response is sampled and stored as one concave curve per day.

    Returns ``None`` when no lamp levels are configured, which leaves the caller on the legacy
    linear path.
    """

    levels = tuple(sorted(p.yield_response_lamp_levels))
    if not levels:
        return None
    if len(levels) < 2:
        raise ValueError("a yield response needs at least two lamp levels")

    horizon = len(days)
    cumulative_solar = [0.0]
    for day in days:
        cumulative_solar.append(cumulative_solar[-1] + day.solar_light_sum_mol_m2_day)

    parallel = all(x is not None for x in (project_id, projects_root, data_root, params_mapping))
    if parallel:
        import os
        from concurrent.futures import ProcessPoolExecutor

        workers = max_workers or min(os.cpu_count() or 1, len(levels))
        payloads = [
            (project_id, str(projects_root), str(data_root), params_mapping, lamp, horizon)
            for lamp in levels
        ]
        with ProcessPoolExecutor(max_workers=workers) as pool:
            runs = tuple(pool.map(_yield_trajectory_worker, payloads))
    else:
        # no project identity to rebuild in a child; measure in-process
        runs = tuple(
            _daily_yield_trajectory(unit, weather, p, t0, lamp, horizon, project=project)
            for lamp in levels
        )
    response = response_from_constant_level_runs(
        cumulative_solar_mol=tuple(cumulative_solar),
        lamp_levels_w_m2=levels,
        daily_yield_kg_m2=runs,
        light_w_to_mol_m2_day=p.light_w_to_mol_m2_day,
    )
    non_concave = response.non_concave_days()
    if non_concave:
        # concavity is what keeps the planner an LP; a plant that accelerates cannot be carried
        # by this formulation and must be refused rather than silently mis-modelled
        raise ValueError(
            f"measured yield response is not concave on {len(non_concave)} day(s) "
            f"(first: {non_concave[:5]}); the LP formulation requires concavity"
        )
    return response


def _banked_light_mol(days, committed, *, regime_length_days, light_w_to_mol_m2_day):
    """Light already delivered: the season's solar so far plus the lamps the planner committed.

    The planner knows its own commitments, so this needs nothing from the closed-loop driver —
    which is why wiring a measured response requires no change to ``run_closed_loop``.
    """

    executed_days = len(committed) * regime_length_days
    solar = sum(d.solar_light_sum_mol_m2_day for d in days[:executed_days])
    lamps = sum(
        light_w_to_mol_m2_day * setpoints.light_w_m2 * regime_length_days
        for setpoints in committed
    )
    return solar + lamps


def _sample_planning_scenarios(day_list, p, *, seed):
    """Monte Carlo scenarios over ``day_list`` (variability estimated from that window)."""

    temp_daily_sigma, solar_rel_sigma = estimate_weather_variability(day_list)
    return sample_scenarios(
        day_list,
        n_scenarios=p.n_scenarios,
        seed=seed,
        temperature_season_sigma_c=p.temperature_season_sigma_c,
        temperature_ar1_rho=p.temperature_ar1_rho,
        temperature_daily_sigma_c=temp_daily_sigma,
        solar_relative_sigma=solar_rel_sigma,
        solar_season_sigma=p.solar_season_sigma,
        gas_price_mean=p.gas_price_mean,
        gas_price_sigma_log=p.gas_price_sigma_log,
        spot_price_mean=p.spot_price_per_kg if p.spot_price_sigma_log > 0 else None,
        spot_price_sigma_log=p.spot_price_sigma_log,
        forecast_skill_days=p.forecast_skill_days,
        forecast_day1_sigma_c=p.forecast_day1_sigma_c,
    )


def _weather_process(p, days) -> WeatherProcess:
    """Build the Phase 3 process with the study's FULL sampler configuration.

    Uses ``gas_price_sigma_log=p.gas_price_sigma_log`` and spot like ``_sample_planning_scenarios``
    — NOT the calibration script's zeroed-gas configuration — so the conditioned ensemble is
    distributionally comparable to the incumbent sampler. The temperature/solar sigmas come from
    ``estimate_weather_variability(days)`` on the calibration season, computed ONCE here: the
    incumbent recomputes them per replan from the remaining window, and a per-replan sigma on the
    conditioned path would make ``adaptive_vs_stochastic_mpc_differ`` measure a sigma-scale
    artifact as much as conditioning. The same process object must be used for both the state
    advance and the ensemble draw, so the caller builds it once and threads it through.
    """

    temp_daily_sigma, solar_rel_sigma = estimate_weather_variability(days)
    return WeatherProcess(
        temperature_ar1_rho=p.temperature_ar1_rho,
        temperature_daily_sigma_c=temp_daily_sigma,
        temperature_season_sigma_c=p.temperature_season_sigma_c,
        solar_relative_sigma=solar_rel_sigma,
        solar_season_sigma=p.solar_season_sigma,
        gas_price_mean=p.gas_price_mean,
        gas_price_sigma_log=p.gas_price_sigma_log,
        spot_price_mean=p.spot_price_per_kg if p.spot_price_sigma_log > 0 else None,
        spot_price_sigma_log=p.spot_price_sigma_log,
        forecast_day1_sigma_c=p.forecast_day1_sigma_c,
    )


def conditioned_state_at_week(process, days, p, *, week, path) -> WeatherProcessState:
    """The process state after observing the realized days up to ``week``.

    Advances ``initial_state()`` through the first ``week * regime_length_days`` realized days
    (the path's weather as observations, the climatological ``days`` as base). Recomputed from
    the path each call — stateless and deterministic, no mutable carriage. When ``path is None``
    returns the prior state (the caller records ``conditioned=False``).
    """

    state = process.initial_state()
    if path is None:
        return state
    n_observed = min(
        week * p.regime_length_days, len(path.period_outdoor_temperature_c)
    )
    for day in range(n_observed):
        state = process.advance(
            state,
            observed_temperature_c=path.period_outdoor_temperature_c[day],
            observed_solar_mol_m2_day=path.period_solar_light_sum_mol_m2_day[day],
            base=days[day],
        )
    return state


def scenario_disturbances(scenarios, *, n_regimes, regime_length_days) -> tuple:
    """Per-scenario flattened disturbance vector ``w_s`` vs the ensemble mean, regime-major.

    Component index == ``j * N_DISTURBANCE_CHANNELS + channel``, in the pinned channel order
    (temperature_c deviation, solar_mol_m2_day deviation, gas_price_log deviation), one value
    per regime ``j``. Temperature/solar use the per-regime mean over that regime's days; gas is
    the scenario's log price minus the ensemble mean log price (scenario-constant, repeated per
    regime). Matches Plan 04-01's ``DISTURBANCE_CHANNELS`` contract exactly.
    """

    def _regime_mean(values, j):
        lo = j * regime_length_days
        hi = min((j + 1) * regime_length_days, len(values))
        return float(np.mean(values[lo:hi]))

    per_regime_temp = []
    per_regime_solar = []
    gas_logs = []
    for s in scenarios:
        temps = np.asarray(s.period_outdoor_temperature_c, dtype=float)
        solar = np.asarray(s.period_solar_light_sum_mol_m2_day, dtype=float)
        per_regime_temp.append([_regime_mean(temps, j) for j in range(n_regimes)])
        per_regime_solar.append([_regime_mean(solar, j) for j in range(n_regimes)])
        gas_logs.append(math.log(max(s.gas_price_per_kwh, 1e-12)))

    mean_temp = np.mean(per_regime_temp, axis=0)
    mean_solar = np.mean(per_regime_solar, axis=0)
    mean_gas_log = float(np.mean(gas_logs))

    out = []
    for i, s in enumerate(scenarios):
        w = np.zeros(n_regimes * N_DISTURBANCE_CHANNELS)
        for j in range(n_regimes):
            base = j * N_DISTURBANCE_CHANNELS
            w[base + 0] = per_regime_temp[i][j] - mean_temp[j]
            w[base + 1] = per_regime_solar[i][j] - mean_solar[j]
            w[base + 2] = gas_logs[i] - mean_gas_log
        out.append(w)
    return tuple(out)


def sample_conditioned_ensemble(process, state, remaining_days, p, *, seed, path=None):
    """(scenarios, disturbances, conditioned) for one replan from a carried state.

    - scenarios: ``process.sample_ensemble(state, base_periods=remaining_days,
      n_scenarios=p.n_scenarios, seed=seed, forecast_skill_days=p.forecast_skill_days)``.
      ``remaining_days`` are the RAW remaining days — ``blend_forecast_center`` is NOT applied,
      resolving the double-count hazard (the process's own ``offset_hat`` + carried deviation
      provide the near-term centring).
    - disturbances: ``scenario_disturbances(scenarios, ...)`` in the Plan 04-01 channel order.
    - conditioned: True when ``path is not None``; when ``path is None``, fall back to
      ``_sample_planning_scenarios(remaining_days, p, seed=seed)`` with ``disturbances=None``
      and ``conditioned=False`` — explicit, never silent.

    The ``process`` is passed in (built once from the full calibration season by the caller) so
    the same sigma/params govern both the state advance and the ensemble draw.
    """

    if path is None:
        scenarios = _sample_planning_scenarios(remaining_days, p, seed=seed)
        return scenarios, None, False
    scenarios = process.sample_ensemble(
        state,
        base_periods=remaining_days,
        n_scenarios=p.n_scenarios,
        seed=seed,
        forecast_skill_days=p.forecast_skill_days,
    )
    n_regimes = (
        len(remaining_days) + p.regime_length_days - 1
    ) // p.regime_length_days
    disturbances = scenario_disturbances(
        scenarios, n_regimes=n_regimes, regime_length_days=p.regime_length_days
    )
    return scenarios, disturbances, True


def _planning_inputs(
    p,
    coeffs,
    scenarios,
    *,
    n_days,
    contracts,
    cdd_required_per_contract,
    initial_biomass_kg_m2=0.0,
    initial_degree_days=0.0,
    yield_response=None,
    initial_light_mol=0.0,
    replan_day=0,
    affine_rule: bool = False,
    scenario_disturbances=None,
):
    return PlanningInputs(
        n_days=n_days,
        regime_length_days=p.regime_length_days,
        base_temperature_c=p.base_temperature_c,
        min_temperature_c=p.min_temperature_c,
        max_temperature_c=p.max_temperature_c,
        max_light_w_m2=p.max_light_w_m2,
        light_w_to_mol_m2_day=p.light_w_to_mol_m2_day,
        max_co2_ppm=p.max_co2_ppm,
        electricity_price_per_kwh=p.electricity_price_per_kwh,
        co2_price_per_kg=p.co2_price_per_kg,
        spot_price_per_kg=p.spot_price_per_kg,
        light_kwh_per_w=p.light_kwh_per_w,
        co2_kg_per_ppm=p.co2_kg_per_ppm,
        cdd_required_per_contract=cdd_required_per_contract,
        coefficients=coeffs,
        scenarios=scenarios,
        contracts=contracts,
        initial_biomass_kg_m2=initial_biomass_kg_m2,
        initial_degree_days=initial_degree_days,
        optimize_contract_quantity=p.optimize_contract_quantity,
        cvar_alpha=p.cvar_alpha,
        cvar_weight=p.cvar_weight,
        settlement=p.settlement,
        objective=p.objective,
        yield_response=yield_response,
        initial_light_mol=initial_light_mol,
        replan_day=replan_day,
        # the branch-selection rule (04-02/04-03): the affine option is only active when the
        # caller can supply per-scenario disturbances. The mean-collapse (deterministic_mpc)
        # branch always passes scenario_disturbances=None, which silently deactivates affine
        # rather than raising — a one-scenario ensemble cannot carry an affine rule.
        affine_rule=affine_rule and scenario_disturbances is not None,
        scenario_disturbances=scenario_disturbances,
    )


def _remaining_offtake(contracts, *, week: int, regime_length_days: int, n_remaining: int):
    """The delivery dates still ahead, rebased onto the remaining horizon.

    Past dates drop out — that is the shrinking horizon — but the ones that remain keep their
    **cumulative** targets, so the obligation the grower already fell behind on is still carried
    (the planner's ``initial_biomass_kg_m2`` supplies the matching position). Dropping the target
    with the date would let a lagging plan forget what it owes.
    """

    offset = week * regime_length_days
    remaining = tuple(
        replace(c, due_period=min(n_remaining, c.due_period - offset))
        for c in sorted(contracts, key=lambda c: c.due_period)
        if c.due_period > offset
    )
    if remaining:
        return remaining
    # every date has passed: keep the final obligation pinned to the end of the horizon so the
    # planner is still scored against the full contract rather than being handed a free run
    last = max(contracts, key=lambda c: c.due_period)
    return (replace(last, due_period=max(1, n_remaining)),)


def _forecast_center(remaining_days, path, week, p):
    """The centre the planner should plan around: the forecast, not climatology.

    Near-term it is the realized path (what a real forecast tells you); far out it decays to the
    climatological base. With no path or no skill configured it is the base, i.e. no information.
    """

    if path is None or p.forecast_skill_days <= 0.0:
        return remaining_days
    offset = week * p.regime_length_days
    realized = tuple(
        PeriodWeather(mean_outdoor_temperature_c=t, solar_light_sum_mol_m2_day=s, days=1.0)
        for t, s in zip(
            path.period_outdoor_temperature_c[offset:],
            path.period_solar_light_sum_mol_m2_day[offset:],
        )
    )
    return blend_forecast_center(realized, remaining_days, skill_days=p.forecast_skill_days)
