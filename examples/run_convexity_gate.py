"""Phase 1 convexity gate — does SDDP survive contact with this problem?

Requirement R1 asks whether the cost-to-go of the planning problem is convex in the state, and
ROADMAP Phase 1 criterion 2 asks whether the per-stage transition
``gain_t(L, l) = f_{t+1}(L + l) − f_t(L)`` is concave. SDDP needs both, and needs the second one
**jointly** in (state, control), not one axis at a time. This script measures all of it on a fixed
reduced instance and writes the verdict — either way — to a git-tracked JSON artifact.

RESULT
------
**VERDICT: NON_CONVEX.** SDDP does not survive this instance as the problem is currently
formulated. One of the two informative cost-to-go probes is refuted at both grid resolutions, and
the stage transition is measurably non-concave on the state axis and jointly in (state, control).
The control axis passes — as it structurally must, and therefore as no evidence at all.

    probe                       kind          coarse  fine    rel. violation (fine)
    linear_biomass              confirmation  True    True    2.035404e-16
    response_biomass            confirmation  True    True    3.786765e-16
    response_light_r0           confirmation  True    True    1.893383e-16
    response_light_midseason    INFORMATIVE   False   False   1.154490e-02   <- refuted
    response_light_study_range  INFORMATIVE   True    True    2.357972e-16

    stage transition, 20 of 20 days measured, 0 skipped (float noise floor 1e-12)
    control axis (cannot fail)  2.7755575615628914e-17  worst day 10  concave (noise floor)
    state axis                  4.1864664241176679e-03  worst day  1  VIOLATED
    joint (midpoint Jensen)     8.9389337493782466e-03  worst day  1  VIOLATED

Three of the five probes confirm a theorem rather than measuring anything: ``linear_biomass``,
``response_biomass`` and ``response_light_r0`` all sweep a state that enters the LP through an
affine right-hand side, where convexity of the cost follows from the LP's value being concave in
its right-hand side. Only the two midseason probes at ``replan_day = 7`` touch the module's single
non-affine state dependence, and ``response_light_midseason`` — the one whose grid stays inside the
anchor curve's measured range — is the one that fails. It fails at both resolutions
(coarse ``max_violation`` 0.21216116409886787, relative 2.438291e-02; fine 0.10045473578627018,
relative 1.154490e-02) against a tolerance of 8.701224177385165e-06, so the refutation is four
orders of magnitude clear of the tolerance and is not a resolution artefact.
``response_light_study_range`` passes only because its 300-700 mol grid sits above curve 7's
measured range of [35, 203] mol, where ``evaluate`` clamps and the anchoring term goes constant —
i.e. it passes by becoming affine again, not by exercising the dependence.

The stage-transition refutation is not carried by its worst day. Day 1 is the only day whose grid
runs past the measured range on the high side, so its reading is inflated by a clamp; excluding it
entirely, the state axis still reaches 0.000441942986448951 on day 7 and the joint measure
0.0007091289134829627 on day 3, both ~11 orders of magnitude above the noise floor. Days 12-20 read
at the noise floor because the curves' sample spacing outgrows the fixed grid and the sweep lands
inside one affine piece — those zeros are a statement about the grid, not about the plant.

The algebra agrees, so this is a property of the formulation rather than of these numbers: for
``g(L, l) = f(L + l) − f(L)`` the Hessian determinant is ``−f''(L)·f''(L + l)``, negative for ANY
strictly concave response. Concavity in the control alone was never able to fail.

Declared limits, in prose
-------------------------

**The yield response here is synthetic, not measured on the plant.** Building a measured
``YieldResponse`` means running the full simulator at six constant lamp levels over a whole cycle
(``studies/planning_common.py::_measure_yield_response``) — far outside a gate script. The analytic
saturating family below stands in for it. So what this gate tests is whether **the LP structure's**
value function is convex in the state and whether the **difference-of-concave stage form** is
jointly concave; it does not test what the plant's numbers are. Phase 4's measurement is where the
plant enters.

**Three of the five probes confirm a theorem rather than discovering anything.** Wherever the state
enters the LP through an affine right-hand side, convexity of the cost is a theorem — the optimal
value of a maximisation LP is concave in its right-hand side, so its negation is convex. That covers
every entry of ``initial_biomass_kg_m2`` (``stochastic_planning.py:231, 278, 279, 290``) and every
entry of ``initial_light_mol`` at ``replan_day == 0``, where ``anchored_segments`` sets
``predicted_now = 0.0`` (``yield_response.py:161-168``). The single non-affine state dependence in
the whole planning module is ``anchored_segments``' ``evaluate(realized_light_mol)`` at
``yield_response.py:166``, reachable only when ``replan_day > 0``. Only the two midseason probes
touch it, and they are labelled ``informative`` for that reason.

**Every probe runs at two grid resolutions.** A second difference only sees curvature at the spacing
it samples; a kink between two coarse grid points is invisible. A coarse pass that a fine grid
refutes is recorded as non-convex, never as convex.

**A two-stage tail value is not the multistage cost-to-go.** It errs in both directions: it can fail
on the ``anchored_segments`` receding-horizon correction that no SDDP stage problem contains, and it
can pass while the per-stage recursion underneath it is non-convex. The stage-transition block is
what speaks to the recursion.

Usage: .venv/bin/python examples/run_convexity_gate.py [output_path]
"""

