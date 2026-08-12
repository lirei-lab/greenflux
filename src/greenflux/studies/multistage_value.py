"""The R6 measurement instrument: what the affine decision rule is worth in closed loop.

One paired difference, ``adaptive_mpc`` minus ``stochastic_mpc``, measured on ONE realized path
at a time, on either plant, under one row schema. The pairing unit is the realized path: both
arms consume the same path, the same planner seeds and the same ensemble sampler, and the only
thing that differs is whether the LP carries the affine rule.

Why this lives in ``studies/`` and not ``analysis/``: the measurement must be built through the
shipped planner builder :func:`greenflux.studies.planning_common.make_mode_plan_remaining` — the
Phase 4 review's blocker B3 was a gate that proved a private copy of that builder while the
shipped branch ran in no test. The dependency direction is ``studies -> analysis``, one way, so a
runner in ``analysis/`` that reached back into ``studies`` would fail
``tests/test_architecture.py::test_internal_import_graph_has_no_cycles``.

Four conventions are enforced structurally rather than by instruction, because each one has
already been got wrong once in this project:

1. **Single shared draw.** Both arms are derived from one base parameter bag and one drawn path.
   :func:`assert_arms_share_sampler` refuses any pair whose sampler-relevant fields differ, so a
   caller cannot fork the ensemble and report the result as a paired difference.
2. **``use_weather_process`` must be True.** It defaults to ``False`` and is absent from
   ``studies/offtake_two_layer/study.json``. At ``False`` the incumbent sampler re-draws the
   season offset every replan, Phase 3 contributes nothing to R6, and the configuration is not
   the one Phase 4's gate ran. The runner raises rather than measuring the wrong thing quietly.
3. **Typed margins.** Every row carries a ``margin_unit`` DERIVED from the instance (horizon and
   settlement), so a substituted horizon produces a different unit and
   :func:`paired_statistics` refuses to aggregate across it. Phase 4 shipped one ``margin`` unit
   entry covering two incompatible quantities.
4. **Sample-sd standard error.** ``se = stdev(differences) / sqrt(n)``, computed here. Both
   ``receding_horizon._paired_standard_error`` and ``mpc_physics_sweep._se`` use the POPULATION
   sd; Phase 4's gate used the sample sd, and the t-based interval assumes the sample
   convention. Delegating to either would silently shift every interval this phase publishes.

Solve status is read per replan, from the ``PlanConfiguration`` the builder returns. An
infeasible replan commits ``p.min_temperature_c`` and ``run_closed_loop`` still returns a literal
``status="ok"``, so a 16 degC fallback is indistinguishable from a legitimate optimum unless the
per-replan status is read. Rows with any non-``optimal`` replan in either arm are marked and
excluded from the paired statistic by default, with the exclusion counted.
"""

from __future__ import annotations

import math
import statistics
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, fields, replace
from typing import Any

from greenflux.analysis.receding_horizon import run_closed_loop
from greenflux.analysis.scenarios import (
    aggregate_weather_to_periods,
    estimate_weather_variability,
    sample_scenarios,
)
from greenflux.studies.params import PlanningStudyParams
from greenflux.studies.planning_common import (
    _build_study_unit,
    _calibrate_macro,
    _measure_yield_response,
    _resolve_project,
    _resolve_weather,
    make_mode_plan_remaining,
)
from greenflux.studies.runners import make_macro_step_week

#: The two arms of R6. ``adaptive_mpc`` is the affine-rule mode; ``stochastic_mpc`` is the
#: two-stage baseline it is measured against.
ADAPTIVE_ARM = "adaptive_mpc"
BASELINE_ARM = "stochastic_mpc"
ARMS = (ADAPTIVE_ARM, BASELINE_ARM)

#: The plants the one row schema covers.
PLANTS = ("surrogate", "physics")

#: The realized ("truth") draw is offset from the planner's belief seed by this much, matching
#: ``runners._mpc_monte_carlo`` and ``runners.run_stochastic_mpc_study``'s physics call. Sharing
#: the offset is what makes the macro and physics sweeps run the SAME realized paths.
TRUTH_SEED_OFFSET = 10_000

#: The only fields the two arms may differ in. Everything else — seed, ``n_scenarios``,
#: ``use_weather_process``, every sigma, the contracts, the horizon — must be identical, or the
#: difference is not paired.
ARM_EXEMPT_FIELDS = frozenset({"affine_rule", "affine_lookback_regimes"})

#: Recorded on every physics row. ``mpc_physics_sweep._picklable_outcome`` does not carry
#: ``weekly_setpoints`` across the process-pool boundary, so "did the two arms commit different
#: plans?" cannot be computed from a physics row. It is a documented limitation with a key of its
#: own rather than an absent key, because an absent key reads as "no divergence".
PHYSICS_DIVERGENCE_NOTE = (
    "mpc_physics_sweep._picklable_outcome does not carry weekly_setpoints across the process "
    "pool, so mode_divergence is not computable on the physics plant; ROADMAP criterion 2 is a "
    "surrogate-only claim"
)


def closed_loop_margin_unit(p: PlanningStudyParams) -> str:
    """The margin unit of a closed-loop season under ``p``.

    DERIVED, never a literal: the horizon and the settlement both change what the number is, and
    Phase 4 shipped a single ``margin`` entry that covered a 28-day settlement-inclusive quantity
    and a 112-day cost-only one at the same time. Deriving it means a substituted instance
    produces a different unit and :func:`paired_statistics` refuses the aggregation instead of
    averaging two different quantities.
    """

    return f"margin_closed_loop_{p.horizon_days}d_{p.settlement}"


def require_weather_process(p: PlanningStudyParams) -> None:
    """Refuse to measure R6 with the conditioned ensemble switched off.

    See the module docstring, point 2. This is a hard refusal and not a warning: the ``False``
    configuration is a legitimate thing to measure (05-CONTEXT calls it the optional sampler
    cell), but it is a DIFFERENT measurement, and running it under this function's name would
    report a sampler effect as a planner effect.
    """

    if not p.use_weather_process:
        raise ValueError(
            "use_weather_process must be True on both arms of the R6 measurement: it defaults "
            "to False, at which point the incumbent sampler re-draws the season offset every "
            "replan, Phase 3 contributes nothing, and the configuration is not the one the "
            "Phase 4 parity gate ran on both arms"
        )


