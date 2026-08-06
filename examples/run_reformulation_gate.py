"""Phase 2 reformulation gate — does dropping the light state buy anything worth having?

Phase 1 refuted joint concavity of the incumbent stage transition
``gain_t(L, l) = f_{t+1}(L + l) − f_t(L)``: the Hessian determinant is ``−f''(L)·f''(L + l)``,
negative for **any** strictly concave yield response. The biomass-only reformulation
``B_{t+1} = B_t + g_t(l_t)`` removes the ``−f_t(L)`` term and therefore removes that determinant.
This gate asks whether it does so at an acceptable price — or whether the per-day form ``g_d`` is
not concave in the first place, in which case it never restores anything.

RESULT
------
**VERDICT: AFFINE_ONLY.** The reformulation does not deliver a usable concave per-day response on
the real plant. The differenced daily form is non-concave on **19 of 112 days**, worst relative
slope increase **35.27263008432988** on day 97, against a relative tolerance of
**9.204644115024411e-06** — the same ``1e-9`` absolute tolerance ``YieldCurve.is_concave`` holds the
cumulative curves to, expressed on the cumulative curves' own slope scale. The control arm, the
incumbent cumulative form fitted from the *identical* runs, is clean: **0 of 112** non-concave,
worst relative slope increase **0.0**. A metric that condemned its own control would make this
``BLOCKED``; this one does not.

    concavity (primary discriminator)   non-concave days   worst rel. slope increase
    DAILY form (the reformulation)      19 of 112          35.27263008432988  (day 97)
    CUMULATIVE form (control)            0 of 112           0.0
    relative tolerance (1e-9 / median cumulative segment slope) 9.204644115024411e-06

The fidelity comparison was computed anyway, because the verdict rule needs its control arms — and
it points the *other* way, which is worth stating plainly rather than burying:

    profile        lamp W-d  measured   CUMULATIVE pred / rel.err / xbias   DAILY pred / rel.err / xbias
    constant         6720.0  0.378765   0.375508 / 0.008599 / 0.017         0.373477 / 0.013962 / 0.028
    front_loaded     6720.0  0.269150   0.375508 / 0.395161 / 0.784         0.278207 / 0.033647 / 0.067
    back_loaded      6720.0  0.251814   0.375508 / 0.491213 / 0.974         0.250013 / 0.007151 / 0.014
    mean relative error                 0.2983243526469163                  0.018253552924448618

The cumulative form returns **one** prediction for all three profiles because all three carry
identical total light — the declared blindness the surrogate family already owns, quantified as
``path_dependence_bias = 0.5041473880998648``. The daily form, which does see ordering, is
**16.34x** more accurate in the mean: the fidelity clause of the verdict rule reads
``daily − cumulative = -0.2800707997224677``, far below ``+0.5041473880998648``, so it does **not**
fire. The reformulation is refused on concavity alone, while being the better predictor: it is not
LP-representable as a concave response, not inaccurate.

In-sample, at the six fitted lamp levels, the daily form loses up to **0.004344 kg/m2** (0.98 % at
96 W) where the differenced samples are non-concave, and exactly ``0.0`` at the clamped extremes.
The cumulative control is exact to ``5.55e-17`` at every level, so the residual metric is well
posed.

    LP smoke: status=optimal, objective=-12.868643000336077, wall clock <1s (14 days, 2 regimes,
    4 scenarios, 1 contract, cumulative form). Sizing note only: the daily form would need
    112 x 20 = 2240 gain variables against today's 9 x 20 = 180 — 12.4x — at the study's
    dimensions. Arithmetic, not a benchmark; nothing was assembled or solved in the daily form.

What decides this gate, and why
-------------------------------

**The primary discriminator is the differenced concavity, and it was free.** Plan 02-01 measured it
as a by-product of its own trajectory run (``outputs/planning/yield_trajectories.json``), costing no
extra simulator time. Differencing a concave cumulative curve does not generally give concave daily
curves: with ``L_d(x) = C_d + d·(x − s_d)`` the chain rule gives
``g_d''(x) = d²·f''(L_d) − (d−1)²·f''(L_{d−1})``, so concavity of the daily form requires the
plant's curvature to decay **slower than ``(1 − 1/d)²`` per day**. It does not. 14 of the 19
offending days fall after day 56, the direction that constraint predicts as ``d`` grows.

**Fidelity is scored on varying profiles, not on constant levels.** On a constant-level run the
daily gains telescope back to the cumulative curve, so the two forms can differ there only through
the min-over-segments artefact of non-concave differenced samples — which measures the defect, not
the cost. Only trajectories whose light *ordering* varies at matched total light can separate the
two functional forms.

**The reference scale is ``path_dependence_bias``, not an invented threshold.** It is the surrogate
family's own declared error floor: three trajectories at identical total light spreading 50.4 %, the
bound "no map from cumulative light to cumulative yield can do better than". A difference small
against that floor is not a difference a planner can act on.

**The convexity half is a theorem, reported as one.** With state ``B`` alone the transition
``B_{t+1} = B_t + g_t(l_t)`` is affine in the state, so joint concavity in (state, control) holds by
construction for any concave ``g_t``. It is settled by reading the formula. No measurement of it is
evidence of anything, and presenting it as a discovery would repeat the confirmation-probe error
Phase 1's plan critique caught.

Declared limits are in the artifact's ``caveats`` (and in ``docs/internal/reformulation_gate.md``,
which is gitignored wholesale at ``.gitignore:56`` — the JSON is the authoritative record).

Usage: .venv/bin/python examples/run_reformulation_gate.py [--output PATH]
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import time
from pathlib import Path

from greenflux.analysis.economics import CropContract
from greenflux.analysis.planning_surrogate import MacroCoefficients
from greenflux.analysis.scenarios import PlanningScenario
from greenflux.analysis.stochastic_planning import PlanningInputs, solve_stochastic_plan
from greenflux.analysis.yield_response import (
    DailyYieldResponse,
    YieldResponse,
    daily_response_from_constant_level_runs,
    path_dependence_bias,
    profile_departure,
    response_from_constant_level_runs,
)

# --- inputs -----------------------------------------------------------------------------------

TRAJECTORIES_PATH = Path("outputs/planning/yield_trajectories.json")
DEFAULT_OUTPUT_PATH = Path("outputs/planning/reformulation_gate.json")

#: ``YieldCurve.is_concave`` applies an ABSOLUTE 1e-9 tolerance to slope differences. Daily gains
#: are ~57x smaller than the cumulative yields they are differenced from, so a raw count of
#: non-concave days on the daily form cannot be compared with the cumulative form's count on the
#: same footing. Dividing this absolute tolerance by the median cumulative segment slope puts both
#: forms on one RELATIVE scale, which is the scale the verdict rule is stated on.
CONCAVITY_ABSOLUTE_TOLERANCE = 1e-9

# The trajectory artifact serialises binary floating-point diagnostics to JSON and the gate
# recomputes them from the same samples.  This permits only round-trip noise, never a meaningful
# change to the statistic that decides the verdict.
CONCAVITY_METADATA_RELATIVE_TOLERANCE = 1e-12
CONCAVITY_METADATA_ABSOLUTE_TOLERANCE = 1e-12

#: The cumulative form evaluates EXACTLY at its own fitted sample points when the samples are
#: concave (``evaluate`` is a minimum over segment lines that touches every node). Its in-sample
#: residual is therefore a control arm that must read zero. This relative bound is set a priori,
#: six orders below anything the comparison could care about; a cumulative residual above it would
#: mean the residual metric is ill-posed and the verdict is BLOCKED, not AFFINE_ONLY.
IN_SAMPLE_CONTROL_RELATIVE_TOLERANCE = 1e-6

# --- the reduced LP instance, copied from examples/run_convexity_gate.py -----------------------
# Same 14 days / 2 regimes / four equiprobable scenarios / one off-take contract, and the same
# (cumulative_offtake, cost_and_penalty) pair that PlanningInputs.__post_init__ requires whenever a
# yield response is supplied (stochastic_planning.py:108-118).

LP_N_DAYS = 14
LP_REGIME_LENGTH_DAYS = 7
LP_BASE_TEMPERATURE_C = 10.0
LP_MIN_TEMPERATURE_C = 16.0
LP_MAX_TEMPERATURE_C = 24.0
LP_MAX_LIGHT_W_M2 = 120.0
LP_LIGHT_W_TO_MOL_M2_DAY = 0.2
LP_MAX_CO2_PPM = 0.0
LP_ELECTRICITY_PRICE_PER_KWH = 0.05
LP_CO2_PRICE_PER_KG = 0.10
LP_SPOT_PRICE_PER_KG = 10.0
LP_LIGHT_KWH_PER_W = 0.024
LP_CO2_KG_PER_PPM = 1e-4
LP_CVAR_WEIGHT = 0.0
LP_COEFFICIENTS = MacroCoefficients(
    gas_kwh_per_degreeday_m2=0.058,
    biomass_kg_per_light_mol=0.00012,
    biomass_kg_per_co2_ppm=0.0,
)
LP_CONTRACT_QUANTITY_KG_M2 = 0.15
LP_CONTRACT_PRICE_PER_KG = 80.0
LP_SHORTFALL_PENALTY_PER_KG = 120.0
LP_SURPLUS_PENALTY_PER_KG = 20.0
LP_TOLERANCE_FRACTION = 0.10

#: The off-take study's dimensions, for the sizing NOTE only (studies/offtake_two_layer/study.json:
#: horizon_days 112, 20 sampled scenarios, 9 delivery dates). Nothing is assembled at this size.
STUDY_HORIZON_DAYS = 112
STUDY_N_SCENARIOS = 20
STUDY_N_CONTRACTS = 9


def _load_trajectories(path: Path) -> dict:
    """Read Plan 02-01's measured artifact and check the shape this gate depends on.

    Raises :class:`ValueError` naming the missing piece rather than reading a partial artifact.
    The caller turns that into a ``BLOCKED`` verdict; this gate never regenerates the measurement,
    because re-running the plant after seeing a verdict is exactly the deviation the plan forbids.
    """

    if not path.exists():
        raise ValueError(f"the measured trajectories artifact is missing at {path}")
    payload = json.loads(path.read_text())
    required = (
        "provenance",
        "cumulative_solar_mol",
        "daily_cumulative_yield_kg_m2",
        "concavity",
        "daily_form",
        "varying_profiles",
    )
    missing = [key for key in required if key not in payload]
    if missing:
        raise ValueError(f"{path} is malformed: missing top-level keys {missing}")
    for key in ("n_non_concave", "non_concave_days", "worst_relative_slope_increase"):
        if key not in payload["daily_form"]:
            raise ValueError(f"{path} is malformed: daily_form has no '{key}'")
    if "non_concave_days" not in payload["concavity"]:
        raise ValueError(f"{path} is malformed: concavity has no 'non_concave_days'")
    if len(payload["daily_cumulative_yield_kg_m2"]) != len(
        payload["provenance"]["lamp_levels_w_m2"]
    ):
        raise ValueError(f"{path} is malformed: one trajectory per lamp level is required")
    return payload


def _fit_both(trajectories: dict) -> tuple[YieldResponse, DailyYieldResponse]:
    """Fit the incumbent and the challenger from **one** set of runs, full data, one model each.

    ``daily_response_from_constant_level_runs`` takes the same four arguments with the same
    meanings as ``response_from_constant_level_runs`` — the differencing happens inside — so it is
    impossible for the two forms to be fitted to different data. That is what makes the comparison
    about functional form and nothing else. No folds: the plan critique showed the leave-one-level-
    out scheme measured the non-concavity artefact rather than the cost of dropping the light state.
    """

    solar = tuple(float(x) for x in trajectories["cumulative_solar_mol"])
    lamps = tuple(float(x) for x in trajectories["provenance"]["lamp_levels_w_m2"])
    runs = tuple(
        tuple(float(y) for y in run) for run in trajectories["daily_cumulative_yield_kg_m2"]
    )
    k = float(trajectories["provenance"]["light_w_to_mol_m2_day"])
    cumulative = response_from_constant_level_runs(
        cumulative_solar_mol=solar,
        lamp_levels_w_m2=lamps,
        daily_yield_kg_m2=runs,
        light_w_to_mol_m2_day=k,
    )
    daily = daily_response_from_constant_level_runs(
        cumulative_solar_mol=solar,
        lamp_levels_w_m2=lamps,
        daily_yield_kg_m2=runs,
        light_w_to_mol_m2_day=k,
    )
    return cumulative, daily


def _worst_relative_slope_increase(curves) -> tuple[float, int | None]:
    """Largest upward step between consecutive segment slopes, relative to the slope it rises from.

    The same quantity Plan 02-01 recorded for the daily form, computed here for **both** forms from
    the same fit so the control arm is measured on the identical scale rather than asserted. A
    concave curve never steps upward and returns ``0.0``.
    """

    worst, worst_day = 0.0, None
    for curve in curves:
        slopes = curve.segment_slopes()
        for before, after in zip(slopes, slopes[1:]):
            if after <= before:
                continue
            relative = (after - before) / abs(before) if before != 0.0 else float("inf")
            if relative > worst:
                worst, worst_day = relative, curve.day
    return worst, worst_day


def _relative_tolerance(cumulative: YieldResponse) -> float:
    """``1e-9 / median cumulative segment slope`` — the two forms judged on one relative scale."""

    slopes = [slope for curve in cumulative.curves for slope in curve.segment_slopes()]
    return CONCAVITY_ABSOLUTE_TOLERANCE / statistics.median(slopes)


def _concavity(trajectories: dict, cumulative: YieldResponse, daily: DailyYieldResponse) -> dict:
    """Recompute the primary discriminator and validate its recorded metadata.

    The recorded Plan 02-01 values are provenance, not authority: a stale or corrupt summary must
    never decide this gate.  The verdict uses the freshly fitted values below, but only after the
    record agrees with them to JSON-round-trip precision.
    """

    measured = trajectories["daily_form"]
    control_days = list(trajectories["concavity"]["non_concave_days"])
    daily_days = list(daily.non_concave_days())
    daily_worst, daily_worst_day = _worst_relative_slope_increase(daily.curves)
    control_worst, control_worst_day = _worst_relative_slope_increase(cumulative.curves)
    tolerance = _relative_tolerance(cumulative)
    metadata_mismatches = []
    if measured["n_curve_days"] != len(daily.curves):
        metadata_mismatches.append("n_curve_days")
    if measured["n_non_concave"] != len(daily_days):
        metadata_mismatches.append("n_non_concave")
    if list(measured["non_concave_days"]) != daily_days:
        metadata_mismatches.append("non_concave_days")
    if measured.get("worst_day") != daily_worst_day:
        metadata_mismatches.append("worst_day")
    try:
        worst_matches = math.isclose(
            float(measured["worst_relative_slope_increase"]),
            daily_worst,
            rel_tol=CONCAVITY_METADATA_RELATIVE_TOLERANCE,
            abs_tol=CONCAVITY_METADATA_ABSOLUTE_TOLERANCE,
        )
    except (TypeError, ValueError):
        worst_matches = False
    if not worst_matches:
        metadata_mismatches.append("worst_relative_slope_increase")
    return {
        "source": str(TRAJECTORIES_PATH),
        "n_curve_days": len(daily.curves),
        "n_non_concave": len(daily_days),
        "non_concave_days": daily_days,
        "worst_relative_slope_increase": daily_worst,
        "worst_day": daily_worst_day,
        "relative_tolerance": tolerance,
        "absolute_tolerance": CONCAVITY_ABSOLUTE_TOLERANCE,
        "median_cumulative_segment_slope": CONCAVITY_ABSOLUTE_TOLERANCE / tolerance,
        "exceeds_relative_tolerance": daily_worst > tolerance,
        "recomputation_matches_artifact": not metadata_mismatches,
        "metadata_validation": {
            "matches_recomputation": not metadata_mismatches,
            "mismatched_fields": metadata_mismatches,
            "relative_tolerance": CONCAVITY_METADATA_RELATIVE_TOLERANCE,
            "absolute_tolerance": CONCAVITY_METADATA_ABSOLUTE_TOLERANCE,
        },
        "recomputed_worst_relative_slope_increase": daily_worst,
        "recomputed_worst_day": daily_worst_day,
        "control_cumulative": {
            "n_curve_days": trajectories["concavity"]["n_curve_days"],
            "n_non_concave": len(control_days),
            "non_concave_days": control_days,
            "worst_relative_slope_increase": control_worst,
            "worst_day": control_worst_day,
            "exceeds_relative_tolerance": control_worst > tolerance,
        },
    }


def _lamp_w_per_day(segments, horizon_days: int) -> tuple[float, ...]:
    """Expand a profile's ``[start_day, end_day, lamp_w]`` segments to one value per day.

    Day ``d`` covers the half-open interval ``(d − 1, d]``, matching how the trajectory's
    ``daily_cumulative_yield_kg_m2[d]`` is the state at the END of day ``d``.
    """

    out = []
    for day in range(1, horizon_days + 1):
        value = None
        for start, end, lamp_w in segments:
            if start < day <= end:
                value = float(lamp_w)
                break
        if value is None:
            raise ValueError(f"profile segments do not cover day {day}")
        out.append(value)
    return tuple(out)


def _score_profiles(
    trajectories: dict, cumulative: YieldResponse, daily: DailyYieldResponse
) -> dict:
    """Both forms' final-yield prediction on the three varying profiles, scored against the plant.

    This is where the forms **can** differ. On a constant-level run the daily gains telescope back
    to the cumulative curve, so a fidelity number measured there is the min-over-segments artefact
    of non-concave differencing, not the cost of dropping the light state.

    The cumulative form maps *cumulative* light to *cumulative* yield, so it is evaluated once at
    the profile's total light. **It is blind to ordering by construction**: all three profiles carry
    identical total lamp energy, so it returns the SAME prediction for all three. That blindness is
    the surrogate family's declared limit — it is precisely what ``path_dependence_bias`` measures —
    and not a defect introduced here. The daily form sums per-day gains and therefore does depend on
    ordering, though only through which day's curve each unit of light lands on.
    """

    solar = tuple(float(x) for x in trajectories["cumulative_solar_mol"])
    k = float(trajectories["provenance"]["light_w_to_mol_m2_day"])
    horizon = int(trajectories["provenance"]["horizon_days"])
    bias = float(trajectories["varying_profiles"]["path_dependence_bias"])

    rows = []
    for profile in trajectories["varying_profiles"]["profiles"]:
        lamp_w = _lamp_w_per_day(profile["segments"], horizon)
        measured = float(profile["daily_cumulative_yield_kg_m2"][-1])
        total_light_mol = solar[horizon] + k * sum(lamp_w)
        daily_light_mol = tuple(
            solar[d] - solar[d - 1] + k * lamp_w[d - 1] for d in range(1, horizon + 1)
        )
        predictions = {
            "cumulative_form": cumulative.curve_for_day(horizon).evaluate(total_light_mol),
            "daily_form": daily.predict_cumulative_kg_m2(
                daily_light_mol=daily_light_mol, first_day=1
            ),
        }
        row = {
            "name": profile["name"],
            "segments": [list(s) for s in profile["segments"]],
            "lamp_w_days": sum(lamp_w),
            "profile_departure": profile_departure(lamp_w),
            "total_light_mol": total_light_mol,
            "measured_final_kg_m2": measured,
        }
        for form, predicted in predictions.items():
            absolute = abs(predicted - measured)
            # A measured yield of exactly zero has no relative error; report null, never divide.
            relative = absolute / measured if measured != 0.0 else None
            row[form] = {
                "predicted_kg_m2": predicted,
                "absolute_error_kg_m2": absolute,
                "relative_error": relative,
                "relative_error_over_path_dependence_bias": (
                    None if relative is None else relative / bias
                ),
            }
        rows.append(row)

    def _mean(form: str) -> float | None:
        values = [row[form]["relative_error"] for row in rows]
        return None if any(v is None for v in values) else sum(values) / len(values)

    cumulative_mean, daily_mean = _mean("cumulative_form"), _mean("daily_form")
    cumulative_predictions = {row["cumulative_form"]["predicted_kg_m2"] for row in rows}
    return {
        "path_dependence_bias": bias,
        "matched_total_lamp_w_days": trajectories["varying_profiles"][
            "matched_total_lamp_w_days"
        ],
        "profiles": rows,
        "mean_relative_error": {
            "cumulative_form": cumulative_mean,
            "daily_form": daily_mean,
        },
        "daily_minus_cumulative_mean_relative_error": (
            None
            if cumulative_mean is None or daily_mean is None
            else daily_mean - cumulative_mean
        ),
        "cumulative_form_prediction_identical_across_profiles": len(cumulative_predictions) == 1,
    }


def _in_sample_residuals(
    trajectories: dict, cumulative: YieldResponse, daily: DailyYieldResponse
) -> dict:
    """Each form's final-yield error at the six lamp levels it was fitted on.

    Free, and informative. Where the differenced samples are concave the daily gains telescope and
    this is exactly zero; where they are not, ``DailyYieldCurve.evaluate`` takes a minimum over
    segment lines that dips below the interior nodes and the gap **is** the daily form's
    LP-representability loss. The cumulative form's residual is the control arm: it evaluates at its
    own fitted abscissae, so it must read zero, and a non-zero reading would mean the metric is
    ill-posed rather than the challenger being bad.
    """

    solar = tuple(float(x) for x in trajectories["cumulative_solar_mol"])
    lamps = tuple(float(x) for x in trajectories["provenance"]["lamp_levels_w_m2"])
    runs = trajectories["daily_cumulative_yield_kg_m2"]
    k = float(trajectories["provenance"]["light_w_to_mol_m2_day"])
    horizon = int(trajectories["provenance"]["horizon_days"])

    levels = []
    control_ok = True
    for index, lamp in enumerate(lamps):
        measured = float(runs[index][horizon])
        daily_light_mol = tuple(
            solar[d] - solar[d - 1] + k * lamp for d in range(1, horizon + 1)
        )
        daily_residual = (
            daily.predict_cumulative_kg_m2(daily_light_mol=daily_light_mol, first_day=1)
            - measured
        )
        control_residual = (
            cumulative.curve_for_day(horizon).evaluate(solar[horizon] + k * lamp * horizon)
            - measured
        )
        bound = IN_SAMPLE_CONTROL_RELATIVE_TOLERANCE * abs(measured)
        passed = abs(control_residual) <= bound
        control_ok = control_ok and passed
        levels.append(
            {
                "lamp_w_m2": lamp,
                "measured_final_kg_m2": measured,
                "daily_form_residual_kg_m2": daily_residual,
                "daily_form_relative_residual": (
                    daily_residual / measured if measured != 0.0 else None
                ),
                "control_cumulative_residual_kg_m2": control_residual,
                "control_cumulative_relative_residual": (
                    control_residual / measured if measured != 0.0 else None
                ),
                "control_within_tolerance": passed,
            }
        )
    return {
        "control_relative_tolerance": IN_SAMPLE_CONTROL_RELATIVE_TOLERANCE,
        "control_passed": control_ok,
        "worst_daily_form_residual_kg_m2": max(
            (abs(level["daily_form_residual_kg_m2"]) for level in levels), default=0.0
        ),
        "levels": levels,
    }


def _lp_instance(cumulative: YieldResponse) -> PlanningInputs:
    """The reduced instance of ``examples/run_convexity_gate.py``, on the **cumulative** form.

    Four equiprobable scenarios, the product of two temperatures and two solar levels, with the gas
    price tied to the temperature. Only the cumulative form is wired: the daily form is not
    representable in ``PlanningInputs`` today, and wiring it would require editing
    ``stochastic_planning.py``, which this plan forbids. That requirement is recorded as a named gap
    for Phase 4 instead.
    """

    scenarios = []
    for outdoor_c, gas_price in ((8.0, 0.04), (4.0, 0.08)):
        for solar in (5.0, 3.0):
            scenarios.append(
                PlanningScenario(
                    period_outdoor_temperature_c=(outdoor_c,) * LP_N_DAYS,
                    period_solar_light_sum_mol_m2_day=(solar,) * LP_N_DAYS,
                    gas_price_per_kwh=gas_price,
                    probability=0.25,
                )
            )
    contract = CropContract(
        quantity_kg_m2=LP_CONTRACT_QUANTITY_KG_M2,
        due_period=LP_N_DAYS,
        price_per_kg=LP_CONTRACT_PRICE_PER_KG,
        shortfall_penalty_per_kg=LP_SHORTFALL_PENALTY_PER_KG,
        surplus_penalty_per_kg=LP_SURPLUS_PENALTY_PER_KG,
        tolerance_fraction=LP_TOLERANCE_FRACTION,
    )
    return PlanningInputs(
        n_days=LP_N_DAYS,
        regime_length_days=LP_REGIME_LENGTH_DAYS,
        base_temperature_c=LP_BASE_TEMPERATURE_C,
        min_temperature_c=LP_MIN_TEMPERATURE_C,
        max_temperature_c=LP_MAX_TEMPERATURE_C,
        max_light_w_m2=LP_MAX_LIGHT_W_M2,
        light_w_to_mol_m2_day=LP_LIGHT_W_TO_MOL_M2_DAY,
        max_co2_ppm=LP_MAX_CO2_PPM,
        electricity_price_per_kwh=LP_ELECTRICITY_PRICE_PER_KWH,
        co2_price_per_kg=LP_CO2_PRICE_PER_KG,
        spot_price_per_kg=LP_SPOT_PRICE_PER_KG,
        light_kwh_per_w=LP_LIGHT_KWH_PER_W,
        co2_kg_per_ppm=LP_CO2_KG_PER_PPM,
        cdd_required_per_contract={},
        coefficients=LP_COEFFICIENTS,
        scenarios=tuple(scenarios),
        contracts=(contract,),
        cvar_weight=LP_CVAR_WEIGHT,
        settlement="cumulative_offtake",
        objective="cost_and_penalty",
        yield_response=cumulative,
        replan_day=0,
    )


def _wall_clock_bucket(seconds: float) -> str:
    """Coarse bucket, because the artifact must be byte-identical across two consecutive runs.

    A raw duration would make the JSON differ run to run and fail the determinism gate the plan
    also requires. The exact seconds are printed to stdout, where they cost nothing; the bucket is
    what the record carries.
    """

    for edge, label in ((1.0, "<1s"), (10.0, "1-10s"), (60.0, "10-60s")):
        if seconds < edge:
            return label
    return ">=60s"


def _lp_smoke(cumulative: YieldResponse) -> tuple[dict, float]:
    """Solve the reduced instance once on the cumulative form, and size the daily form on paper.

    Returns the record and the measured solve duration separately: the duration is printed but
    deliberately not stored, so the artifact stays byte-identical across two consecutive runs.

    The sizing half is **arithmetic, not a benchmark**: nothing is assembled or solved in the daily
    form. At the study's dimensions it would need one gain variable per day per scenario
    (112 x 20 = 2240) against today's one ``realized`` per contract per scenario (9 x 20 = 180),
    and ``regime_length_days: 1`` means that instance is re-solved daily.
    """

    inputs = _lp_instance(cumulative)
    started = time.perf_counter()
    result = solve_stochastic_plan(inputs)
    elapsed = time.perf_counter() - started
    daily_variables = STUDY_HORIZON_DAYS * STUDY_N_SCENARIOS
    cumulative_variables = STUDY_N_CONTRACTS * STUDY_N_SCENARIOS
    record = {
        "instance": {
            "n_days": LP_N_DAYS,
            "n_regimes": inputs.n_regimes(),
            "n_scenarios": len(inputs.scenarios),
            "n_contracts": len(inputs.contracts),
            "settlement": "cumulative_offtake",
            "objective": "cost_and_penalty",
            "form": "cumulative",
        },
        "status": result.status,
        "objective_value": result.expected_margin,
        "wall_clock_bucket": _wall_clock_bucket(elapsed),
        "wall_clock_note": (
            "The exact solve duration is printed to stdout, not stored: a raw duration would make "
            "this artifact differ between two consecutive runs and fail the determinism gate."
        ),
        "sizing_note": {
            "is_a_benchmark": False,
            "what_it_is": (
                "Arithmetic at the off-take study's dimensions. The daily form was never "
                "assembled or solved; Phase 4 must confirm these counts before any SDDP work "
                "depends on them."
            ),
            "study_horizon_days": STUDY_HORIZON_DAYS,
            "study_n_scenarios": STUDY_N_SCENARIOS,
            "study_n_contracts": STUDY_N_CONTRACTS,
            "daily_form_gain_variables": daily_variables,
            "cumulative_form_realized_variables": cumulative_variables,
            "variable_ratio": daily_variables / cumulative_variables,
            "re_solved_daily_at_regime_length_days": 1,
        },
        "phase_4_gap": (
            "Wiring the daily form into PlanningInputs would require changing "
            "stochastic_planning.py (the yield_response branch at :255-275 reads "
            "anchored_segments on a cumulative curve and bounds a single `realized` variable per "
            "contract). That change was NOT made here — it is out of this plan's scope — and is "
            "recorded as a named gap for Phase 4."
        ),
    }
    return record, elapsed


def _convexity(concavity: dict) -> dict:
    """One block, labelled a theorem. Not a probe, not a discovery, not evidence of anything."""

    return {
        "structural": True,
        "argument": (
            "B_{t+1} = B_t + g_t(l_t): the state enters the transition affinely, so joint "
            "concavity in (state, control) holds by construction. A theorem, not a measurement. "
            "Phase 1's NON_CONVEX verdict came from the -f_t(L_t) term this form does not contain."
        ),
        "measured": False,
        "n_non_concave": concavity["n_non_concave"],
        "control_cumulative_n_non_concave": concavity["control_cumulative"]["n_non_concave"],
        "note": (
            "Joint concavity of the reformulated transition being structural does NOT make the "
            "transition usable: it is concave in the control only where g_t itself is, and "
            "n_non_concave counts the days where it is not."
        ),
    }


VERDICT_RULE = (
    'BLOCKED if the trajectories artifact is missing, malformed, or its daily-form concavity '
    "metadata does not match a fresh computation; if any diagnostic's CONTROL "
    "ARM fails the same test it applies to the daily form (a metric that condemns the incumbent "
    "cannot condemn the challenger); or if the LP smoke solve does not return `optimal`. "
    "AFFINE_ONLY if daily_form.n_non_concave > 0 AND "
    "daily_form.worst_relative_slope_increase exceeds the relative tolerance the cumulative curves "
    "are held to (1e-9 / median cumulative segment slope, computed and recorded, so the two forms "
    "are judged on the same relative scale) -- the per-day form is then not LP-representable as a "
    "concave response, which is the whole basis of the reformulation; OR if the daily form's "
    "varying-profile error exceeds the cumulative form's by more than path_dependence_bias. "
    "Otherwise REFORMULATION_ADOPTED."
)


def _verdict(concavity: dict, varying: dict, residuals: dict, lp: dict) -> tuple[str, list[str]]:
    """Apply ``VERDICT_RULE``, checking every control arm before letting any metric decide."""

    blocked: list[str] = []
    control = concavity["control_cumulative"]
    metadata = concavity["metadata_validation"]
    if not metadata["matches_recomputation"]:
        blocked.append(
            "the daily-form concavity metadata does not match a fresh computation from the "
            "trajectory arrays (mismatched fields: "
            f"{', '.join(metadata['mismatched_fields'])}). The recorded summary is stale or "
            "corrupt, so it cannot support an AFFINE_ONLY or REFORMULATION_ADOPTED verdict."
        )
    if control["n_non_concave"] > 0 or control["exceeds_relative_tolerance"]:
        blocked.append(
            "the concavity CONTROL ARM failed its own test: the incumbent cumulative form is "
            f"non-concave on {control['n_non_concave']} day(s) with worst relative slope increase "
            f"{control['worst_relative_slope_increase']}. A metric that condemns the incumbent "
            "cannot convict the challenger, so this reading is ill-posed rather than decisive."
        )
    if not residuals["control_passed"]:
        blocked.append(
            "the in-sample residual CONTROL ARM failed: the cumulative form does not reproduce "
            "its own fitted levels within "
            f"{residuals['control_relative_tolerance']} relative, so the residual metric is "
            "ill-posed."
        )
    if varying["path_dependence_bias"] == 0.0:
        blocked.append(
            "path_dependence_bias is 0.0 — the three profiles produced identical yields, the "
            "reference scale collapsed, and the fidelity comparison has no denominator."
        )
    if lp["status"] != "optimal":
        blocked.append(f"the LP smoke solve returned status '{lp['status']}', not 'optimal'.")
    if blocked:
        return "BLOCKED", blocked

    concavity_trigger = (
        concavity["n_non_concave"] > 0 and concavity["exceeds_relative_tolerance"]
    )
    gap = varying["daily_minus_cumulative_mean_relative_error"]
    fidelity_trigger = gap is not None and gap > varying["path_dependence_bias"]
    if concavity_trigger or fidelity_trigger:
        return "AFFINE_ONLY", []
    return "REFORMULATION_ADOPTED", []


def _caveats(concavity: dict, varying: dict, lp: dict, verdict: str) -> list[str]:
    """The declared limits, written into the tracked artifact rather than only into prose.

    ``docs/internal/`` is gitignored wholesale (``.gitignore:56``), so a limits record kept only
    there would not survive in the repository. The repository's own history — a retracted external
    paper replication whose sign flips turned out to be a surrogate artefact — is that surrogate
    limits pass unnoticed when they are implied instead of written down.
    """

    departures = {
        row["name"]: row["profile_departure"] for row in varying["profiles"]
    }
    return [
        "1. THREE VARYING PROFILES IS A SMALL SAMPLE, AND THEY SHARE ONE SHAPE FAMILY. constant, "
        "front-loaded and back-loaded are step profiles at matched total lamp energy, not the "
        "smooth profiles a planner commits. profile_departure on each is "
        f"{departures} (0 is constant, 1 is a full-amplitude split), so the two informative test "
        "points sit at the extreme of the fitted family. A daily-form advantage measured there "
        "does not transfer unexamined to smoother plans, and neither does a cumulative-form "
        "penalty.",

        "2. THE CUMULATIVE FORM RETURNS ONE PREDICTION FOR ALL THREE PROFILES. All three carry "
        f"{varying['matched_total_lamp_w_days']} W-days of lamp energy and therefore identical "
        "total light, and the cumulative form maps total light to total yield. That blindness to "
        "ordering is the surrogate family's OWN declared limit — it is exactly what "
        f"path_dependence_bias = {varying['path_dependence_bias']} quantifies — and not a defect "
        "introduced by this comparison. It is why the fidelity clause of the verdict rule is "
        "differential (daily error MINUS cumulative error, against the bias) rather than "
        "absolute: an absolute test would condemn the incumbent for its declared limit.",

        "3. CONVEXITY OF THE REFORMULATED TRANSITION IS STRUCTURAL, NOT MEASURED. B_{t+1} = B_t + "
        "g_t(l_t) is affine in the state, so joint concavity in (state, control) follows for any "
        "concave g_t by reading the formula. No probe of it appears in this gate, deliberately: "
        "three of Phase 1's five probes confirmed a theorem while being presented as evidence, "
        "and that phase nearly shipped a CONVEX verdict measured on the one axis that cannot "
        "fail. The half that CAN fail is whether g_t is concave at all, which is the primary "
        "discriminator above.",

        "4. THE LP SIZING NOTE IS ARITHMETIC, NOT A BENCHMARK. The daily form was never assembled "
        "or solved. The smoke test solves the REDUCED instance "
        f"({lp['instance']['n_days']} days, {lp['instance']['n_regimes']} regimes, "
        f"{lp['instance']['n_scenarios']} scenarios, {lp['instance']['n_contracts']} contract) on "
        "the CUMULATIVE form only, and the counts "
        f"({lp['sizing_note']['daily_form_gain_variables']} vs "
        f"{lp['sizing_note']['cumulative_form_realized_variables']}, ratio "
        f"{lp['sizing_note']['variable_ratio']}) are multiplication at the study's dimensions. "
        "Phase 4 must confirm them against a real assembly before any SDDP work depends on them.",

        "5. PHASE 5's PAIRED DIFFERENCE WOULD BE CONFOUNDED BY ADOPTING THE DAILY FORM. Phase 4 "
        "guarantees the existing two-stage path is bit-for-bit unchanged, so the stochastic_mpc "
        "baseline keeps the CUMULATIVE form while a new multistage mode would use the DAILY one; "
        "the measured difference would then mix multistage-vs-two-stage with "
        "daily-vs-cumulative surrogate. .planning/PROJECT.md requires the baseline to stay the "
        "measuring stick (R6). Phase 5 must therefore score a THIRD ARM — stochastic_mpc on the "
        "daily form — so the two effects separate. This is recorded whichever way the verdict "
        f"goes; on this run the verdict is {verdict}, so it is a constraint on any future "
        "reinstatement rather than an immediate action.",

        "6. THE CONCAVITY VERDICT USES A FRESH RECOMPUTATION FROM PLAN 02-01'S RAW RUNS. "
        "The recorded n_non_concave, offending days, worst day and worst relative slope increase "
        f"in {concavity['source']} must match it before this gate can decide "
        f"(recomputation_matches_artifact = {concavity['recomputation_matches_artifact']}); "
        "a mismatch is BLOCKED rather than evidence for either verdict. No alternative fit, fold scheme, "
        "weighting or tolerance was tried after the verdict was visible.",

        "7. THE PROBE GRIDS STAY INSIDE EACH DAY'S MEASURED RANGE. "
        "DailyYieldResponse.stage_gain_concavity_violation has no clamp guard (Plan 02-02, "
        "decision 4), so a grid straying below a day's lowest measured light would read "
        "evaluate()'s flat-then-rising clamp as plant curvature. This gate never probes off-grid: "
        "concavity is read from the fitted sample points themselves, and every profile's per-day "
        "lamp level lies within the fitted [0, 120] W/m2 range.",

        "8. ONE PLANT, ONE SEASON, ONE PROJECT. Everything here is measured on "
        f"{concavity['source']}'s single 112-day run of "
        "projects/greenlight_led_bleiswijk against one weather year. Whether 19 of 112 becomes 5 "
        "or 50 on another season or another crop is unmeasured, and the verdict is stated for "
        "this instance.",
    ]


def _payload(trajectories: dict, cumulative, daily) -> tuple[dict, float]:
    """Assemble the artifact and apply the verdict rule; also return the LP's solve duration."""

    concavity = _concavity(trajectories, cumulative, daily)
    varying = _score_profiles(trajectories, cumulative, daily)
    residuals = _in_sample_residuals(trajectories, cumulative, daily)
    lp, lp_seconds = _lp_smoke(cumulative)
    verdict, blocked_reasons = _verdict(concavity, varying, residuals, lp)
    payload = {
        "provenance": {
            "generated_by": "examples/run_reformulation_gate.py",
            "trajectories_artifact": str(TRAJECTORIES_PATH),
            "trajectories_provenance": trajectories["provenance"],
            "requirement": "R11",
            "phase": "02-stage-transition-reformulation",
            "plan": "02-03",
        },
        "concavity": concavity,
        "varying_profiles": varying,
        "in_sample_residuals": residuals,
        "lp": lp,
        "convexity": _convexity(concavity),
        "verdict_rule": VERDICT_RULE,
        "verdict": verdict,
    }
    if blocked_reasons:
        payload["blocked_reasons"] = blocked_reasons
    payload["caveats"] = _caveats(concavity, varying, lp, verdict)
    return payload, lp_seconds