from __future__ import annotations

import json
import math
from pathlib import Path

from greenflux.analysis.cost_to_go import convexity_verdict, cost_to_go_curve
from greenflux.analysis.economics import CropContract
from greenflux.analysis.planning_surrogate import MacroCoefficients
from greenflux.analysis.scenarios import PlanningScenario
from greenflux.analysis.stochastic_planning import PlanningInputs
from greenflux.analysis.yield_response import YieldResponse, response_from_constant_level_runs

# --- the reduced instance (fixed; there is no RNG anywhere in this script) --------------------

N_DAYS = 14
MIDSEASON_N_DAYS = 7
MIDSEASON_REPLAN_DAY = 7
REGIME_LENGTH_DAYS = 7
BASE_TEMPERATURE_C = 10.0
MIN_TEMPERATURE_C = 16.0
MAX_TEMPERATURE_C = 24.0
MAX_LIGHT_W_M2 = 120.0
LIGHT_W_TO_MOL_M2_DAY = 0.2
MAX_CO2_PPM = 0.0
ELECTRICITY_PRICE_PER_KWH = 0.05
CO2_PRICE_PER_KG = 0.10
SPOT_PRICE_PER_KG = 10.0
LIGHT_KWH_PER_W = 0.024
CO2_KG_PER_PPM = 1e-4
CVAR_WEIGHT = 0.0

COEFFICIENTS = MacroCoefficients(
    gas_kwh_per_degreeday_m2=0.058,
    biomass_kg_per_light_mol=0.00012,
    biomass_kg_per_co2_ppm=0.0,
)

CONTRACT_QUANTITY_KG_M2 = 0.15
CONTRACT_PRICE_PER_KG = 80.0
SHORTFALL_PENALTY_PER_KG = 120.0
SURPLUS_PENALTY_PER_KG = 20.0
TOLERANCE_FRACTION = 0.10

# --- the synthetic concave response (same analytic family as Plan 01-04's fixture) ------------

LAMP_LEVELS = (0.0, 24.0, 48.0, 72.0, 96.0, 120.0)
N_CURVE_DAYS = 21
SOLAR_MOL_PER_DAY = 5.0
SATURATION_KG_M2 = 0.30
SATURATION_RATE = 0.004

#: Floating-point noise floor for the stage-gain diagnostics, measured during Plan 01-01's
#: execution: a genuinely concave family returns ~2.8e-17, not exactly 0.0, because a collinear
#: triple on an affine piece is only collinear to within rounding. This floor sits ~5 orders above
#: that residue and ~10 orders below the 1e-2 scale of the gains themselves. Never compare a
#: stage-gain violation against ``== 0.0``.
STAGE_GAIN_NOISE_FLOOR = 1e-12

#: A maximum this close to the floor is not a clean pass; it is recorded as a caveat.
STAGE_GAIN_MARGINAL_FLOOR = 1e-14


def _synthetic_response() -> YieldResponse:
    """The saturating family ``y = 0.30·(1 − exp(−0.004·L))`` at six constant lamp levels.

    ``L_i(d) = SOLAR_MOL_PER_DAY·d + light_w_to_mol·lamp_i·d``, so every lamp level accumulates
    light linearly and the per-day curve is the exponential's own concave shape sampled at six
    points. Concavity is checked rather than assumed — an LP built on a non-concave curve is not
    the LP this gate claims to be probing.
    """

    cumulative_solar = tuple(SOLAR_MOL_PER_DAY * day for day in range(N_CURVE_DAYS + 1))
    trajectories = tuple(
        tuple(
            SATURATION_KG_M2
            * (
                1.0
                - math.exp(
                    -SATURATION_RATE
                    * (SOLAR_MOL_PER_DAY * day + LIGHT_W_TO_MOL_M2_DAY * lamp * day)
                )
            )
            for day in range(N_CURVE_DAYS + 1)
        )
        for lamp in LAMP_LEVELS
    )
    response = response_from_constant_level_runs(
        cumulative_solar_mol=cumulative_solar,
        lamp_levels_w_m2=LAMP_LEVELS,
        daily_yield_kg_m2=trajectories,
        light_w_to_mol_m2_day=LIGHT_W_TO_MOL_M2_DAY,
    )
    non_concave = response.non_concave_days()
    if non_concave:
        raise ValueError(
            f"the synthetic response is not concave on days {non_concave}; the gate would be "
            "measuring the fixture rather than the formulation"
        )
    return response