def assert_arms_share_sampler(
    adaptive: PlanningStudyParams, baseline: PlanningStudyParams
) -> None:
    """Refuse an arm pair that differs anywhere outside :data:`ARM_EXEMPT_FIELDS`.

    The paired difference attributes everything it measures to the affine rule. If the two arms
    were drawn with different seeds, a different ``n_scenarios`` or a different sampler, that
    attribution is false and nothing downstream would say so — the rows would still look like a
    clean paired sample. This is the structural version of "both call sites agree".
    """

    differing = tuple(
        f.name
        for f in fields(PlanningStudyParams)
        if getattr(adaptive, f.name) != getattr(baseline, f.name)
    )
    forked = tuple(name for name in differing if name not in ARM_EXEMPT_FIELDS)
    if forked:
        raise ValueError(
            "the two R6 arms were built from forked parameters; only "
            f"{sorted(ARM_EXEMPT_FIELDS)} may differ, but these also differ: {list(forked)}. "
            "A paired difference over a forked sampler measures sampler-plus-planner."
        )


def arm_parameters(
    base: PlanningStudyParams, *, lookback_regimes: int | None
) -> tuple[PlanningStudyParams, PlanningStudyParams]:
    """``(adaptive, baseline)`` derived from ONE base bag, then checked for a fork.

    ``affine_rule`` reaches the LP only through ``affine_active = adaptive and p.affine_rule``
    (``planning_common.make_mode_plan_remaining``), so the baseline arm is lookback-invariant by
    construction and its ``affine_rule`` value is a no-op. It is still set to ``False`` here so
    the recorded configuration says what ran.
    """

    require_weather_process(base)
    adaptive = replace(base, affine_rule=True, affine_lookback_regimes=lookback_regimes)
    baseline = replace(base, affine_rule=False, affine_lookback_regimes=None)
    assert_arms_share_sampler(adaptive, baseline)
    return adaptive, baseline


# --- statistics (sample-sd convention; see module docstring point 4) ---------------------------


def sample_standard_error(differences: Sequence[float]) -> tuple[float, float]:
    """``(sample_sd, se)`` with ``se = sd / sqrt(n)``. Raises below n=2.

    Deliberately NOT ``receding_horizon._paired_standard_error`` nor ``mpc_physics_sweep._se``:
    both divide the POPULATION sd by ``sqrt(n)``, which at n=20 is 2.6% low and at n=3 is 18%
    low, and the t-based interval built on top of it assumes the sample convention.
    """

    n = len(differences)
    if n < 2:
        raise ValueError("a sample standard error needs at least two differences")
    sd = statistics.stdev(differences)
    return sd, sd / math.sqrt(n)


def sd_confidence_interval(
    *, sd: float, n: int, confidence: float = 0.95
) -> tuple[float, float]:
    """Chi-square confidence interval on the standard deviation itself.

    Sizing a design on a point estimate of the sd is close to a coin flip at the n a pilot can
    afford: at n=20 this interval spans about ``[0.76x, 1.46x]``, so the same pilot supports both
    "comfortably powered" and "half the required n" depending on which end you read.
    """

    from scipy import stats as scipy_stats

    if n < 2:
        raise ValueError("a standard-deviation interval needs at least two observations")
    if sd < 0.0:
        raise ValueError("sd must be non-negative")
    df = n - 1
    tail = (1.0 - confidence) / 2.0
    upper_chi = float(scipy_stats.chi2.ppf(1.0 - tail, df))
    lower_chi = float(scipy_stats.chi2.ppf(tail, df))
    return sd * math.sqrt(df / upper_chi), sd * math.sqrt(df / lower_chi)


def minimum_detectable_effect(
    *, sd: float, n: int, power: float = 0.80, alpha: float = 0.05
) -> float | None:
    """Smallest paired mean a two-sided t-test at ``n`` would detect with ``power``.

    Solved on the non-central t rather than the normal approximation, which at the n's this phase
    can afford (3 to 65) is optimistic by a few percent. Returns ``None`` when the sample cannot
    support the calculation.
    """

    from scipy import stats as scipy_stats

    if n < 2 or sd <= 0.0 or not math.isfinite(sd):
        return None
    df = n - 1
    critical = float(scipy_stats.t.ppf(1.0 - alpha / 2.0, df))

    def achieved(delta: float) -> float:
        nc = delta * math.sqrt(n) / sd
        return float(
            scipy_stats.nct.sf(critical, df, nc) + scipy_stats.nct.cdf(-critical, df, nc)
        )

    low, high = 0.0, max(sd, 1e-12)
    for _ in range(60):
        if achieved(high) >= power:
            break
        high *= 2.0
    else:  # pragma: no cover - unreachable for finite sd/power < 1
        return None
    for _ in range(80):
        mid = 0.5 * (low + high)
        if achieved(mid) < power:
            low = mid
        else:
            high = mid
    return 0.5 * (low + high)


def required_sample_size(
    *, sd: float, target_effect: float, power: float = 0.80, alpha: float = 0.05, cap: int = 10**6
) -> int | None:
    """Smallest ``n`` whose MDE at ``sd`` is at or below ``target_effect``.

    Binary search, because the MDE is monotone decreasing in ``n`` and a linear scan would
    evaluate the non-central t thousands of times: at a pilot's n the sd's upper confidence bound
    can imply an n in the thousands, and ``n`` scales with ``sd`` squared.
    """

    if target_effect <= 0.0 or sd <= 0.0 or not math.isfinite(sd):
        return None
    low, high = 2, 2
    while high <= cap:
        mde = minimum_detectable_effect(sd=sd, n=high, power=power, alpha=alpha)
        if mde is not None and mde <= target_effect:
            break
        low, high = high, high * 2
    else:
        return None
    while low < high:
        mid = (low + high) // 2
        mde = minimum_detectable_effect(sd=sd, n=mid, power=power, alpha=alpha)
        if mde is not None and mde <= target_effect:
            high = mid
        else:
            low = mid + 1
    return low


# --- precision (the R6 sizing basis: "a paired difference with a standard error") --------------


def ci95_half_width(*, sd: float, n: int, confidence: float = 0.95) -> float | None:
    """Half-width of the t interval on a paired mean at ``n``, i.e. ``t * sd / sqrt(n)``.

    This is the ESTIMATION counterpart of :func:`minimum_detectable_effect`, and the two answer
    different questions. The MDE asks "how big must an effect be before this design would reject
    zero?" — a detection question, which needs a target effect declared in advance. The half-width
    asks "how tightly would this design pin the effect down?" — an estimation question, which
    needs no target. R6 asks for a paired difference WITH A STANDARD ERROR, which is the second
    question, so the design is sized on this.

    Returns ``None`` when the sample cannot support the calculation, matching the MDE's contract.
    """

    from scipy import stats as scipy_stats

    if n < 2 or sd < 0.0 or not math.isfinite(sd):
        return None
    tail = (1.0 - confidence) / 2.0
    critical = float(scipy_stats.t.ppf(1.0 - tail, n - 1))
    return critical * sd / math.sqrt(n)