def _blocked_payload(reason: str) -> dict:
    """The artifact for a gate that could not run: same keys, nothing pretending to be measured."""

    return {
        "provenance": {
            "generated_by": "examples/run_reformulation_gate.py",
            "trajectories_artifact": str(TRAJECTORIES_PATH),
            "requirement": "R11",
            "phase": "02-stage-transition-reformulation",
            "plan": "02-03",
        },
        "concavity": {"n_non_concave": None, "control_cumulative": None},
        "varying_profiles": None,
        "in_sample_residuals": None,
        "lp": None,
        "convexity": {
            "structural": True,
            "argument": (
                "B_{t+1} = B_t + g_t(l_t): the state enters the transition affinely, so joint "
                "concavity in (state, control) holds by construction. A theorem, not a "
                "measurement. Phase 1's NON_CONVEX verdict came from the -f_t(L_t) term this "
                "form does not contain."
            ),
            "measured": False,
            "n_non_concave": None,
            "control_cumulative_n_non_concave": None,
        },
        "verdict_rule": VERDICT_RULE,
        "verdict": "BLOCKED",
        "blocked_reasons": [reason],
        "caveats": [
            "1. NOTHING WAS MEASURED. The gate could not read its input, so every diagnostic "
            "below is null. This is not a verdict on the reformulation.",
            "2. THE MEASUREMENT WAS NOT REGENERATED. Re-running the plant to produce a missing "
            "input after a gate has failed is exactly the deviation the plan forbids; the input "
            "is Plan 02-01's deliverable and must be restored there.",
            "3. CONVEXITY OF THE REFORMULATED TRANSITION IS STRUCTURAL, NOT MEASURED, and stays "
            "true regardless of this failure — it is a theorem about the formula.",
            "4. THE LP SIZING NOTE IS ARITHMETIC, NOT A BENCHMARK, and was not computed here.",
            "5. PHASE 5 MUST STILL SCORE A THIRD ARM (stochastic_mpc on the daily form) if the "
            "daily form is ever adopted, or its paired difference confounds multistage-vs-two-"
            "stage with daily-vs-cumulative surrogate.",
        ],
    }