def _scenarios(n_days: int) -> tuple[PlanningScenario, ...]:
    """Four equiprobable scenarios: the product of two temperatures and two solar levels.

    Gas price is tied to the temperature — cold weather is dear weather — so the mild pair pays
    0.04/kWh and the cold pair 0.08/kWh. Constant over the horizon: this phase probes curvature in
    the state, not the weather process (that is Phase 2).
    """

    out = []
    for outdoor_c, gas_price in ((8.0, 0.04), (4.0, 0.08)):
        for solar in (5.0, 3.0):
            out.append(
                PlanningScenario(
                    period_outdoor_temperature_c=(outdoor_c,) * n_days,
                    period_solar_light_sum_mol_m2_day=(solar,) * n_days,
                    gas_price_per_kwh=gas_price,
                    probability=0.25,
                )
            )
    return tuple(out)


def _contract(n_days: int) -> CropContract:
    """The off-take obligation, due on the last day of whatever horizon is being probed."""

    return CropContract(
        quantity_kg_m2=CONTRACT_QUANTITY_KG_M2,
        due_period=n_days,
        price_per_kg=CONTRACT_PRICE_PER_KG,
        shortfall_penalty_per_kg=SHORTFALL_PENALTY_PER_KG,
        surplus_penalty_per_kg=SURPLUS_PENALTY_PER_KG,
        tolerance_fraction=TOLERANCE_FRACTION,
    )


def _inputs(
    *, yield_response: YieldResponse | None, replan_day: int, n_days: int
) -> PlanningInputs:
    """The reduced planning instance.

    ``settlement="cumulative_offtake"`` and ``objective="cost_and_penalty"`` are not choices here:
    ``PlanningInputs.__post_init__`` refuses a yield response under any other pair
    (``stochastic_planning.py:108-118``), and the two linear probes use the same pair so that the
    only difference between the linear and response paths is the response itself.

    ``cdd_required_per_contract`` is left empty on purpose. This phase probes the biomass and light
    axes; a maturation constraint would add a second, unrelated kink to the value function.
    """

    return PlanningInputs(
        n_days=n_days,
        regime_length_days=REGIME_LENGTH_DAYS,
        base_temperature_c=BASE_TEMPERATURE_C,
        min_temperature_c=MIN_TEMPERATURE_C,
        max_temperature_c=MAX_TEMPERATURE_C,
        max_light_w_m2=MAX_LIGHT_W_M2,
        light_w_to_mol_m2_day=LIGHT_W_TO_MOL_M2_DAY,
        max_co2_ppm=MAX_CO2_PPM,
        electricity_price_per_kwh=ELECTRICITY_PRICE_PER_KWH,
        co2_price_per_kg=CO2_PRICE_PER_KG,
        spot_price_per_kg=SPOT_PRICE_PER_KG,
        light_kwh_per_w=LIGHT_KWH_PER_W,
        co2_kg_per_ppm=CO2_KG_PER_PPM,
        cdd_required_per_contract={},
        coefficients=COEFFICIENTS,
        scenarios=_scenarios(n_days),
        contracts=(_contract(n_days),),
        cvar_weight=CVAR_WEIGHT,
        settlement="cumulative_offtake",
        objective="cost_and_penalty",
        yield_response=yield_response,
        replan_day=replan_day,
    )


def _grid(start: float, stop: float, step: float) -> tuple[float, ...]:
    """A uniform grid built as ``start + step·i`` so the spacings stay exactly comparable."""

    count = int(round((stop - start) / step)) + 1
    return tuple(start + step * i for i in range(count))


def _refine(grid: tuple[float, ...]) -> tuple[float, ...]:
    """The same span at half the spacing.

    A second difference only measures curvature at the spacing it samples, so a coarse grid can
    report convex on a function a finer grid refutes. Halving the spacing over the identical span
    is the cheapest independent check available, and the two verdicts are both recorded.
    """

    step = (grid[-1] - grid[0]) / (len(grid) - 1) / 2.0
    return tuple(grid[0] + step * i for i in range(2 * (len(grid) - 1) + 1))


def _verdict_dict(verdict) -> dict:
    """Flatten a :class:`ConvexityVerdict` into JSON, keeping the grid, costs and statuses."""

    return {
        "grid": [sample.state_value for sample in verdict.samples],
        "costs": [sample.cost for sample in verdict.samples],
        "statuses": [sample.status for sample in verdict.samples],
        "second_differences": list(verdict.second_differences),
        "is_convex": verdict.is_convex,
        "max_violation": verdict.max_violation,
        "relative_violation": verdict.relative_violation,
        "tolerance": verdict.tolerance,
    }


