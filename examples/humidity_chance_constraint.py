"""Chance-constrained vs deterministic humidity control (simulator-as-predictor).

RESULT over 6 runs (4 weeks x day 20/40/60/80, plus 2 extra forecast seeds on day 40; limit
85 % RH, epsilon 0.10, 11 openings, 8 scenarios), measured on the plant AFTER the nine physics
fixes of the project's July 2026 physical-model audit (internal). Mean [min-max] across runs:

    controller                   violations %        gas kWh/m2
    always closed (no control)  41.4 [21.4-60.7]  16.31 [ 9.3-23.5]
    reactive rule               19.9 [12.5-28.0]  18.53 [12.2-25.3]
    deterministic MPC           14.3 [ 7.7-20.8]  17.42 [10.7-24.1]
    chance-constrained MPC       2.7 [ 0.6- 4.2]  18.57 [12.4-25.6]
    always open (safety ceiling) 0.0               30.85 [26.1-41.2]

Paired across the runs (same week, same forecast draw), +/- one standard error:

    violation hours avoided vs deterministic MPC  19.50 +/- 2.87  per 168 h week
    extra gas vs deterministic MPC                 7.36 +/- 1.62 %
    gas as a fraction of always-open              59.57 +/- 2.54 %

**Five times fewer violations for 7 % more gas**, at 6.8 standard errors -- the only result in
this line of work that clears the model-specification noise which drowned every other one. The
deterministic controller *plans* to respect the limit but treats the forecast as certain, so it
violates whenever the forecast error materialises; the chance-constrained one holds margin. Same
order and mechanism as Svensen et al. (2024), who report 50-72 % -> 0.6-1.3 %.

**This headline survived the physics fixes, and grew.** Measured on the defective plant the same
comparison gave 6.33 +/- 0.99 hours avoided at 6.4 sigma; corrected, it is 19.50 +/- 2.87 at
6.8 sigma. The corrected greenhouse is genuinely more humid (uncontrolled baseline 33 % -> 41 % of
the week in violation), so there is more to win and the controller wins it. That is the opposite
of what happened to every margin-based finding in this repository, and the reason is structural:
this study measures constraint satisfaction, which is robust to the plant, rather than expected
margin, which is not.

The controller still under-delivers on its own promise: it commits to epsilon = 10 % and realises
2.70 +/- 0.52 %. A finer candidate grid did NOT recover the gap -- it lets both controllers shave,
and the deterministic one shaves into violation while the chance-constrained one keeps its margin.

Two design choices make this the cleanest measurement in the repository:

1. **The simulator is its own predictor.** No surrogate, so surrogate error -- the confounder that
   invalidated every earlier control conclusion here -- cannot contaminate the comparison. (Two
   humidity surrogates were fitted and both failed validation; see
   ``greenflux.analysis.humidity_surrogate``.)
2. **Both controllers see the SAME imperfect forecast.** They differ only in whether they treat it
   as certain. Predicting with the true weather would have given the deterministic controller
   perfect foresight and rigged the comparison.

The metric is **violations, not expected margin**. Measuring expected margin is precisely how this
repository previously concluded, wrongly, that uncertainty modelling bought nothing: stochastic
optimisation pays where uncertainty threatens something irreversible -- here, a hard limit.

Usage: python examples/humidity_chance_constraint.py [hours] [start_day] [seed]
"""
import warnings; warnings.filterwarnings("ignore")
import sys, time
from dataclasses import replace
import numpy as np

from greenflux.analysis.humidity_control import choose_roof_opening
from greenflux.constants import celsius_to_kelvin
from greenflux.control.heating_actuator import HeatingActuator
from greenflux.control.heating_setpoint import ConstantSetpoint
from greenflux.control.pi_controller import PIControllerParameters
from greenflux.equations.psychrometrics import relative_humidity_from_vapour_pressure
from greenflux.projects.builder import (GreenhouseUnitWeatherControls,
                                        greenhouse_unit_weather_input_schedule)
from greenflux.simulators.forward import simulate_forward
from greenflux.studies.planning_common import (_build_study_unit, _initial_crop_state, _resolve_project,
                                                _resolve_weather, _study_calibration_profile)

LIMIT_RH   = 85.0          # Botrytis risk threshold, %
EPSILON    = 0.10          # tolerated violation probability for the chance constraint
# Roof openings the controllers may choose from. The chance-constrained controller takes the
# SMALLEST opening whose ensemble satisfies the limit, so a coarse grid makes it overshoot and
# spend gas it did not need: on the coarse grid below it committed to epsilon=0.10 and realised
# 0.90 %. GRID=coarse reproduces that earlier measurement.
import os
_COARSE = (0.0, 0.05, 0.1, 0.2, 0.35, 0.6)
_FINE = (0.0, 0.01, 0.02, 0.03, 0.05, 0.07, 0.1, 0.15, 0.2, 0.35, 0.6)
CANDIDATES = _COARSE if os.environ.get("GRID") == "coarse" else _FINE
N_SCEN     = 8
HOURS      = int(sys.argv[1]) if len(sys.argv) > 1 else 168
START_DAY  = int(sys.argv[2]) if len(sys.argv) > 2 else 40
SEED       = int(sys.argv[3]) if len(sys.argv) > 3 else 7
FORECAST_TEMP_SIGMA, FORECAST_SOLAR_SIGMA = 1.0, 0.25   # day-ahead forecast error