def relative_precision(
    *, sd: float, n: int, effect: float, confidence: float = 0.95
) -> float | None:
    """``ci95_half_width / |effect|`` — the interval's width as a fraction of the effect.

    CONDITIONAL ON ``effect``, and that is the whole difference between this and an a-priori
    materiality anchor. A relative-precision criterion cannot say "the effect is too small to
    matter"; it can only say "given an effect of about this size, the design would pin it down to
    within X%". Its denominator is normally the pilot's own observed mean, which is itself
    estimated, so a caller that wants a non-circular reading should also evaluate it at the
    pessimistic end of the mean's confidence interval. The verdict in
    ``examples/run_affine_value_pilot.py`` does exactly that and reports both.

    Returns ``None`` for a zero or non-finite effect: a relative precision about a zero effect is
    not a large number, it is undefined, and returning ``inf`` would serialise as a bare
    ``Infinity`` literal that the artifact's strict re-read rejects.
    """

    if effect == 0.0 or not math.isfinite(effect):
        return None
    half = ci95_half_width(sd=sd, n=n, confidence=confidence)
    return None if half is None else half / abs(effect)


def required_sample_size_for_precision(
    *,
    sd: float,
    effect: float,
    target_relative_precision: float,
    confidence: float = 0.95,
    cap: int = 10**7,
) -> int | None:
    """Smallest ``n`` reaching ``target_relative_precision`` on an effect of size ``effect``.

    ``t(n-1) / sqrt(n)`` is strictly decreasing in ``n``, so the predicate is monotone and a
    doubling-then-bisect search is exact. The cap is higher than
    :func:`required_sample_size`'s because a tight precision target on a small effect runs into
    the millions long before it runs into anything physical, and silently returning the cap would
    read as an achievable design.
    """

    if target_relative_precision <= 0.0 or sd <= 0.0 or not math.isfinite(sd):
        return None
    if effect == 0.0 or not math.isfinite(effect):
        return None

    def reached(n: int) -> bool:
        value = relative_precision(sd=sd, n=n, effect=effect, confidence=confidence)
        return value is not None and value <= target_relative_precision

    low, high = 2, 2
    while high <= cap:
        if reached(high):
            break
        low, high = high, high * 2
    else:
        return None
    while low < high:
        mid = (low + high) // 2
        if reached(mid):
            high = mid
        else:
            low = mid + 1
    return low


@dataclass(frozen=True, kw_only=True)
class PairedStatistics:
    """The paired sample and everything an interval-bearing claim needs to be checked.

    ``degenerate_sample`` is a LABEL, not a silent numeric: an n<2 or zero-variance sample gets
    ``None`` for every interval-bearing field plus a stated reason, rather than a 0.0 that reads
    as a measurement.
    """

    margin_unit: str
    n: int
    n_excluded: int
    excluded_path_indices: tuple[int, ...]
    values: tuple[float, ...]
    mean: float | None
    sd: float | None
    se: float | None
    df: int
    t: float | None
    p_two_sided: float | None
    ci95_low: float | None
    ci95_high: float | None
    sd_ci95_low: float | None
    sd_ci95_high: float | None
    degenerate_sample: bool
    degenerate_reason: str | None
    se_self_check_ok: bool

    def to_mapping(self) -> dict:
        return {
            "margin_unit": self.margin_unit,
            "n": self.n,
            "n_excluded": self.n_excluded,
            "excluded_path_indices": list(self.excluded_path_indices),
            "values": list(self.values),
            "mean": self.mean,
            "sd": self.sd,
            "se": self.se,
            "df": self.df,
            "t": self.t,
            "p_two_sided": self.p_two_sided,
            "ci95_low": self.ci95_low,
            "ci95_high": self.ci95_high,
            "sd_ci95_low": self.sd_ci95_low,
            "sd_ci95_high": self.sd_ci95_high,
            "degenerate_sample": self.degenerate_sample,
            "degenerate_reason": self.degenerate_reason,
            "se_self_check_ok": self.se_self_check_ok,
        }


def paired_statistics(
    rows: Sequence["PairedRow"], *, exclude_non_optimal: bool = True
) -> PairedStatistics:
    """Paired mean / sample sd / SE / t / p / 95% CI, plus a CI on the sd itself.

    Refuses to aggregate rows carrying different ``margin_unit`` values. Rows whose either arm
    contains a non-``optimal`` replan are excluded by default and counted; pass
    ``exclude_non_optimal=False`` to see what the unexcluded sample would have said.
    """

    if not rows:
        raise ValueError("paired_statistics needs at least one row")
    units = sorted({row.margin_unit for row in rows})
    if len(units) > 1:
        raise ValueError(
            f"refusing to aggregate across margin units {units}: these are different "
            "quantities (different horizon, obligation or settlement) and their mean is not a "
            "number about anything"
        )
    excluded = tuple(row.path_index for row in rows if row.excluded)
    kept = [row for row in rows if not (exclude_non_optimal and row.excluded)]
    values = tuple(row.difference for row in kept)
    n = len(values)
    n_excluded = len(excluded) if exclude_non_optimal else 0
    base = dict(
        margin_unit=units[0],
        n=n,
        n_excluded=n_excluded,
        excluded_path_indices=excluded,
        values=values,
        df=max(n - 1, 0),
    )
    if n < 2:
        return PairedStatistics(
            **base,
            mean=(statistics.fmean(values) if n else None),
            sd=None,
            se=None,
            t=None,
            p_two_sided=None,
            ci95_low=None,
            ci95_high=None,
            sd_ci95_low=None,
            sd_ci95_high=None,
            degenerate_sample=True,
            degenerate_reason=f"n={n}: a paired sd needs at least two retained paths",
            se_self_check_ok=True,
        )
    mean = statistics.fmean(values)
    sd, se = sample_standard_error(values)
    self_check = abs(se - sd / math.sqrt(n)) < 1e-12
    if sd == 0.0:
        return PairedStatistics(
            **base,
            mean=mean,
            sd=0.0,
            se=0.0,
            t=None,
            p_two_sided=None,
            ci95_low=None,
            ci95_high=None,
            sd_ci95_low=None,
            sd_ci95_high=None,
            degenerate_sample=True,
            degenerate_reason=(
                "zero variance: every retained path produced an identical difference, so t is "
                "0/0 rather than infinite"
            ),
            se_self_check_ok=self_check,
        )
    from scipy import stats as scipy_stats

    t_stat = mean / se
    half_width = float(scipy_stats.t.ppf(0.975, n - 1)) * se
    sd_low, sd_high = sd_confidence_interval(sd=sd, n=n)
    return PairedStatistics(
        **base,
        mean=mean,
        sd=sd,
        se=se,
        t=float(t_stat),
        p_two_sided=float(2.0 * scipy_stats.t.sf(abs(t_stat), n - 1)),
        ci95_low=mean - half_width,
        ci95_high=mean + half_width,
        sd_ci95_low=sd_low,
        sd_ci95_high=sd_high,
        degenerate_sample=False,
        degenerate_reason=None,
        se_self_check_ok=self_check,
    )