def _assert_grid_guards(
    *,
    name: str,
    axis: str,
    grid: tuple[float, ...],
    response: YieldResponse | None,
    replan_day: int,
    n_days: int,
) -> dict:
    """Refuse a grid that would measure a clamp instead of the formulation.

    Two guards, both raising rather than silently producing a number:

    * **biomass** — the contract's tolerance band must lie inside the grid, otherwise the sweep
      never crosses the kink that makes the value function interesting.
    * **midseason light** — the grid must start at or above ``lo`` of curve ``replan_day``, because
      :meth:`YieldCurve.evaluate` clamps flat below ``lo`` and would manufacture a convex kink that
      belongs to the clamp, not the plant. This is the same policy Plan 01-01's low-side guard
      applies on the stage axis; applying opposite clamp policies in two plans of one phase is not
      acceptable.

    The high side is **reported, not raised** — the plan fixes these grids, and the study-range
    probe deliberately sits where the studies operate rather than where the curve was measured.
    """

    notes: dict = {}
    if axis == "biomass":
        contract = _contract(n_days)
        lower, upper = contract.lower_band_kg_m2(), contract.upper_band_kg_m2()
        if not (grid[0] <= lower <= upper <= grid[-1]):
            raise ValueError(
                f"probe '{name}': the biomass grid [{grid[0]}, {grid[-1]}] does not contain the "
                f"contract band [{lower}, {upper}]"
            )
        notes["contract_band_kg_m2"] = [lower, upper]
    elif axis == "cumulative_light" and replan_day > 0 and response is not None:
        curve = response.curve_for_day(replan_day)
        lo, hi = curve.cumulative_light_mol[0], curve.cumulative_light_mol[-1]
        if grid[0] < lo:
            raise ValueError(
                f"probe '{name}': the light grid starts at {grid[0]} mol, below lo={lo} mol of "
                f"curve {replan_day}. evaluate() clamps flat below lo, so the anchoring term "
                "would stop falling where the plant's still does — a convex kink manufactured by "
                "the clamp, not by the formulation. Offset the grid: lo grows with the day index."
            )
        notes["anchor_curve_range_mol"] = [lo, hi]
        notes["anchor_above_measured_range"] = grid[0] > hi
    return notes


def _probe(
    name: str,
    kind: str,
    *,
    yield_response: YieldResponse | None,
    axis: str,
    replan_day: int,
    n_days: int,
    coarse_grid: tuple[float, ...],
) -> dict:
    """Sweep one state axis at two grid resolutions and record both verdicts.

    ``kind`` is ``"confirmation"`` where the state enters through an affine right-hand side (the
    convexity is a theorem and the sweep checks arithmetic and solver behaviour) and
    ``"informative"`` where it enters through ``anchored_segments``' ``evaluate`` at
    ``replan_day > 0`` — the only place a numerical sweep can learn something the algebra does not
    already give.

    A ``ValueError`` from the sweep (a non-optimal solve, a NaN value, a rejected grid) is caught
    and returned as ``"error"``. A solver failure is not a convexity refutation and must never be
    filed as one; the caller turns it into a ``BLOCKED`` verdict.
    """

    probe: dict = {
        "name": name,
        "kind": kind,
        "axis": axis,
        "replan_day": replan_day,
        "n_days": n_days,
        "yield_response": yield_response is not None,
    }
    try:
        probe.update(
            _assert_grid_guards(
                name=name,
                axis=axis,
                grid=coarse_grid,
                response=yield_response,
                replan_day=replan_day,
                n_days=n_days,
            )
        )
        inputs = _inputs(
            yield_response=yield_response, replan_day=replan_day, n_days=n_days
        )
        for label, grid in (("coarse", coarse_grid), ("fine", _refine(coarse_grid))):
            samples = cost_to_go_curve(inputs, axis=axis, grid=grid)
            probe[label] = _verdict_dict(convexity_verdict(samples))
    except (ValueError, KeyError) as exc:
        probe["error"] = f"{type(exc).__name__}: {exc}"
        return probe
    probe["resolutions_agree"] = probe["coarse"]["is_convex"] == probe["fine"]["is_convex"]
    return probe


def _saturation_state_value(probe: dict) -> float | None:
    """The first grid point at which a probe's cost-to-go stops moving, or ``None``.

    Reported because on the response path the value function flattens well before the contract
    band: the day-14 curve already supplies enough unaided, so the band is not the operative kink
    there and presenting it as such would misdescribe what the probe sampled.
    """

    verdict = probe.get("coarse")
    if verdict is None:
        return None
    costs = verdict["costs"]
    scale = max((abs(c) for c in costs), default=0.0) or 1.0
    for index in range(1, len(costs)):
        if abs(costs[index] - costs[index - 1]) <= 1e-9 * scale:
            return verdict["grid"][index - 1]
    return None


