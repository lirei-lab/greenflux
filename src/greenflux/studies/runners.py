"""Study runners: resolve a project + weather, then run the typed analysis."""

from __future__ import annotations

import statistics
from dataclasses import replace
from pathlib import Path

import numpy as np

from greenflux.analysis.anomaly.classify import classify_anomaly
from greenflux.analysis.anomaly.detectors import cusum_first_alarm
from greenflux.analysis.anomaly.faults import SensorDrift
from greenflux.analysis.anomaly.residuals import build_residuals
from greenflux.analysis.planning_surrogate import MacroObservation, fit_macro_coefficients
from greenflux.analysis.scenarios import (
    aggregate_weather_to_periods,
    estimate_weather_variability,
    sample_scenarios,
)
from greenflux.analysis.macro_plant import macro_week_outcome
from greenflux.analysis.receding_horizon import (
    MonteCarloResult,
    StepOutcome,
    WeekSetpoints,
    monte_carlo_modes,
    run_closed_loop,
)
from greenflux.analysis.stochastic_planning import (
    PlanningInputs,
    _mean_scenario,
    solve_stochastic_plan,
    stochastic_value_metrics,
)
from greenflux.constants import celsius_to_kelvin, kelvin_to_celsius
from greenflux.control.heating_actuator import HeatingActuator
from greenflux.control.heating_setpoint import ConstantSetpoint
from greenflux.control.pi_controller import PIControllerParameters
from greenflux.crop.model import StagedTomatoCropModel
from greenflux.projects.builder import (
    GreenhouseUnitWeatherControls,
    _resolve_forcing_source,
    build_greenhouse_unit,
    greenhouse_unit_weather_input_schedule,
    resolve_project_weather,
)
from greenflux.projects.store import load_project
from greenflux.provenance import RunProvenance
from greenflux.simulators.forward import ForwardRecord, simulate_forward
from greenflux.studies.params import AnomalyStudyParams, PlanningStudyParams
from greenflux.studies.schema import StudyDefinition
from greenflux.systems.greenhouse_unit import GreenhouseUnitState


def _resolve_project(project_id: str, *, projects_root: str | Path):
    path = Path(projects_root) / project_id / "project.json"
    if not path.exists():
        raise FileNotFoundError(f"project not found for study: {path}")
    return load_project(path)


def _resolve_weather(project, *, data_root):
    # prefer the project's first-case forcing; fall back to a direct greenlight source so the
    # study gets the full-season dataset rather than a single-day case subset.
    source = None
    if project.simulations:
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


def _study_metrics(study_type: str, result: dict) -> dict:
    """A few headline scalars from a study result, for the provenance envelope."""

    if study_type == "stochastic_planning":
        return {k: result.get(k) for k in ("status", "expected_margin") if k in result}
    if study_type == "anomaly_detection":
        return {k: result.get(k) for k in ("correct", "total") if k in result}
    return {}


def run_study(study: StudyDefinition, *, projects_root, data_root, run_id=None) -> dict:
    """Validate, resolve the project, dispatch, and wrap the analysis in a run-record.

    Returns a run-record ``{"provenance": {...}, "result": {...}}`` whose provenance block is
    the same envelope emitted by the experiment framework — one shared run-record shape.
    """

    study.validate()
    project = _resolve_project(study.project_id, projects_root=projects_root)
    if study.type == "stochastic_planning":
        result = run_planning_study(project, study.params, data_root=data_root)
    elif study.type == "anomaly_detection":
        result = run_anomaly_study(project, study.params, data_root=data_root)
    elif study.type == "stochastic_mpc":
        result = run_stochastic_mpc_study(project, study.params, data_root=data_root)
    else:
        raise ValueError(f"unknown study type '{study.type}'")
    provenance = RunProvenance.create(
        kind="study",
        run_id=study.study_id,
        project_id=study.project_id,
        metrics=_study_metrics(study.type, result),
    )
    return {"provenance": provenance.to_dict(), "result": result}


# --- planning runner (ported from the stochastic-planning example) ---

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