# --- rows --------------------------------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class PairedRow:
    """One realized path, both arms. ONE schema for both plants.

    Physics rows fill every field: the ones the process-pool payload cannot supply carry an
    explicit ``None`` plus ``mode_divergence_available=False`` and a stated reason, never an
    absent key (an absent key reads as "no divergence" to anything that uses ``.get``).
    """

    plant: str
    path_index: int
    lookback_regimes: int | None
    temperature_season_sigma_c: float
    margin_unit: str
    margin_adaptive_mpc: float
    margin_stochastic_mpc: float
    difference: float
    n_replans_adaptive_mpc: int
    n_replans_stochastic_mpc: int
    n_non_optimal_adaptive_mpc: int
    n_non_optimal_stochastic_mpc: int
    solve_status_adaptive_mpc: str
    solve_status_stochastic_mpc: str
    all_replans_optimal: bool
    excluded: bool
    exclusion_reason: str | None
    mode_divergence_available: bool
    mode_divergence: bool | None
    mode_divergence_note: str | None
    same_ensemble_verified: bool | None
    wall_s_adaptive_mpc: float | None
    wall_s_stochastic_mpc: float | None
    replan_wall_s_adaptive_mpc: tuple[float, ...]
    replan_wall_s_stochastic_mpc: tuple[float, ...]

    def to_mapping(self) -> dict:
        return {name: _jsonable(getattr(self, name)) for name in row_schema()}


def row_schema() -> tuple[str, ...]:
    """The ordered field names of :class:`PairedRow` — the one schema both plants emit."""

    return tuple(f.name for f in fields(PairedRow))


def _jsonable(value):
    if isinstance(value, tuple):
        return list(value)
    return value


def _statuses(replan_mappings: Sequence[Mapping[str, Any]]) -> tuple[int, str]:
    """``(n_non_optimal, headline_status)`` over one arm's per-replan solve statuses."""

    statuses = [str(record.get("solve_status", "unknown")) for record in replan_mappings]
    bad = [s for s in statuses if s != "optimal"]
    if not statuses:
        return 0, "no_replans_recorded"
    return len(bad), ("optimal" if not bad else bad[0])


def _build_row(
    *,
    plant: str,
    path_index: int,
    lookback_regimes: int | None,
    sigma: float,
    margin_unit: str,
    margin_adaptive: float,
    margin_baseline: float,
    replans_adaptive: Sequence[Mapping[str, Any]],
    replans_baseline: Sequence[Mapping[str, Any]],
    mode_divergence: bool | None,
    mode_divergence_note: str | None,
    same_ensemble_verified: bool | None,
    wall_adaptive: float | None,
    wall_baseline: float | None,
    replan_wall_adaptive: Sequence[float] = (),
    replan_wall_baseline: Sequence[float] = (),
) -> PairedRow:
    bad_a, status_a = _statuses(replans_adaptive)
    bad_b, status_b = _statuses(replans_baseline)
    all_optimal = bad_a == 0 and bad_b == 0 and bool(replans_adaptive) and bool(replans_baseline)
    reason = None
    if not all_optimal:
        reason = (
            f"{ADAPTIVE_ARM}: {bad_a} non-optimal replan(s) (first '{status_a}'); "
            f"{BASELINE_ARM}: {bad_b} non-optimal replan(s) (first '{status_b}'). An infeasible "
            "replan commits p.min_temperature_c and run_closed_loop still returns status='ok', "
            "so this season's realized margin is not a planned outcome."
        )
    return PairedRow(
        plant=plant,
        path_index=path_index,
        lookback_regimes=lookback_regimes,
        temperature_season_sigma_c=sigma,
        margin_unit=margin_unit,
        margin_adaptive_mpc=margin_adaptive,
        margin_stochastic_mpc=margin_baseline,
        difference=margin_adaptive - margin_baseline,
        n_replans_adaptive_mpc=len(replans_adaptive),
        n_replans_stochastic_mpc=len(replans_baseline),
        n_non_optimal_adaptive_mpc=bad_a,
        n_non_optimal_stochastic_mpc=bad_b,
        solve_status_adaptive_mpc=status_a,
        solve_status_stochastic_mpc=status_b,
        all_replans_optimal=all_optimal,
        excluded=not all_optimal,
        exclusion_reason=reason,
        mode_divergence_available=mode_divergence is not None,
        mode_divergence=mode_divergence,
        mode_divergence_note=mode_divergence_note,
        same_ensemble_verified=same_ensemble_verified,
        wall_s_adaptive_mpc=wall_adaptive,
        wall_s_stochastic_mpc=wall_baseline,
        replan_wall_s_adaptive_mpc=tuple(float(x) for x in replan_wall_adaptive),
        replan_wall_s_stochastic_mpc=tuple(float(x) for x in replan_wall_baseline),
    )


# --- the shared plant context --------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class PlantContext:
    """Everything derived from the project and the season that both arms and both plants share.

    Built ONCE per instance: the macro calibration is a dozen forward runs and the yield response
    is six 112-day trajectories, so rebuilding it per cell would dominate the pilot's wall clock
    and — worse — would leave a cell's rate measuring the calibration rather than the solve.
    """

    project_id: str
    projects_root: str
    data_root: str
    params_mapping: Mapping[str, Any]
    days: tuple
    coefficients: Any
    yield_response: Any

    @property
    def base_params(self) -> PlanningStudyParams:
        return PlanningStudyParams.from_mapping(self.params_mapping)

    @property
    def n_weeks(self) -> int:
        p = self.base_params
        return p.horizon_days // p.regime_length_days


def build_plant_context(
    *, project_id: str, projects_root, data_root, params_mapping: Mapping[str, Any]
) -> PlantContext:
    """Resolve the project and season, calibrate the macro plant, measure the yield response."""

    p = PlanningStudyParams.from_mapping(params_mapping)
    project = _resolve_project(project_id, projects_root=projects_root)
    weather = _resolve_weather(project, data_root=data_root, forcing_source=p.forcing_source)
    all_days = aggregate_weather_to_periods(weather, period_days=1.0)
    needed = p.start_day_offset + p.horizon_days
    if len(all_days) < needed:
        raise ValueError(f"weather covers {len(all_days)} days; the instance needs {needed}")
    days = all_days[p.start_day_offset : needed]
    unit = _build_study_unit(project)
    t0 = weather.records[0].time_s + p.start_day_offset * 86400.0
    coefficients, _cs, _ce, _co = _calibrate_macro(unit, weather, days, p, t0, project=project)
    yield_response = _measure_yield_response(
        unit,
        weather,
        days,
        p,
        t0,
        project=project,
        project_id=project_id,
        projects_root=projects_root,
        data_root=data_root,
        params_mapping=dict(params_mapping),
    )
    return PlantContext(
        project_id=project_id,
        projects_root=str(projects_root),
        data_root=str(data_root),
        params_mapping=dict(params_mapping),
        days=days,
        coefficients=coefficients,
        yield_response=yield_response,
    )