def _interior_breakpoints(curve, lo: float, hi: float) -> int:
    """How many of a curve's sample points fall strictly inside ``(lo, hi)``.

    Zero means the swept window lies inside a single affine piece, where every second difference
    is identically zero **by construction**. A reading of 0.0 there is a statement about the grid,
    not about the plant, and must not be reported as concavity.
    """

    return sum(1 for x in curve.cumulative_light_mol if lo < x < hi)


def _stage_gain_sweep(response: YieldResponse) -> dict:
    """Curvature of ``gain_t(L, l) = f_{t+1}(L + l) − f_t(L)`` on all three axes, every day.

    The control axis cannot fail while the measured curves are concave — the gain is curve
    ``day + 1`` translated by two constants of the stage, and translation preserves curvature. The
    state axis and the joint midpoint-Jensen check are the halves that can, because the base term
    enters negated and ``−f_t(L)`` is convex.
    """

    days_checked: list[int] = []
    skipped: list[dict] = []
    per_day: list[dict] = []
    clamp_days: list[int] = []
    single_piece_days: list[int] = []
    worst = {"control": (0.0, None), "state": (0.0, None), "joint": (0.0, None)}

    for day in range(1, N_CURVE_DAYS):
        base_L = SOLAR_MOL_PER_DAY * day
        # The `SOLAR_MOL_PER_DAY +` offset is LOAD-BEARING. `lo` of curve `day + 1` is
        # SOLAR_MOL_PER_DAY*(day + 1) while base_L is SOLAR_MOL_PER_DAY*day, so a stage grid
        # starting at 0.0 sits below the low-side clamp for EVERY day: Plan 01-01's guard would
        # reject all 20, `days_checked` would be 0, and an empty maximum would read 0.0 and print
        # CONVEX on no measurements at all. That is plan-critique finding #1.
        stage_grid = tuple(SOLAR_MOL_PER_DAY + 2.5 * i for i in range(9))
        state_grid = tuple(base_L + 5.0 * i for i in range(9))
        try:
            control = response.stage_gain_concavity_violation(
                day=day, cumulative_light_mol=base_L, stage_light_grid=stage_grid
            )
            state = response.stage_gain_state_curvature(
                day=day, cumulative_light_grid=state_grid, stage_light_mol=20.0
            )
            joint = response.stage_gain_joint_violation(
                day=day, cumulative_light_grid=state_grid, stage_light_grid=stage_grid
            )
            gain = response.stage_gain(
                day=day, cumulative_light_mol=base_L, stage_light_mol=20.0
            )
        except (ValueError, KeyError) as exc:
            skipped.append({"day": day, "reason": f"{type(exc).__name__}: {exc}"})
            continue

        # The high side is not guarded by yield_response on the state axis, so record where the
        # grids run past the measured range rather than letting a clamp pass unremarked.
        curve_now = response.curve_for_day(day)
        curve_next = response.curve_for_day(day + 1)
        hi_now = curve_now.cumulative_light_mol[-1]
        hi_next = curve_next.cumulative_light_mol[-1]
        if state_grid[-1] > hi_now or state_grid[-1] + stage_grid[-1] > hi_next:
            clamp_days.append(day)

        # The curves' sample spacing grows as 0.2*24*day mol while the fixed grids stay 40-65 mol
        # wide, so past a certain day the whole sweep sits inside ONE affine piece of both curves
        # and every second difference is zero by construction. Counting the breakpoints actually
        # straddled is what distinguishes "measured concave" from "measured nothing".
        breakpoints = _interior_breakpoints(
            curve_now, state_grid[0], state_grid[-1]
        ) + _interior_breakpoints(
            curve_next, state_grid[0] + stage_grid[0], state_grid[-1] + stage_grid[-1]
        )
        if breakpoints == 0:
            single_piece_days.append(day)

        days_checked.append(day)
        per_day.append(
            {
                "day": day,
                "stage_gain_kg_m2": gain,
                "control": control,
                "state": state,
                "joint": joint,
                "interior_breakpoints_straddled": breakpoints,
            }
        )
        for key, value in (("control", control), ("state", state), ("joint", joint)):
            if value > worst[key][0] or worst[key][1] is None:
                worst[key] = (value, day)

    return {
        "days_checked": len(days_checked),
        "days": days_checked,
        "skipped_days": skipped,
        "days_with_high_side_clamp": clamp_days,
        "days_inside_one_affine_piece": single_piece_days,
        "noise_floor": STAGE_GAIN_NOISE_FLOOR,
        "max_control_violation": worst["control"][0],
        "worst_control_day": worst["control"][1],
        "max_state_curvature": worst["state"][0],
        "worst_state_day": worst["state"][1],
        "max_joint_violation": worst["joint"][0],
        "worst_joint_day": worst["joint"][1],
        "per_day": per_day,
    }