def _planning_forward(unit, weather, setpoint_c, lamp_w, start_s, stop_s, p: PlanningStudyParams):
    actuator = HeatingActuator(
        rated_capacity_w_m2=p.rated_heat_w_m2,
        efficiency=p.boiler_efficiency,
        controller=PIControllerParameters(
            proportional_gain=150.0, integral_gain=0.25, output_max=p.rated_heat_w_m2
        ),
    )
    schedule = greenhouse_unit_weather_input_schedule(
        weather, controls=GreenhouseUnitWeatherControls(lighting_power_w_m2=lamp_w)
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


def _calibrate_macro(unit, weather, days, p, t0):
    """Fit the macro coefficients from forward runs on the warmest window.

    Returns ``(coeffs, calib_start, calib_stop, calib_outdoor)``.
    """

    window = int(round(p.calibration_window_days))
    span = max(1, len(days) - window + 1)
    warm_start = max(
        range(span),
        key=lambda i: sum(d.mean_outdoor_temperature_c for d in days[i : i + window]),
    )
    calib_days = days[warm_start : warm_start + window]
    calib_start = t0 + warm_start * 86400.0
    calib_stop = calib_start + p.calibration_window_days * 86400.0
    calib_outdoor = statistics.mean(d.mean_outdoor_temperature_c for d in calib_days)
    calib_solar_dli = statistics.mean(d.solar_light_sum_mol_m2_day for d in calib_days)

    observations = []
    for setpoint_c, lamp_w in zip(p.calibration_setpoints_c, p.calibration_light_w_m2):
        res = _planning_forward(unit, weather, setpoint_c, lamp_w, calib_start, calib_stop, p)
        states = res.states()
        observations.append(
            MacroObservation(
                target_temperature_c=_mean_air_temperature_c(states),
                outdoor_temperature_c=calib_outdoor,
                light_sum_mol_m2_day=calib_solar_dli + p.light_w_to_mol_m2_day * lamp_w,
                co2_ppm_above_ambient=0.0,
                days=p.calibration_window_days,
                gas_kwh_m2=res.ledger.fuel_gas_kwh_m2,
                biomass_gain_kg_m2=_biomass_kg_m2(states[-1]) - _biomass_kg_m2(states[0]),
            )
        )
    coeffs = fit_macro_coefficients(observations, boiler_efficiency=p.boiler_efficiency)
    return coeffs, calib_start, calib_stop, calib_outdoor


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
    )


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
        boiler_efficiency=p.boiler_efficiency,
        light_kwh_per_w=p.light_kwh_per_w,
        co2_kg_per_ppm=p.co2_kg_per_ppm,
        cdd_required_per_contract=cdd_required_per_contract,
        coefficients=coeffs,
        scenarios=scenarios,
        contracts=contracts,
        initial_biomass_kg_m2=initial_biomass_kg_m2,
        initial_degree_days=initial_degree_days,
    )


def run_planning_study(project, params, *, data_root) -> dict:
    p = PlanningStudyParams.from_mapping(params)
    weather = _resolve_weather(project, data_root=data_root)
    # Daily-resolution dynamics: aggregate weather to one bucket per day.
    days = aggregate_weather_to_periods(weather, period_days=1.0)
    if len(days) < p.horizon_days:
        raise ValueError(f"weather covers {len(days)} days; study needs {p.horizon_days}")
    days = days[: p.horizon_days]
    unit = build_greenhouse_unit(project)
    t0 = weather.records[0].time_s

    coeffs, calib_start, calib_stop, calib_outdoor = _calibrate_macro(unit, weather, days, p, t0)
    scenarios = _sample_planning_scenarios(days, p, seed=p.seed)
    inputs = _planning_inputs(
        p,
        coeffs,
        scenarios,
        n_days=p.horizon_days,
        contracts=p.contracts,
        cdd_required_per_contract={c.due_period: p.cdd_required for c in p.contracts},
    )
    plan = solve_stochastic_plan(inputs)
    value = stochastic_value_metrics(inputs)

    # Validate: run the first committed weekly regime through the simulator over the
    # calibration window; compare realized gas/degree-days to the macro prediction.
    planned_regime0 = plan.temperature_c[0] if plan.temperature_c else 18.0
    val = _planning_forward(unit, weather, planned_regime0, 0.0, calib_start, calib_stop, p)
    dd_sim = _degree_days(val.states(), val.times_s, p.base_temperature_c)
    return {
        "status": plan.status,
        "expected_margin": plan.expected_margin,
        "regime_length_days": p.regime_length_days,
        "stochastic_value": {
            "rp_stochastic_margin": value.rp,
            "eev_mean_forecast_margin": value.eev,
            "ws_wait_and_see_margin": value.ws,
            "vss": value.vss,
            "evpi": value.evpi,
        },
        "plan_temperature_c": list(plan.temperature_c),  # one value per weekly regime
        "plan_light_w_m2": list(plan.light_w_m2),
        "plan_co2_ppm": list(plan.co2_ppm),
        "coefficients": {
            "gas_kwh_per_degreeday_m2": coeffs.gas_kwh_per_degreeday_m2,
            "biomass_kg_per_light_mol": coeffs.biomass_kg_per_light_mol,
            "biomass_kg_per_co2_ppm": coeffs.biomass_kg_per_co2_ppm,
        },
        "validation": {
            "planned_regime0_temperature_c": planned_regime0,
            "gas_macro_at_realized_dd_kwh_m2": coeffs.gas_kwh_per_degreeday_m2 * dd_sim,
            "gas_simulator_kwh_m2": val.ledger.fuel_gas_kwh_m2,
            "degree_days_planned_setpoint_basis": max(planned_regime0 - calib_outdoor, 0.0)
            * p.calibration_window_days,
            "degree_days_simulator_realized": dd_sim,
        },
    }