def cell_params_mapping(
    base_mapping: Mapping[str, Any],
    *,
    lookback_regimes: int | None,
    temperature_season_sigma_c: float | None = None,
    n_paths: int | None = None,
    full_draw_size: int | None = None,
) -> dict:
    """The instance mapping for one (sigma, lookback) cell.

    Only ``n_realized_paths`` / ``n_physics_paths`` are ever reduced — the obligation, the
    contracts, ``cdd_required``, the horizon and ``n_scenarios`` come straight from the study.
    """

    mapping = dict(base_mapping)
    mapping["use_weather_process"] = True
    mapping["affine_rule"] = True
    mapping["affine_lookback_regimes"] = lookback_regimes
    if temperature_season_sigma_c is not None:
        mapping["temperature_season_sigma_c"] = float(temperature_season_sigma_c)
    if full_draw_size is not None:
        mapping["n_realized_paths"] = int(full_draw_size)
    if n_paths is not None:
        mapping["n_physics_paths"] = int(n_paths)
    return mapping


def draw_realized_paths(days, p: PlanningStudyParams, *, full_draw_size: int) -> tuple:
    """The realized "truth" paths, drawn ONCE at the FULL size so a pilot is a prefix.

    ``sample_scenarios`` consumes the same number of RNG draws per scenario and never looks
    ahead, so the first k scenarios of an n-scenario draw are identical (in weather and gas
    price) to the first k of any larger draw at the same seed. Drawing at ``full_draw_size`` and
    slicing is therefore what makes the pilot's paths a verifiable PREFIX of the full design's,
    so the consuming plans extend the sample rather than discarding it.
    """

    if full_draw_size <= 0:
        raise ValueError("full_draw_size must be positive")
    temp_sigma, solar_sigma = estimate_weather_variability(days)
    return sample_scenarios(
        days,
        n_scenarios=full_draw_size,
        seed=p.seed + TRUTH_SEED_OFFSET,
        temperature_season_sigma_c=p.temperature_season_sigma_c,
        temperature_ar1_rho=p.temperature_ar1_rho,
        temperature_daily_sigma_c=temp_sigma,
        solar_relative_sigma=solar_sigma,
        solar_season_sigma=p.solar_season_sigma,
        gas_price_mean=p.gas_price_mean,
        gas_price_sigma_log=p.gas_price_sigma_log,
    )


def _never_open_loop():
    raise AssertionError(
        "plan_open_loop was invoked: the R6 measurement runs only the adaptive and stochastic "
        "arms, neither of which reads the open-loop schedule"
    )


def _economics(p: PlanningStudyParams, path) -> dict:
    return dict(
        contracts=p.contracts,
        settlement=p.settlement,
        spot_price_per_kg=p.spot_price_per_kg,
        gas_price_per_kwh=path.gas_price_per_kwh,
        electricity_price_per_kwh=p.electricity_price_per_kwh,
        light_kwh_per_w=p.light_kwh_per_w,
        co2_price_per_kg=p.co2_price_per_kg,
        co2_kg_per_ppm=p.co2_kg_per_ppm,
        week_days=float(p.regime_length_days),
    )


def _timed_planner(plan_remaining: Callable) -> tuple[Callable, list[float]]:
    """Wrap a ``plan_remaining`` so each replan's wall clock is recorded.

    The per-replan profile — not a per-path average — is what a projection needs: the closed loop
    runs ``horizon_days // regime_length_days`` replans on a SHRINKING horizon and the affine LP
    is strongly superlinear in ``n_regimes``, so a constant per-replan rate is the assumption that
    put the first draft's compute basis out by ~30x.
    """

    per_replan: list[float] = []

    def wrapped(week: int, initial_biomass: float, initial_degree_days: float):
        started = time.perf_counter()
        try:
            return plan_remaining(week, initial_biomass, initial_degree_days)
        finally:
            per_replan.append(time.perf_counter() - started)

    return wrapped, per_replan


def _ensembles_agree(replans_a: Sequence, replans_b: Sequence) -> bool:
    """Did both arms draw the SAME ensemble every replan?

    ``ReplanDiagnostics`` records the drawn ``n_scenarios`` and the per-regime cross-scenario
    channel spread BEFORE any mean collapse, for every arm. Two arms that drew the same ensemble
    produce bit-identical spreads; two arms that forked the sampler do not. This is the run-time
    counterpart of :func:`assert_arms_share_sampler`, which can only check the configuration.
    """

    if len(replans_a) != len(replans_b) or not replans_a:
        return False
    for a, b in zip(replans_a, replans_b):
        if (a.week, a.n_regimes, a.n_scenarios, a.conditioned) != (
            b.week,
            b.n_regimes,
            b.n_scenarios,
            b.conditioned,
        ):
            return False
        if a.channel_spread != b.channel_spread:
            return False
    return True


def _rounded_plan(result) -> list[tuple[float, float, float]]:
    return [
        (round(s.temperature_c, 6), round(s.light_w_m2, 6), round(s.co2_ppm, 6))
        for s in result.weekly_setpoints
    ]


# --- the surrogate plant ---------------------------------------------------------------------


def measure_surrogate_path(
    context: PlantContext,
    *,
    path,
    path_index: int,
    adaptive: PlanningStudyParams,
    baseline: PlanningStudyParams,
) -> PairedRow:
    """One realized path on the macro surrogate, both arms, from a single shared draw.

    ONE ``step_week`` instance serves both arms. That is the ``monte_carlo_modes`` pattern and it
    is safe here for the same reason: each arm restarts the season at week 0, which is exactly
    when :func:`greenflux.studies.runners.make_macro_step_week` resets its banked cumulative
    light and yield. Sharing the instance makes the plant provably identical across the arms
    rather than identical by two constructions agreeing.
    """

    assert_arms_share_sampler(adaptive, baseline)
    require_weather_process(adaptive)
    require_weather_process(baseline)
    step_week = make_macro_step_week(
        path=path,
        p=baseline,
        coefficients=context.coefficients,
        yield_response=context.yield_response,
    )
    economics = _economics(baseline, path)
    results: dict[str, Any] = {}
    for mode, arm in ((ADAPTIVE_ARM, adaptive), (BASELINE_ARM, baseline)):
        plan_remaining, configuration = make_mode_plan_remaining(
            arm,
            context.coefficients,
            context.days,
            mode=mode,
            path=path,
            yield_response=context.yield_response,
        )
        timed, per_replan = _timed_planner(plan_remaining)
        started = time.perf_counter()
        result = run_closed_loop(
            mode=mode,
            n_weeks=context.n_weeks,
            initial_state=None,
            plan_open_loop=_never_open_loop,
            plan_remaining=timed,
            step_week=step_week,
            **economics,
        )
        results[mode] = (result, configuration, time.perf_counter() - started, per_replan)

    adaptive_result, adaptive_configuration, adaptive_wall, adaptive_replans = results[
        ADAPTIVE_ARM
    ]
    baseline_result, baseline_configuration, baseline_wall, baseline_replans = results[
        BASELINE_ARM
    ]
    return _build_row(
        plant="surrogate",
        path_index=path_index,
        lookback_regimes=adaptive.affine_lookback_regimes,
        sigma=baseline.temperature_season_sigma_c,
        margin_unit=closed_loop_margin_unit(baseline),
        margin_adaptive=adaptive_result.realized_margin,
        margin_baseline=baseline_result.realized_margin,
        replans_adaptive=[d.to_mapping() for d in adaptive_configuration.replans],
        replans_baseline=[d.to_mapping() for d in baseline_configuration.replans],
        mode_divergence=_rounded_plan(adaptive_result) != _rounded_plan(baseline_result),
        mode_divergence_note=None,
        same_ensemble_verified=_ensembles_agree(
            adaptive_configuration.replans, baseline_configuration.replans
        ),
        wall_adaptive=adaptive_wall,
        wall_baseline=baseline_wall,
        replan_wall_adaptive=adaptive_replans,
        replan_wall_baseline=baseline_replans,
    )