proj = _resolve_project("greenlight_led_bleiswijk", projects_root="projects")
unit = _build_study_unit(proj)   # profile applied: without it the unit under-vents vs the validated path
weather = _resolve_weather(proj, data_root="data/raw")
t0 = weather.records[0].time_s + START_DAY * 86400.0
profile = _study_calibration_profile(proj)   # carries the calibrated cover-condensation sink
base_schedule = greenhouse_unit_weather_input_schedule(
    weather, controls=GreenhouseUnitWeatherControls(), project=proj, calibration_profile=profile)

def actuator():
    return HeatingActuator(rated_capacity_w_m2=300.0, efficiency=0.9,
        controller=PIControllerParameters(proportional_gain=150.0, integral_gain=0.25, output_max=300.0))

def schedule_for(roof, temp_offset=0.0, solar_scale=1.0):
    """Weather schedule with a roof opening and an optional forecast perturbation."""
    def schedule(time_s, state):
        inputs = greenhouse_unit_weather_input_schedule(
            weather, controls=GreenhouseUnitWeatherControls(roof_opening=roof),
            project=proj, calibration_profile=profile)(time_s, state)
        if temp_offset or solar_scale != 1.0:
            inputs = replace(inputs,
                outside_temperature_k=inputs.outside_temperature_k + temp_offset,
                global_radiation_w_m2=inputs.global_radiation_w_m2 * solar_scale)
        return inputs
    return schedule

def step(state, hour, roof, temp_offset=0.0, solar_scale=1.0):
    s0 = t0 + hour * 3600.0
    return simulate_forward(unit, input_schedule=schedule_for(roof, temp_offset, solar_scale),
        setpoint=ConstantSetpoint(temperature_k=celsius_to_kelvin(18.0)), heating_actuator=actuator(),
        initial_state=state, start_s=s0, stop_s=s0 + 3600.0, dt_s=900.0, solver="ivp")

def rh_of(state):
    return 100.0 * relative_humidity_from_vapour_pressure(
        state.air_temperature_k - 273.15, state.vapour_pressure_pa)

rng = np.random.default_rng(SEED)
# ONE forecast realisation per hour, shared by every controller: they see the same information
forecast = [(float(rng.normal(0.0, FORECAST_TEMP_SIGMA)),
             float(np.exp(rng.normal(0.0, FORECAST_SOLAR_SIGMA)))) for _ in range(HOURS)]
# the ensemble the chance-constrained controller reasons over, around that forecast
ensemble = [[(float(rng.normal(0.0, FORECAST_TEMP_SIGMA)), float(np.exp(rng.normal(0.0, FORECAST_SOLAR_SIGMA))))
             for _ in range(N_SCEN)] for _ in range(HOURS)]

def run(name, pick_roof):
    state, violations, gas, traj = _initial_crop_state(), 0.0, 0.0, []
    t = time.perf_counter()
    for hour in range(HOURS):
        roof = pick_roof(state, hour)
        result = step(state, hour, roof)          # the PLANT runs on the REAL weather
        state = result.states()[-1]
        rh = rh_of(state)
        violations += 1.0 if rh > LIMIT_RH else 0.0
        gas += result.ledger.fuel_gas_kwh_m2
        traj.append((roof, rh))
    print("%-22s violations %5.1f h/%d (%4.1f%%)   gas %6.2f kWh/m2   mean roof %.3f   [%.0f s]"
          % (name, violations, HOURS, 100 * violations / HOURS, gas,
             float(np.mean([r for r, _ in traj])), time.perf_counter() - t))
    return violations, gas

def deterministic(state, hour):
    dt_, ds_ = forecast[hour]
    return choose_roof_opening(CANDIDATES,
        lambda roof: [rh_of(step(state, hour, roof, dt_, ds_).states()[-1])],
        limit=LIMIT_RH, epsilon=0.0)

def chance_constrained(state, hour):
    dt_, ds_ = forecast[hour]
    return choose_roof_opening(CANDIDATES,
        lambda roof: [rh_of(step(state, hour, roof, dt_ + a, ds_ * b).states()[-1])
                      for a, b in ensemble[hour]],
        limit=LIMIT_RH, epsilon=EPSILON)

print("humidity limit %.0f%% RH | epsilon %.2f | %d candidates | %d scenarios | %d h from day %d"
      % (LIMIT_RH, EPSILON, len(CANDIDATES), N_SCEN, HOURS, START_DAY))
run("always closed", lambda s, h: 0.0)
run("always open (0.6)", lambda s, h: 0.6)
run("reactive rule", lambda s, h: 0.35 if rh_of(s) > LIMIT_RH else 0.0)
run("deterministic MPC", deterministic)
run("chance-constrained MPC", chance_constrained)