# --- stochastic MPC runner (receding horizon over the full-physics plant) ---

def run_stochastic_mpc_study(project, params, *, data_root) -> dict:
    p = PlanningStudyParams.from_mapping(params)
    weather = _resolve_weather(project, data_root=data_root)
    days = aggregate_weather_to_periods(weather, period_days=1.0)
    if len(days) < p.horizon_days:
        raise ValueError(f"weather covers {len(days)} days; study needs {p.horizon_days}")
    days = days[: p.horizon_days]
    unit = build_greenhouse_unit(project)
    t0 = weather.records[0].time_s
    coeffs, _cs, _ce, _co = _calibrate_macro(unit, weather, days, p, t0)
    n_weeks = p.horizon_days // p.regime_length_days
    contract = p.contracts[0]

    def step_week(sim_state, setpoints: WeekSetpoints, week: int) -> StepOutcome:
        # advance the FULL simulator one week under the real weather, from the carried state
        week_start = t0 + week * p.regime_length_days * 86400.0
        week_stop = week_start + p.regime_length_days * 86400.0
        schedule = greenhouse_unit_weather_input_schedule(
            weather,
            controls=GreenhouseUnitWeatherControls(lighting_power_w_m2=setpoints.light_w_m2),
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
            initial_state=sim_state,
            start_s=week_start,
            stop_s=week_stop,
            dt_s=p.calibration_dt_s,
            solver="ivp",
        )
        states = res.states()
        return StepOutcome(
            new_state=states[-1],
            biomass_gain_kg_m2=_biomass_kg_m2(states[-1]) - _biomass_kg_m2(states[0]),
            gas_kwh_m2=res.ledger.fuel_gas_kwh_m2,
            degree_days=_degree_days(states, res.times_s, p.base_temperature_c),
        )

    def make_plan_remaining(stochastic: bool):
        def plan_remaining(week, initial_biomass, initial_degree_days) -> WeekSetpoints:
            remaining_days = days[week * p.regime_length_days :]
            n_remaining = len(remaining_days)
            scenarios = _sample_planning_scenarios(remaining_days, p, seed=p.seed + week)
            if not stochastic:
                scenarios = (_mean_scenario(scenarios),)
            remaining_due = min(
                n_remaining, max(1, contract.due_period - week * p.regime_length_days)
            )
            inputs = _planning_inputs(
                p,
                coeffs,
                scenarios,
                n_days=n_remaining,
                contracts=(replace(contract, due_period=remaining_due),),
                cdd_required_per_contract={remaining_due: p.cdd_required},
                initial_biomass_kg_m2=initial_biomass,
                initial_degree_days=initial_degree_days,
            )
            plan = solve_stochastic_plan(inputs)
            return WeekSetpoints(
                temperature_c=plan.temperature_c[0] if plan.temperature_c else p.min_temperature_c,
                light_w_m2=plan.light_w_m2[0] if plan.light_w_m2 else 0.0,
                co2_ppm=plan.co2_ppm[0] if plan.co2_ppm else 0.0,
            )

        return plan_remaining

    def plan_open_loop():
        scenarios = _sample_planning_scenarios(days, p, seed=p.seed)
        inputs = _planning_inputs(
            p,
            coeffs,
            scenarios,
            n_days=p.horizon_days,
            contracts=p.contracts,
            cdd_required_per_contract={c.due_period: p.cdd_required for c in p.contracts},
        )
        plan = solve_stochastic_plan(inputs)
        return tuple(
            WeekSetpoints(plan.temperature_c[i], plan.light_w_m2[i], plan.co2_ppm[i])
            for i in range(n_weeks)
        )

    economics = dict(
        contract=contract,
        spot_price_per_kg=p.spot_price_per_kg,
        gas_price_per_kwh=p.gas_price_mean,  # realized gas price = the true mean
        electricity_price_per_kwh=p.electricity_price_per_kwh,
        light_kwh_per_w=p.light_kwh_per_w,
        co2_price_per_kg=p.co2_price_per_kg,
        co2_kg_per_ppm=p.co2_kg_per_ppm,
        week_days=float(p.regime_length_days),
    )

    modes = {}
    for mode, stochastic in (
        ("open_loop", True),
        ("stochastic_mpc", True),
        ("deterministic_mpc", False),
    ):
        r = run_closed_loop(
            mode=mode,
            n_weeks=n_weeks,
            initial_state=_initial_crop_state(),
            plan_open_loop=plan_open_loop,
            plan_remaining=make_plan_remaining(stochastic),
            step_week=step_week,
            **economics,
        )
        modes[mode] = {
            "realized_margin": r.realized_margin,
            "realized_biomass_kg_m2": r.realized_biomass_kg_m2,
            "shortfall_kg_m2": r.shortfall_kg_m2,
            "weekly_light_w_m2": [round(s.light_w_m2, 1) for s in r.weekly_setpoints],
        }

    vof = modes["stochastic_mpc"]["realized_margin"] - modes["open_loop"]["realized_margin"]
    vos = (
        modes["stochastic_mpc"]["realized_margin"]
        - modes["deterministic_mpc"]["realized_margin"]
    )
    result = {
        "single_physics_path": {
            "modes": modes,
            "value_of_feedback": vof,
            "value_of_stochastic_in_loop": vos,
        },
        "coefficients": {"biomass_kg_per_light_mol": coeffs.biomass_kg_per_light_mol},
    }
    if p.n_realized_paths > 1:
        result["monte_carlo"] = _mpc_monte_carlo(
            p, coeffs, days, n_weeks, plan_open_loop, make_plan_remaining
        )
    return result