# --- the physics plant -------------------------------------------------------------------------


def _physics_payloads(context: PlantContext, mapping: Mapping[str, Any], *, indices, seed):
    """The exact payload tuples ``mpc_physics_sweep._run_one_path`` consumes, one per index."""

    return [
        (
            context.project_id,
            str(context.projects_root),
            str(context.data_root),
            dict(mapping),
            context.coefficients,
            context.yield_response,
            index,
            int(mapping["n_realized_paths"]),
            seed,
        )
        for index in indices
    ]


def measure_physics_paths(
    context: PlantContext,
    *,
    lookback_regimes: int | None,
    n_paths: int,
    full_draw_size: int,
    temperature_season_sigma_c: float | None = None,
    max_workers: int | None = None,
    path_indices: Sequence[int] | None = None,
    on_row: Callable[["PairedRow"], None] | None = None,
) -> tuple[list[PairedRow], float]:
    """``(rows, wall_s)`` for realized paths of the full-physics plant, both arms.

    Reuses the shipped worker (``mpc_physics_sweep._run_one_path``) rather than forking the
    orchestration. That worker runs BOTH arms in one process from ONE parameter bag on one
    regenerated path, which is a stronger shared draw than the surrogate's two-bag construction:
    ``affine_active = adaptive and p.affine_rule`` makes the baseline arm's ``affine_rule`` a
    no-op, so the two are behaviourally the same pair.

    Two routes, both over the same worker and the same payload tuple:

    - ``path_indices is None`` (default) — the contiguous prefix ``range(n_paths)`` through
      :func:`greenflux.studies.mpc_physics_sweep.run_physics_sweep` with ``return_per_path=True``,
      so the aggregate the sweep already computes stays available and consistent.
    - explicit ``path_indices`` — exactly those indices, one worker call each, checkpointing
      through ``on_row`` as they land. ``run_physics_sweep`` always starts at index 0, so an
      interrupted 65-path arm could otherwise only be resumed by re-running it from the top.
      ``max_workers=1`` runs them in-process rather than over a pool.
    """

    from greenflux.studies.mpc_physics_sweep import _run_one_path, run_physics_sweep

    if n_paths <= 0:
        raise ValueError("n_paths must be positive")
    if n_paths > full_draw_size:
        raise ValueError("n_paths cannot exceed full_draw_size")
    mapping = cell_params_mapping(
        context.params_mapping,
        lookback_regimes=lookback_regimes,
        temperature_season_sigma_c=temperature_season_sigma_c,
        n_paths=n_paths,
        full_draw_size=full_draw_size,
    )
    p = PlanningStudyParams.from_mapping(mapping)
    require_weather_process(p)
    # the guard still runs, on the pair the worker's single bag is equivalent to
    assert_arms_share_sampler(*arm_parameters(p, lookback_regimes=lookback_regimes))
    seed = p.seed + TRUTH_SEED_OFFSET

    def build(index, payload):
        return physics_row_from_payload(
            payload, path_index=index, lookback_regimes=lookback_regimes, p=p
        )

    started = time.perf_counter()
    if path_indices is None:
        _aggregate, per_path = run_physics_sweep(
            project_id=context.project_id,
            projects_root=context.projects_root,
            data_root=context.data_root,
            params_mapping=mapping,
            coefficients=context.coefficients,
            yield_response=context.yield_response,
            n_physics_paths=n_paths,
            n_realized_paths=full_draw_size,
            seed=seed,
            max_workers=max_workers,
            return_per_path=True,
        )
        rows = [build(index, per_path[index]) for index in sorted(per_path)]
        if on_row is not None:
            for row in rows:
                on_row(row)
        return rows, time.perf_counter() - started

    indices = list(path_indices)
    if any(index < 0 or index >= full_draw_size for index in indices):
        raise ValueError(f"path indices must lie in [0, {full_draw_size})")
    payloads = _physics_payloads(context, mapping, indices=indices, seed=seed)
    rows = []

    def land(result):
        index, outcome = result
        row = build(index, outcome)
        rows.append(row)
        if on_row is not None:
            on_row(row)

    if max_workers == 1:
        for payload in payloads:
            land(_run_one_path(payload))
    else:
        import os
        from concurrent.futures import ProcessPoolExecutor, as_completed

        workers = max_workers or min(os.cpu_count() or 1, len(payloads))
        with ProcessPoolExecutor(max_workers=workers) as pool:
            # submitted rather than mapped so a completed path is checkpointed the moment it
            # lands: at n=65 a pool that only reports at the end is not resumable at all, and
            # the Phase 4 review already recorded one hour-long sweep discarded by a late raise
            futures = [pool.submit(_run_one_path, payload) for payload in payloads]
            for future in as_completed(futures):
                land(future.result())
    rows.sort(key=lambda r: r.path_index)
    return rows, time.perf_counter() - started


def physics_row_from_payload(
    payload: Mapping[str, Any],
    *,
    path_index: int,
    lookback_regimes: int | None,
    p: PlanningStudyParams,
) -> PairedRow:
    """Turn one ``run_physics_sweep`` per-path payload into the shared row schema."""

    for mode in ARMS:
        if mode not in payload:
            raise ValueError(f"physics payload for path {path_index} has no '{mode}' arm")
        if "plan_configuration" not in payload[mode]:
            raise ValueError(
                f"physics payload for path {path_index}, mode '{mode}' carries no "
                "plan_configuration, so its per-replan solve status cannot be read"
            )
    return _build_row(
        plant="physics",
        path_index=path_index,
        lookback_regimes=lookback_regimes,
        sigma=p.temperature_season_sigma_c,
        margin_unit=closed_loop_margin_unit(p),
        margin_adaptive=float(payload[ADAPTIVE_ARM]["realized_margin"]),
        margin_baseline=float(payload[BASELINE_ARM]["realized_margin"]),
        replans_adaptive=payload[ADAPTIVE_ARM]["plan_configuration"].get("replans", []),
        replans_baseline=payload[BASELINE_ARM]["plan_configuration"].get("replans", []),
        mode_divergence=None,
        mode_divergence_note=PHYSICS_DIVERGENCE_NOTE,
        same_ensemble_verified=None,
        wall_adaptive=None,
        wall_baseline=None,
    )