def _print_report(payload: dict, lp_seconds: float | None) -> None:
    """Two concavity lines, one line per profile, the residual table and the LP smoke line."""

    print("Phase 2 reformulation gate")
    if payload["verdict"] == "BLOCKED" and payload.get("varying_profiles") is None:
        for reason in payload["blocked_reasons"]:
            print(f"  BLOCKED: {reason}")
        print(f"  VERDICT: {payload['verdict']}")
        return

    concavity = payload["concavity"]
    control = concavity["control_cumulative"]
    print("")
    print(f"  concavity (PRIMARY discriminator), relative tolerance "
          f"{concavity['relative_tolerance']:.6e}")
    print(f"    {'DAILY form (reformulation)':<32} {concavity['n_non_concave']:>3} of "
          f"{concavity['n_curve_days']} non-concave   worst rel. slope increase "
          f"{concavity['worst_relative_slope_increase']:.6e} (day {concavity['worst_day']})")
    print(f"    {'CUMULATIVE form (control arm)':<32} {control['n_non_concave']:>3} of "
          f"{control['n_curve_days']} non-concave   worst rel. slope increase "
          f"{control['worst_relative_slope_increase']:.6e} (day {control['worst_day']})")

    varying = payload["varying_profiles"]
    print("")
    print(f"  fidelity on three varying profiles, scaled by path_dependence_bias "
          f"{varying['path_dependence_bias']:.6f}")
    print(f"    {'profile':<14} {'measured':>10} {'CUM pred':>10} {'rel.err':>9} {'xbias':>7}"
          f" {'DAILY pred':>11} {'rel.err':>9} {'xbias':>7}  departure")
    for row in varying["profiles"]:
        cum, dly = row["cumulative_form"], row["daily_form"]
        print(
            f"    {row['name']:<14} {row['measured_final_kg_m2']:>10.6f} "
            f"{cum['predicted_kg_m2']:>10.6f} {cum['relative_error']:>9.6f} "
            f"{cum['relative_error_over_path_dependence_bias']:>7.3f} "
            f"{dly['predicted_kg_m2']:>11.6f} {dly['relative_error']:>9.6f} "
            f"{dly['relative_error_over_path_dependence_bias']:>7.3f}  "
            f"{row['profile_departure']:.3f}"
        )
    means = varying["mean_relative_error"]
    print(f"    {'mean relative error':<14} {'':>10} {'':>10} "
          f"{means['cumulative_form']:>9.6f} {'':>7} {'':>11} {means['daily_form']:>9.6f}")

    residuals = payload["in_sample_residuals"]
    print("")
    print(f"  in-sample residuals at the six fitted levels (control passed: "
          f"{residuals['control_passed']})")
    print(f"    {'lamp W/m2':>10} {'measured':>10} {'DAILY resid':>14} {'CUM resid (control)':>22}")
    for level in residuals["levels"]:
        print(
            f"    {level['lamp_w_m2']:>10.1f} {level['measured_final_kg_m2']:>10.6f} "
            f"{level['daily_form_residual_kg_m2']:>14.6e} "
            f"{level['control_cumulative_residual_kg_m2']:>22.6e}"
        )

    lp = payload["lp"]
    print("")
    seconds = "n/a" if lp_seconds is None else f"{lp_seconds:.3f}s"
    print(f"  LP smoke ({lp['instance']['form']} form, {lp['instance']['n_days']}d, "
          f"{lp['instance']['n_scenarios']} scenarios): status={lp['status']} "
          f"objective={lp['objective_value']:.12f} wall clock={seconds} "
          f"({lp['wall_clock_bucket']})")
    print(f"  LP sizing NOTE (arithmetic, not a benchmark): daily form "
          f"{lp['sizing_note']['daily_form_gain_variables']} gain variables vs cumulative "
          f"{lp['sizing_note']['cumulative_form_realized_variables']} realized variables "
          f"= {lp['sizing_note']['variable_ratio']:.1f}x at the study's dimensions")
    print("")
    print(f"  convexity: STRUCTURAL (a theorem, not a measurement) — "
          f"{payload['convexity']['structural']}")
    print(f"  VERDICT: {payload['verdict']}")
    for reason in payload.get("blocked_reasons", []):
        print(f"    BLOCKED because {reason}")


def main(output_path: Path = DEFAULT_OUTPUT_PATH) -> int:
    """Run the gate and write the verdict. Returns 0 for REFORMULATION_ADOPTED, 1 otherwise.

    A non-zero exit on AFFINE_ONLY (or BLOCKED) is the contract, exactly as Plan 02-01's generator
    exits 1 on a non-concave measurement: a refusal is a successful measurement of a plant that
    will not take a surrogate family, and it earns an exit code rather than being buried in a file.
    """

    lp_seconds: float | None = None
    try:
        trajectories = _load_trajectories(TRAJECTORIES_PATH)
        cumulative, daily = _fit_both(trajectories)
        payload, lp_seconds = _payload(trajectories, cumulative, daily)
    except (ValueError, KeyError, IndexError, json.JSONDecodeError) as exc:
        payload = _blocked_payload(f"{type(exc).__name__}: {exc}")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")

    _print_report(payload, lp_seconds)
    print(f"  written to {output_path}")
    return 0 if payload["verdict"] == "REFORMULATION_ADOPTED" else 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT_PATH)
    raise SystemExit(main(parser.parse_args().output))