def _caveats(probes: list[dict], stage_gain: dict) -> list[str]:
    """The declared limits, written into the tracked artifact rather than only into prose.

    ``docs/internal/`` is gitignored wholesale (``.gitignore:56``), so a limits record kept only
    there would not survive in the repository. The repository's own history is that surrogate
    artefacts pass unnoticed when limits are implied instead of written down.
    """

    by_name = {probe["name"]: probe for probe in probes}
    saturation = _saturation_state_value(by_name.get("response_biomass", {}))
    contract = _contract(N_DAYS)

    out = [
        "1. SYNTHETIC RESPONSE. The yield response is the analytic saturating family "
        f"y = {SATURATION_KG_M2}*(1 - exp(-{SATURATION_RATE}*L)) sampled at six constant lamp "
        "levels, not a response measured on the plant. Measuring one requires full-cycle "
        "simulator runs at every lamp level (studies/planning_common.py::_measure_yield_response) "
        "and is outside this phase. The gate therefore tests the curvature of the LP STRUCTURE "
        "and of the difference-of-concave stage form; it does not test the plant's numbers. "
        "Phase 4's measurement is where the plant enters.",

        "2. THREE PROBES CONFIRM A THEOREM. Wherever the state enters the LP through an affine "
        "right-hand side, convexity of the cost-to-go is a theorem, not a measurement: the optimal "
        "value of a maximisation LP is concave in its right-hand side, so its negation is convex. "
        "That covers every entry of initial_biomass_kg_m2 (stochastic_planning.py:231, 278, 279, "
        "290) and every entry of initial_light_mol at replan_day == 0, where anchored_segments "
        "sets predicted_now = 0.0. linear_biomass, response_biomass and response_light_r0 are "
        "therefore CONFIRMATION probes: they check arithmetic, assembly and solver behaviour and "
        "cannot discover non-convexity. The module's only non-affine state dependence is "
        "anchored_segments' evaluate(realized_light_mol) at yield_response.py:166, reachable only "
        "when replan_day > 0; the two midseason probes are the INFORMATIVE ones.",

        "3. BIOMASS IS A TRANSLATION, AND THE VALUE FUNCTION SATURATES BEFORE THE BAND. With a "
        "response configured, anchored_segments shifts every affine piece by "
        "realized_yield - predicted_now, so initial_biomass_kg_m2 is a pure translation of the "
        "attainable production set. On this instance the response_biomass cost-to-go goes flat at "
        f"b = {saturation!r} kg/m2, while the contract band is "
        f"[{contract.lower_band_kg_m2()}, {contract.upper_band_kg_m2()}] kg/m2 — the day-14 curve "
        "already supplies 0.073-0.241 kg/m2 unaided. The band is inside the swept grid, as "
        "required, but it is not the operative kink on that probe and must not be presented as "
        "one.",

        "4. THE SURPLUS PENALTY NEVER BINDS ON THE RESPONSE PATH. realized is a free cvxpy "
        "variable bounded ABOVE only by the affine pieces (stochastic_planning.py:271-275), so "
        "the planner lowers it into the band whenever it would otherwise exceed the upper bound. "
        "The three response probes therefore sample a value function with ONE kink (the shortfall "
        "side), not two. A formulation that bounded realized from below as well would present a "
        "different value function and this verdict would not transfer to it.",

        "5. ONE COMBINATION IS OMITTED. (yield_response=None, axis='cumulative_light') is not "
        "probed: stochastic_planning.py:253 builds cumulative_light, but only the response branch "
        "at :265-275 consumes it, so initial_light_mol is inert on the linear path. The sweep "
        "would return a constant cost and a meaningless pass.",

        f"6. THE VERDICT COVERS cvar_weight == {CVAR_WEIGHT} ONLY. stochastic_planning.py:339 "
        "declares a single global eta — a TERMINAL CVaR of the season margin, which has no "
        "stagewise decomposition. SDDP under risk aversion needs a nested/dynamic risk measure, "
        "which is a different policy, a different recursion and a different number. "
        "studies/plan_risk_contract runs cvar_weight: 0.3, so this limit is not hypothetical.",

        "7. A TWO-STAGE TAIL VALUE IS NOT THE MULTISTAGE COST-TO-GO. The probes sample the optimal "
        "value of a problem whose whole remaining trajectory is committed here-and-now. It errs in "
        "both directions: it can FAIL on the anchored_segments receding-horizon correction, which "
        "no SDDP stage problem contains at all, and it can PASS while the per-stage recursion "
        "underneath it is non-convex. The stage-transition curvature block, not the LP probes, is "
        "what speaks to the recursion SDDP would actually build.",
    ]

    study_probe = by_name.get("response_light_study_range", {})
    if study_probe.get("anchor_above_measured_range"):
        lo, hi = study_probe.get("anchor_curve_range_mol", [None, None])
        out.append(
            "8. THE STUDY-RANGE PROBE SITS ABOVE THE ANCHOR CURVE'S MEASURED RANGE. Its grid runs "
            f"{study_probe['coarse']['grid'][0]}-{study_probe['coarse']['grid'][-1]} mol while "
            f"curve {MIDSEASON_REPLAN_DAY} was measured over [{lo}, {hi}] mol, so "
            "anchored_segments' evaluate() returns the clamped end value at every grid point and "
            "predicted_now is CONSTANT across the sweep. That makes the anchoring term affine "
            "again on this probe: it reports the magnitude the studies operate at, but it does "
            "not exercise the non-affine dependence the way response_light_midseason does. The "
            "grid was NOT moved to avoid this — the studies really do run there, and moving it "
            "would have been tuning."
        )

    if stage_gain["days_with_high_side_clamp"]:
        out.append(
            "9. HIGH-SIDE CLAMP ON SOME STAGE-GAIN DAYS. yield_response guards the stage grids "
            "from below but not from above on the state axis, and the prescribed state grid "
            f"(base_L .. base_L+40 mol) runs past the measured range on day(s) "
            f"{stage_gain['days_with_high_side_clamp']}, where the curves are still narrow. "
            "evaluate() clamps flat above hi, which turns the base term's concave kink into a "
            "convex one and can inflate the state and joint readings on exactly those days. The "
            "grids were NOT changed — they are fixed by the plan — so the reading is reported "
            "with the affected days named. Compare the worst days against this list before "
            "attributing a violation to the formulation."
        )

    if stage_gain["days_inside_one_affine_piece"]:
        out.append(
            "10. SOME STAGE-GAIN DAYS MEASURED NOTHING. The curves' sample spacing grows as "
            "0.2*24*day mol while the prescribed grids stay 40-65 mol wide, so on day(s) "
            f"{stage_gain['days_inside_one_affine_piece']} the whole sweep sits inside a SINGLE "
            "affine piece of both curves and every second difference is zero by construction. "
            "Those days read at the float noise floor because nothing was straddled, NOT because "
            "the transition is concave there — the per_day field "
            "'interior_breakpoints_straddled' records how many breakpoints each day actually "
            "crossed. This cuts the same way as plan-critique finding #3: a grid too coarse for "
            "the kinks reports concave on a function that is not. It therefore weakens the "
            "zero readings, never the positive ones."
        )

    for key, label in (
        ("max_control_violation", "control"),
        ("max_state_curvature", "state"),
        ("max_joint_violation", "joint"),
    ):
        value = stage_gain[key]
        if STAGE_GAIN_MARGINAL_FLOOR <= value < STAGE_GAIN_NOISE_FLOOR:
            out.append(
                f"MARGINAL PASS on the stage-gain {label} axis: {value!r} is within two orders of "
                f"the {STAGE_GAIN_NOISE_FLOOR} noise floor. That is not a clean pass and should "
                "not be read as one."
            )

    out.append(
        "GRID WIDENING: none applied. Every grid is exactly the one the plan tabulates; no grid, "
        "tolerance or instance parameter was adjusted after seeing a verdict."
    )
    return out