# --- replan-cost probing and within-cell projection --------------------------------------------


@dataclass(frozen=True, kw_only=True)
class ReplanTiming:
    """One replan's size and wall clock. The unit a within-cell projection is built from."""

    week: int
    n_regimes: int
    wall_s: float
    solve_status: str

    def to_mapping(self) -> dict:
        return {
            "week": self.week,
            "n_regimes": self.n_regimes,
            "wall_s": self.wall_s,
            "solve_status": self.solve_status,
        }


def stratified_probe_weeks(n_weeks: int, *, n_points: int = 5) -> tuple[int, ...]:
    """Probe weeks spread across the SHRINKING horizon, not the first few.

    Consecutive front-loaded replans all have nearly the same ``n_regimes`` (112, 111, 110 ...),
    so they cannot identify how the cost scales with problem size — which is the one thing a
    projection needs. Spreading the probe over the horizon spans 112 regimes down to a handful,
    and costs far less than the same number of week-0 solves.
    """

    if n_weeks <= 0:
        raise ValueError("n_weeks must be positive")
    if n_points < 2:
        raise ValueError("a cost curve needs at least two points")
    span = min(n_points, n_weeks)
    return tuple(
        sorted({int(round(i * (n_weeks - 1) / (span - 1))) for i in range(span)})
    )


def probe_replan_cost(
    context: PlantContext,
    *,
    mode: str,
    lookback_regimes: int | None,
    weeks: Sequence[int],
    path_index: int = 0,
    full_draw_size: int,
    temperature_season_sigma_c: float | None = None,
) -> tuple[ReplanTiming, ...]:
    """Time individual replans of ONE arm through the shipped builder, without running a season.

    Timing only. The banked biomass / degree-days / committed-light state is a linear ramp rather
    than the season's own trajectory, so the SOLUTION is not the one the closed loop would find —
    but the LP's SIZE, which is what drives the cost, is exactly the one week ``w`` presents.
    Recorded as a probe, never as a row, so it can never reach the paired statistic.
    """

    mapping = cell_params_mapping(
        context.params_mapping,
        lookback_regimes=lookback_regimes,
        temperature_season_sigma_c=temperature_season_sigma_c,
        full_draw_size=full_draw_size,
    )
    base = PlanningStudyParams.from_mapping(mapping)
    require_weather_process(base)
    adaptive, baseline = arm_parameters(base, lookback_regimes=lookback_regimes)
    arm = adaptive if mode == ADAPTIVE_ARM else baseline
    paths = draw_realized_paths(context.days, base, full_draw_size=full_draw_size)
    plan_remaining, configuration = make_mode_plan_remaining(
        arm,
        context.coefficients,
        context.days,
        mode=mode,
        path=paths[path_index],
        yield_response=context.yield_response,
    )
    n_weeks = context.n_weeks
    out = []
    for week in weeks:
        if not (0 <= week < n_weeks):
            raise ValueError(f"probe week {week} is outside [0, {n_weeks})")
        fraction = week / max(n_weeks - 1, 1)
        started = time.perf_counter()
        plan_remaining(week, 0.4 * fraction, 3000.0 * fraction)
        elapsed = time.perf_counter() - started
        record = configuration.replans[-1]
        out.append(
            ReplanTiming(
                week=week,
                n_regimes=record.n_regimes,
                wall_s=elapsed,
                solve_status=record.solve_status,
            )
        )
    return tuple(out)


def fit_replan_cost_curve(timings: Sequence[ReplanTiming]) -> dict:
    """Log-log power fit ``wall_s = a * n_regimes ** b`` over measured replans.

    ``b`` is the number the first draft's compute basis assumed to be 0: it took a per-replan cost
    measured on a 4-regime instance and multiplied it by the replan count, which is the whole of
    the ~30x error. Reporting the exponent makes the assumption checkable instead of implicit.
    """

    usable = [t for t in timings if t.n_regimes > 0 and t.wall_s > 0.0]
    if len(usable) < 2:
        raise ValueError("a cost curve needs at least two positive measurements")
    import numpy as np

    x = np.log(np.array([t.n_regimes for t in usable], dtype=float))
    y = np.log(np.array([t.wall_s for t in usable], dtype=float))
    slope, intercept = np.polyfit(x, y, 1)
    predicted = intercept + slope * x
    residual = float(np.sum((y - predicted) ** 2))
    total = float(np.sum((y - y.mean()) ** 2))
    return {
        "form": "wall_s = a * n_regimes ** b",
        "a": float(math.exp(intercept)),
        "b": float(slope),
        "r2": (1.0 - residual / total) if total > 0.0 else None,
        "n_points": len(usable),
        "n_regimes_probed": [t.n_regimes for t in usable],
        "wall_s_probed": [t.wall_s for t in usable],
    }


def _loglog_interpolator(timings: Sequence[ReplanTiming]) -> Callable[[int], float]:
    """Piecewise log-log interpolation between the measured (n_regimes, wall_s) points.

    Preferred over the global power fit for the projection itself. A single power law across the
    whole range is dragged down by the cheap small-horizon replans, whose cost is mostly fixed
    per-replan overhead rather than LP scaling: on the measured ``L=None`` curve the global fit
    reproduces 53 s at 112 regimes against a measured 168 s, and understates the whole path by
    about a third — an error in the same direction, and of the same character, as the ~30x one
    the plan critique caught. Interpolation is exact at every measured point and the stratified
    probe brackets the full range, so no extrapolation is required.
    """

    points = sorted(
        {(t.n_regimes, t.wall_s) for t in timings if t.n_regimes > 0 and t.wall_s > 0.0}
    )
    if len(points) < 2:
        raise ValueError("a cost curve needs at least two positive measurements")
    xs = [math.log(r) for r, _ in points]
    ys = [math.log(w) for _, w in points]

    def value(n_regimes: int) -> float:
        x = math.log(max(n_regimes, 1))
        if x <= xs[0]:
            index = 0
        elif x >= xs[-1]:
            index = len(xs) - 2
        else:
            index = max(i for i in range(len(xs) - 1) if xs[i] <= x)
        slope = (ys[index + 1] - ys[index]) / (xs[index + 1] - xs[index])
        return math.exp(ys[index] + slope * (x - xs[index]))

    return value