def _mpc_monte_carlo(p, coeffs, days, n_weeks, plan_open_loop, make_plan_remaining) -> dict:
    """Macro-plant Monte Carlo over realized paths sampled from the planner's own model."""

    tsig, ssig = estimate_weather_variability(days)
    realized_paths = sample_scenarios(
        days,
        n_scenarios=p.n_realized_paths,
        seed=p.seed + 10_000,  # a distinct "truth" seed, independent of the planner's belief
        temperature_season_sigma_c=p.temperature_season_sigma_c,
        temperature_ar1_rho=p.temperature_ar1_rho,
        temperature_daily_sigma_c=tsig,
        solar_relative_sigma=ssig,
        solar_season_sigma=p.solar_season_sigma,
        gas_price_mean=p.gas_price_mean,
        gas_price_sigma_log=p.gas_price_sigma_log,
    )

    def make_step_week(path):
        outdoor = path.period_outdoor_temperature_c
        solar = path.period_solar_light_sum_mol_m2_day

        def step_week(state, setpoints: WeekSetpoints, week: int) -> StepOutcome:
            lo = week * p.regime_length_days
            hi = lo + p.regime_length_days
            biomass, gas, dd = macro_week_outcome(
                temperature_c=setpoints.temperature_c,
                light_w_m2=setpoints.light_w_m2,
                co2_ppm=setpoints.co2_ppm,
                outdoor_temperature_c=outdoor[lo:hi],
                solar_dli=solar[lo:hi],
                coefficients=coeffs,
                base_temperature_c=p.base_temperature_c,
                light_w_to_mol_m2_day=p.light_w_to_mol_m2_day,
                boiler_efficiency=p.boiler_efficiency,
            )
            return StepOutcome(
                new_state=None, biomass_gain_kg_m2=biomass, gas_kwh_m2=gas, degree_days=dd
            )

        return step_week

    def economics_for_path(path):
        return dict(
            contract=p.contracts[0],
            spot_price_per_kg=p.spot_price_per_kg,
            gas_price_per_kwh=path.gas_price_per_kwh,  # this path's realized gas price
            electricity_price_per_kwh=p.electricity_price_per_kwh,
            light_kwh_per_w=p.light_kwh_per_w,
            co2_price_per_kg=p.co2_price_per_kg,
            co2_kg_per_ppm=p.co2_kg_per_ppm,
            week_days=float(p.regime_length_days),
        )

    mc: MonteCarloResult = monte_carlo_modes(
        realized_paths=realized_paths,
        make_step_week=make_step_week,
        make_plan_remaining=make_plan_remaining,
        plan_open_loop=plan_open_loop,
        economics_for_path=economics_for_path,
        n_weeks=n_weeks,
        initial_state=None,
    )
    return {
        "n_paths": mc.n_paths,
        "per_mode_mean": mc.per_mode_mean,
        "per_mode_std": mc.per_mode_std,
        "per_mode_worst": mc.per_mode_worst,
        "value_of_feedback_mean": mc.value_of_feedback_mean,
        "value_of_stochastic_in_loop_mean": mc.value_of_stochastic_in_loop_mean,
        "stochastic_win_rate": mc.stochastic_win_rate,
    }