def _payload(probes: list[dict], stage_gain: dict, response: YieldResponse) -> dict:
    """Assemble the artifact and compute the three-branch verdict."""

    contract = _contract(N_DAYS)
    errored = [probe["name"] for probe in probes if "error" in probe]

    if errored or stage_gain["days_checked"] == 0:
        verdict = "BLOCKED"
    else:
        probes_convex = all(
            probe["coarse"]["is_convex"]
            and probe["fine"]["is_convex"]
            and probe["resolutions_agree"]
            for probe in probes
        )
        stage_concave = all(
            stage_gain[key] < STAGE_GAIN_NOISE_FLOOR
            for key in (
                "max_control_violation",
                "max_state_curvature",
                "max_joint_violation",
            )
        )
        verdict = "CONVEX" if probes_convex and stage_concave else "NON_CONVEX"

    payload = {
        "instance": {
            "n_days": N_DAYS,
            "midseason_n_days": MIDSEASON_N_DAYS,
            "midseason_replan_day": MIDSEASON_REPLAN_DAY,
            "regime_length_days": REGIME_LENGTH_DAYS,
            "n_scenarios": len(_scenarios(N_DAYS)),
            "cvar_weight": CVAR_WEIGHT,
            "contract": {
                "quantity_kg_m2": contract.quantity_kg_m2,
                "lower_band_kg_m2": contract.lower_band_kg_m2(),
                "upper_band_kg_m2": contract.upper_band_kg_m2(),
            },
            "settlement": "cumulative_offtake",
            "objective": "cost_and_penalty",
        },
        "response": {
            "synthetic": True,
            "n_curve_days": N_CURVE_DAYS,
            "lamp_levels_w_m2": list(LAMP_LEVELS),
            "saturation_kg_m2": SATURATION_KG_M2,
            "saturation_rate": SATURATION_RATE,
            "non_concave_days": list(response.non_concave_days()),
        },
        "probes": probes,
        "stage_gain": stage_gain,
        "verdict": verdict,
    }
    if errored:
        payload["blocked_reason"] = f"probes errored: {errored}"
    elif stage_gain["days_checked"] == 0:
        payload["blocked_reason"] = (
            "the stage-gain sweep measured zero days; an empty maximum reads 0.0 and would pass "
            "vacuously"
        )
    payload["caveats"] = _caveats(probes, stage_gain)
    return payload