def project_arm_path_wall_s(
    *, timings: Sequence[ReplanTiming], all_n_regimes: Sequence[int]
) -> dict:
    """Planner wall clock for ONE arm over a whole path, from that arm's OWN measured curve.

    Measured replans are used as measured; the rest are interpolated between the measurements in
    log-log space. This is a within-cell projection: a rate measured at ``L=2`` says nothing
    about ``L=None``, and 05-CONTEXT's measured 1.60 / 6.09 / 132.13 s at week 0 is why.

    The global power fit is reported alongside — its exponent ``b`` is the evidence that a
    constant per-replan rate is not available — and so is the total the fit alone would have
    given, so the reader can see how much the two disagree.
    """

    fit = fit_replan_cost_curve(timings)
    interpolate = _loglog_interpolator(timings)
    measured = {t.week: t.wall_s for t in timings}
    by_week = {t.week: t.n_regimes for t in timings}
    total = 0.0
    fit_total = 0.0
    n_measured = 0
    for week, n_regimes in enumerate(all_n_regimes):
        fit_total += fit["a"] * (n_regimes ** fit["b"])
        if week in measured and by_week[week] == n_regimes:
            total += measured[week]
            n_measured += 1
        else:
            total += interpolate(n_regimes)
    return {
        "projected_wall_s": total,
        "projection_method": "measured points, log-log interpolation between them",
        "projected_wall_s_global_power_fit": fit_total,
        "n_replans": len(all_n_regimes),
        "n_replans_measured": n_measured,
        "measured_wall_s": sum(measured.values()),
        "fit": fit,
    }


def replan_sizes(p: PlanningStudyParams, n_days: int) -> tuple[int, ...]:
    """``n_regimes`` at each replan of a season — the shrinking horizon, explicitly."""

    n_weeks = n_days // p.regime_length_days
    sizes = []
    for week in range(n_weeks):
        remaining = n_days - week * p.regime_length_days
        sizes.append((remaining + p.regime_length_days - 1) // p.regime_length_days)
    return tuple(sizes)


# --- the one API over both plants --------------------------------------------------------------


@dataclass(frozen=True, kw_only=True)
class PairedMeasurement:
    """One (plant, sigma, lookback) cell: its rows, its paired statistics and its wall clock."""

    plant: str
    lookback_regimes: int | None
    temperature_season_sigma_c: float
    margin_unit: str
    use_weather_process: bool
    full_draw_size: int
    rows: tuple[PairedRow, ...]
    statistics: PairedStatistics
    arm_configuration_difference: dict
    wall_s: float
    notes: tuple[str, ...]

    def to_mapping(self) -> dict:
        return {
            "plant": self.plant,
            "lookback_regimes": self.lookback_regimes,
            "temperature_season_sigma_c": self.temperature_season_sigma_c,
            "margin_unit": self.margin_unit,
            "use_weather_process": self.use_weather_process,
            "full_draw_size": self.full_draw_size,
            "row_schema": list(row_schema()),
            "rows": [row.to_mapping() for row in self.rows],
            "paired": self.statistics.to_mapping(),
            "arm_configuration_difference": self.arm_configuration_difference,
            "wall_s": self.wall_s,
            "notes": list(self.notes),
        }


def measure_paired_difference(
    context: PlantContext,
    *,
    plant: str,
    lookback_regimes: int | None,
    n_paths: int,
    full_draw_size: int,
    temperature_season_sigma_c: float | None = None,
    max_workers: int | None = None,
    path_indices: Sequence[int] | None = None,
    on_row: Callable[[PairedRow], None] | None = None,
    exclude_non_optimal: bool = True,
) -> PairedMeasurement:
    """The paired R6 difference over realized paths of one cell, on either plant.

    ``path_indices`` defaults to the contiguous prefix ``range(n_paths)``. Passing an explicit
    subset is what lets a long arm be split across processes and resumed: the paths are drawn at
    ``full_draw_size`` regardless, so index ``i`` is the same realized season however the work is
    partitioned.

    ``on_row`` is invoked with each completed row as it lands, which is what makes the pilot
    resumable: a cell that is interrupted has already checkpointed every path it finished.
    """

    if plant not in PLANTS:
        raise ValueError(f"unknown plant '{plant}'; expected one of {PLANTS}")
    indices = list(range(n_paths)) if path_indices is None else list(path_indices)
    if not indices:
        raise ValueError("at least one path index is required")
    mapping = cell_params_mapping(
        context.params_mapping,
        lookback_regimes=lookback_regimes,
        temperature_season_sigma_c=temperature_season_sigma_c,
        n_paths=n_paths,
        full_draw_size=full_draw_size,
    )
    base = PlanningStudyParams.from_mapping(mapping)
    require_weather_process(base)
    adaptive, baseline = arm_parameters(base, lookback_regimes=lookback_regimes)
    difference = {
        f.name: [getattr(adaptive, f.name), getattr(baseline, f.name)]
        for f in fields(PlanningStudyParams)
        if getattr(adaptive, f.name) != getattr(baseline, f.name)
    }
    notes: list[str] = []
    started = time.perf_counter()
    if plant == "surrogate":
        paths = draw_realized_paths(context.days, base, full_draw_size=full_draw_size)
        rows: list[PairedRow] = []
        for index in indices:
            row = measure_surrogate_path(
                context,
                path=paths[index],
                path_index=index,
                adaptive=adaptive,
                baseline=baseline,
            )
            rows.append(row)
            if on_row is not None:
                on_row(row)
        wall = time.perf_counter() - started
    else:
        rows, wall = measure_physics_paths(
            context,
            lookback_regimes=lookback_regimes,
            n_paths=max(n_paths, max(indices) + 1),
            full_draw_size=full_draw_size,
            temperature_season_sigma_c=temperature_season_sigma_c,
            max_workers=max_workers,
            path_indices=None if path_indices is None else indices,
            on_row=on_row,
        )
        notes.append(PHYSICS_DIVERGENCE_NOTE)
        notes.append(
            "the physics worker runs both arms from ONE parameter bag in one process, so "
            "affine_requested is True on the baseline arm too; affine_active = adaptive and "
            "p.affine_rule keeps it a no-op, and the pair is behaviourally the surrogate's"
        )
        # on_row was already invoked inside measure_physics_paths as each worker landed
    return PairedMeasurement(
        plant=plant,
        lookback_regimes=lookback_regimes,
        temperature_season_sigma_c=base.temperature_season_sigma_c,
        margin_unit=closed_loop_margin_unit(base),
        use_weather_process=base.use_weather_process,
        full_draw_size=full_draw_size,
        rows=tuple(rows),
        statistics=paired_statistics(rows, exclude_non_optimal=exclude_non_optimal),
        arm_configuration_difference=difference,
        wall_s=wall,
        notes=tuple(notes),
    )