# --- anomaly runner (ported from the anomaly-detection example) ---

def _anomaly_forward(unit, schedule, rated, setpoint_c, dt_s, start_s, stop_s):
    actuator = HeatingActuator(
        rated_capacity_w_m2=rated,
        efficiency=0.9,
        controller=PIControllerParameters(
            proportional_gain=150.0, integral_gain=0.25, output_max=rated
        ),
    )
    state0 = GreenhouseUnitState(
        air_temperature_k=celsius_to_kelvin(18.0),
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
        dt_s=dt_s,
        solver="ivp",
    )


def _apply_sensor_drift(records, drift: SensorDrift, window_start_s):
    out = []
    for r in records:
        offset = drift.offset_at(time_s=r.time_s - window_start_s)
        new_state = replace(r.state, **{drift.channel: getattr(r.state, drift.channel) + offset})
        out.append(
            ForwardRecord(time_s=r.time_s, state=new_state, actuator=r.actuator, inputs=r.inputs)
        )
    return tuple(out)


def _daytime_vent_schedule(base_schedule, day_opening):
    def schedule(time_s, state):
        base = base_schedule(time_s, state)
        tod = time_s % 86400.0
        return replace(base, roof_opening=day_opening if 8 * 3600 <= tod < 18 * 3600 else 0.0)

    return schedule


def run_anomaly_study(project, params, *, data_root) -> dict:
    p = AnomalyStudyParams.from_mapping(params)
    weather = _resolve_weather(project, data_root=data_root)
    unit = build_greenhouse_unit(project)
    t0 = weather.records[0].time_s
    start_s = t0 + p.window_start_day * 86400.0
    stop_s = start_s + p.window_days * 86400.0
    base_schedule = greenhouse_unit_weather_input_schedule(
        weather, controls=GreenhouseUnitWeatherControls()
    )
    expected = _anomaly_forward(
        unit, base_schedule, p.rated_heat_w_m2, p.setpoint_c, p.dt_s, start_s, stop_s
    ).records

    scenarios = [("none", expected)]
    for fault in p.faults:
        if fault.type == "sensor_drift":
            drift = SensorDrift(
                channel=fault.fields["channel"],
                rate_per_hour=float(fault.fields["rate_per_hour"]),
                start_hour=float(fault.fields.get("start_hour", 0.0)),
            )
            scenarios.append(("sensor_drift", _apply_sensor_drift(expected, drift, start_s)))
        elif fault.type == "equipment_degradation":
            rated = p.rated_heat_w_m2 * float(fault.fields["capacity_fraction"])
            observed = _anomaly_forward(
                unit, base_schedule, rated, p.setpoint_c, p.dt_s, start_s, stop_s
            ).records
            scenarios.append(("equipment_degradation", observed))
        elif fault.type == "ventilation_overexchange":
            sched = _daytime_vent_schedule(base_schedule, float(fault.fields["day_opening"]))
            observed = _anomaly_forward(
                unit, sched, p.rated_heat_w_m2, p.setpoint_c, p.dt_s, start_s, stop_s
            ).records
            scenarios.append(("ventilation_overexchange", observed))

    results = []
    for injected, observed in scenarios:
        bundle = build_residuals(expected=expected, observed=observed)
        diag = classify_anomaly(bundle)
        dominant = max(bundle.residual, key=lambda ch: bundle.channel_drift_magnitude(ch))
        alarm = cusum_first_alarm(
            bundle.residual[dominant], slack=p.cusum_slack, threshold=p.cusum_threshold
        )
        latency_h = None if alarm is None else bundle.times_s[alarm] / 3600.0 - start_s / 3600.0
        results.append(
            {
                "injected": injected,
                "classified": diag.anomaly_type,
                "subject": diag.subject,
                "correct": diag.anomaly_type == injected,
                "detected": (alarm is not None) if injected != "none" else (alarm is None),
                "latency_hours": latency_h,
                "dominant_channel": dominant,
                "observed_saturation": bundle.observed_saturation,
                "expected_saturation": bundle.expected_saturation,
            }
        )
    return {
        "scenarios": results,
        "correct": sum(1 for r in results if r["correct"]),
        "total": len(results),
    }