def _print_report(payload: dict) -> None:
    """One line per probe and one per stage-gain axis, in the style of the other examples."""

    print("Phase 1 convexity gate")
    print(f"  instance: n_days={N_DAYS} (midseason {MIDSEASON_N_DAYS}), "
          f"{payload['instance']['n_scenarios']} scenarios, cvar_weight={CVAR_WEIGHT}")
    print("")
    print(f"  {'probe':<28} {'kind':<13} {'coarse':<8} {'fine':<8} {'rel. violation (fine)'}")
    for probe in payload["probes"]:
        if "error" in probe:
            print(f"  {probe['name']:<28} {probe['kind']:<13} ERROR: {probe['error']}")
            continue
        agree = "" if probe["resolutions_agree"] else "  <- RESOLUTIONS DISAGREE"
        print(
            f"  {probe['name']:<28} {probe['kind']:<13} "
            f"{str(probe['coarse']['is_convex']):<8} {str(probe['fine']['is_convex']):<8} "
            f"{probe['fine']['relative_violation']:.6e}{agree}"
        )
    stage = payload["stage_gain"]
    print("")
    print(f"  stage transition, {stage['days_checked']} day(s) measured, "
          f"{len(stage['skipped_days'])} skipped (noise floor {STAGE_GAIN_NOISE_FLOOR})")
    for key, day_key, label in (
        ("max_control_violation", "worst_control_day", "control axis (cannot fail)"),
        ("max_state_curvature", "worst_state_day", "state axis"),
        ("max_joint_violation", "worst_joint_day", "joint (midpoint Jensen)"),
    ):
        flag = "concave" if stage[key] < STAGE_GAIN_NOISE_FLOOR else "VIOLATED"
        print(f"    {label:<30} {stage[key]:.16e}  worst day {stage[day_key]}  {flag}")
    print("")
    print(f"  VERDICT: {payload['verdict']}")
    if "blocked_reason" in payload:
        print(f"  BLOCKED because {payload['blocked_reason']}")


def main(output_path: Path = Path("outputs/planning/convexity_gate.json")) -> int:
    """Run the gate and write the verdict. Returns 0 for CONVEX, 1 otherwise."""

    response = _synthetic_response()

    probes = [
        _probe(
            "linear_biomass",
            "confirmation",
            yield_response=None,
            axis="biomass",
            replan_day=0,
            n_days=N_DAYS,
            coarse_grid=_grid(0.0, 0.18, 0.03),
        ),
        _probe(
            "response_biomass",
            "confirmation",
            yield_response=response,
            axis="biomass",
            replan_day=0,
            n_days=N_DAYS,
            coarse_grid=_grid(0.0, 0.18, 0.03),
        ),
        _probe(
            "response_light_r0",
            "confirmation",
            yield_response=response,
            axis="cumulative_light",
            replan_day=0,
            n_days=N_DAYS,
            coarse_grid=_grid(0.0, 200.0, 20.0),
        ),
        # The midseason probes use n_days = due_period = 7 so that
        # replan_day + due_period == 14 lands on curve 14 and the state sits on the closed-loop
        # manifold: runners.py shrinks n_days and rebases due_period at every replan, so a
        # replan_day=7, n_days=14 probe would sample a state the closed loop never reaches.
        _probe(
            "response_light_midseason",
            "informative",
            yield_response=response,
            axis="cumulative_light",
            replan_day=MIDSEASON_REPLAN_DAY,
            n_days=MIDSEASON_N_DAYS,
            coarse_grid=_grid(40.0, 200.0, 20.0),
        ),
        _probe(
            "response_light_study_range",
            "informative",
            yield_response=response,
            axis="cumulative_light",
            replan_day=MIDSEASON_REPLAN_DAY,
            n_days=MIDSEASON_N_DAYS,
            coarse_grid=_grid(300.0, 700.0, 50.0),
        ),
    ]

    payload = _payload(probes, _stage_gain_sweep(response), response)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n")

    _print_report(payload)
    print(f"  written to {output_path}")
    return 0 if payload["verdict"] == "CONVEX" else 1


if __name__ == "__main__":
    import sys

    raise SystemExit(
        main(Path(sys.argv[1]) if len(sys.argv) > 1 else Path("outputs/planning/convexity_gate.json"))
    )
