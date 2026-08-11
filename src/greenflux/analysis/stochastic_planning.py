"""Two-stage stochastic LP for macro greenhouse planning (cvxpy).

Resolution follows the standard two-time-scale decomposition of greenhouse optimal control
(van Henten): the crop/decision layer is sampled **daily** — degree-days, daily light integral
(DLI) and costs are daily aggregates that integrate the real day-to-day weather — while the
sub-daily climate dynamics are left to the forward simulator. Committed management targets are
**piecewise-constant over weekly regimes** (one value per `regime_length_days` block), matching
how growers commit tactical setpoints and the ~7-day tomato truss rhythm; delivery contracts are
due on specific days layered on the daily cumulative state.

First-stage decisions (committed, scenario-independent): per-regime temperature, supplemental
light, CO2. Second-stage recourse (per scenario, per day): harvest, deliveries, shortfalls.
Degree-days enter as linear delivery-timing constraints (the maturation×yield product is
deliberately avoided — it is bilinear/non-convex). Objective: maximize expected
[contract revenue + spot surplus − shortfall − energy cost].

Optional causal affine decision rules (``affine_rule=True``): the committed levers become
``u_{r,s} = a_r + B_r @ (causal_mask * w_s)`` — an intercept vector ``a`` plus a linear response
to each scenario's per-regime disturbance vector ``w_s`` (see ``DISTURBANCE_CHANNELS``). The
causality mask zeroes the columns for regimes ``>= r``, so a decision committed in regime ``r``
never sees regime ``r``'s or later weather, and regime 0's lever is the plain constant ``a_0`` —
non-anticipative within a single solve. Declared limit: within one solve regime 0 cannot adapt;
cross-replan adaptivity comes from the conditioned ensemble wired in Plans 04-02/04-03. The
option defaults off, in which case the assembly is byte-identical to the two-stage baseline.

**Identifiability of the rule (review cycle 2).** On a finite tree of ``S`` scenarios the masked
regressor block of regime ``r`` has rank at most ``S - 1`` (the disturbances are centred, so the
all-ones direction is already carried by the intercept). Once that block *saturates* at
``S - 1`` the map ``s -> B_r @ mw_s`` can realise an arbitrary vector of per-scenario values, so
``u_{r,s}`` degenerates into an unrestricted scenario-wise recourse variable and the "restricted
affine" policy class has collapsed into perfect foresight on the sampled tree. Three mechanisms
keep that visible and controllable:

* ``affine_lookback_regimes`` (``L``) restricts the rule to ``max(0, r - L) <= j < r``, which caps
  the per-regime regressor width at ``L * n_channels``. ``L * n_channels < S - 1`` is what stops
  the *saturation* argument above from applying — it is necessary for a restricted class, not
  sufficient for identification: a low-rank regressor (channels that move together across
  scenarios) can still let the affine optimum coincide with perfect foresight, and an unsaturated
  block has been measured doing exactly that. Saturation is therefore a sufficient condition for
  collapse, never a certificate against it. ``None`` (the default) is the unrestricted diagnostic
  upper bound.
* ``affine_regressor_ranks`` reports the per-regime masked column count and rank, so saturation
  is measured rather than latent.
* ``AffinePolicy`` + ``evaluate_affine_policy`` pin a *fitted* ``(a, B)`` and score it on a fresh
  disturbance set. The in-sample optimum is an upper bound on the rule's value; the out-of-sample
  evaluation is the honest number.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from greenflux.analysis._optional import require_cvxpy
from greenflux.analysis.economics import CropContract
from greenflux.analysis.planning_surrogate import MacroCoefficients
from greenflux.analysis.scenarios import PlanningScenario

#: How a delivery obligation is scored inside the LP.
#:
#: ``incremental`` — the repository's original scheme: deliver up to the contracted quantity at
#: each due date against harvest available by then, sell whatever is left at spot, penalize the
#: undelivered remainder.
#: ``cumulative_offtake`` — the off-take-agreement scheme: each contract states a *cumulative*
#: target, the whole crop is sold at the nominal price, and the asymmetric deviation cost of the
#: contract's tolerance band is charged at every delivery date on the cumulative position.
SETTLEMENTS = ("incremental", "cumulative_offtake")

#: What the planner optimises.
#:
#: ``profit`` — maximise revenue − resource cost − penalty. The grower is paid for everything it
#: grows, so whenever a lever's marginal produce is worth more than the lever costs the planner
#: uses it to saturation and the contract stops driving behaviour.
#: ``cost_and_penalty`` — minimise resource cost + expected penalty, with **no revenue term**.
#: The obligation is then the only reason to produce, so the plan grows what it owes and no more.
#: This is the objective used in the off-take-agreement literature this repository replicates;
#: revenue still appears in the *reported* economics, it is simply not optimised against.
OBJECTIVES = ("profit", "cost_and_penalty")

#: The disturbance channels an affine lever may react to, in order. Flattened regime-major so
#: component index == j * n_channels + channel.
#:
#: Units / sign: ``temperature_c`` is the regime-mean outdoor temperature **deviation from the
#: ensemble mean** in °C (positive = warmer than the ensemble mean), ``solar_mol_m2_day`` the
#: regime-mean solar DLI deviation in mol/m²/day (positive = brighter), ``gas_price_log`` the
#: natural-log gas-price deviation (dimensionless, positive = dearer gas).
#:
#: **Declared observation-time limit for the gas channel (AI-5).** Temperature and solar are
#: genuinely time-indexed: the value in slot ``j`` is that regime's own weather, so the ``j < r``
#: causality mask means "regime ``r`` reacts to weather that has already happened". The gas price
#: produced by the incumbent and conditioned samplers is a **single horizon-wide scenario
#: constant** replicated into every regime slot, so the same mask hands every regime ``r >= 1``
#: the whole horizon's gas price. This is recorded as an assumption, not hidden: the whole-horizon
#: gas price is treated as revealed after regime 0. Whether the channel should instead become
#: deterministic data known at replan time, or gain a genuine per-regime price path, is open work
#: deferred past this cycle — changing it would move the disturbance contract itself.
DISTURBANCE_CHANNELS = ("temperature_c", "solar_mol_m2_day", "gas_price_log")
N_DISTURBANCE_CHANNELS = len(DISTURBANCE_CHANNELS)

#: Relative tolerance for the probability-weighted zero-mean contract on the disturbance vectors
#: (see ``PlanningInputs.__post_init__``). Scaled by ``max(1, max|w|)``: on the production
#: ensemble (``|w| <= 26.6``) the producer's residual column mean is ``4.5e-15``, some seven
#: orders of magnitude inside the resulting ``2.7e-8`` band, while a genuinely uncentred channel
#: (a constant replicated across scenarios) is rejected loudly.
ZERO_MEAN_RELATIVE_TOLERANCE = 1e-9


@dataclass(frozen=True)
class PlanningInputs:
    """Everything the LP needs. Prices/limits are illustrative constants.

    Dynamics run over ``n_days`` daily steps; committed levers are piecewise-constant over
    ``regime_length_days``-day regimes. Scenario weather arrays and ``cdd_required`` keys /
    contract ``due_period`` are **daily** indices (1-based day within the horizon).
    """

    n_days: int
    regime_length_days: int
    base_temperature_c: float
    min_temperature_c: float
    max_temperature_c: float
    max_light_w_m2: float
    light_w_to_mol_m2_day: float
    max_co2_ppm: float
    electricity_price_per_kwh: float
    co2_price_per_kg: float
    spot_price_per_kg: float
    light_kwh_per_w: float
    co2_kg_per_ppm: float
    cdd_required_per_contract: dict[int, float]
    coefficients: MacroCoefficients
    scenarios: tuple[PlanningScenario, ...]
    contracts: tuple[CropContract, ...]
    initial_biomass_kg_m2: float = 0.0
    initial_degree_days: float = 0.0
    tie_break_weight: float = 1e-6
    optimize_contract_quantity: bool = False
    cvar_alpha: float = 0.2
    cvar_weight: float = 0.0
    settlement: str = "incremental"
    objective: str = "profit"
    #: Measured concave yield response. When set it replaces the linear
    #: ``biomass_kg_per_light_mol · DLI`` production model, which the plant refutes: the real
    #: response saturates by a factor of ten across the lamp range. Requires the
    #: ``cumulative_offtake`` settlement and the ``cost_and_penalty`` objective.
    yield_response: object | None = None
    #: Light already banked before this replan, and the day it happens on — the response curves
    #: are indexed by absolute day of the cycle, so a mid-season replan must say where it stands.
    initial_light_mol: float = 0.0
    replan_day: int = 0
    #: Affine decision rules: committed levers u_{r,s} = a_r + B_r @ (causal_mask * w_s).
    #: When True, scenario_disturbances is required and the first-stage levers become affine
    #: functions of the already-observed per-regime disturbances. Defaults off; with it off the
    #: assembly is byte-identical to the two-stage baseline.
    affine_rule: bool = False
    #: Per-scenario flattened disturbance vector w_s (one np.ndarray per scenario, same order as
    #: ``scenarios``), length n_regimes * n_channels in the pinned channel order. Ignored when
    #: ``affine_rule`` is False. Must satisfy the probability-weighted zero-mean contract
    #: ``|sum_s p_s w_s| <= tol`` componentwise — the LP prices ``a_r`` as the mean lever, and an
    #: uncentred channel silently breaks that identity (see ``__post_init__``).
    scenario_disturbances: tuple[np.ndarray, ...] | None = None
    #: Lookback window ``L`` for the affine rule: ``B_{r,j}`` may be nonzero only for
    #: ``max(0, r - L) <= j < r`` regimes. ``None`` (default) leaves the rule unrestricted — the
    #: pre-review behaviour, kept so nothing silently changes and so the unrestricted case stays
    #: measurable as a diagnostic upper bound. A finite ``L`` is what keeps the rule *identified*
    #: against a finite scenario tree: the per-regime regressor width is capped at
    #: ``L * N_DISTURBANCE_CHANNELS``, so with ``L * n_channels < n_scenarios - 1`` the masked
    #: block cannot saturate and the policy class stays strictly smaller than scenario-wise
    #: recourse. Ignored when ``affine_rule`` is False.
    affine_lookback_regimes: int | None = None
    #: Optional epsilon weight on ``||B||_1``, added to the affine objective as a *tie-break* that
    #: selects the minimum-L1 rule among the optimal ones. ``0.0`` (default) leaves the objective
    #: untouched. Without it ``B`` is only identified up to the null space of the regressor and
    #: two LP solvers report different Frobenius norms at the same optimum; the identified
    #: alternative that costs nothing is ``affine_lever_spread`` (a function of the realised
    #: policy, not of the basis). Enabling this grows the LP by ``|B|`` epigraph rows per lever.
    affine_b_tie_break_weight: float = 0.0

    def n_regimes(self) -> int:
        return (self.n_days + self.regime_length_days - 1) // self.regime_length_days

    def __post_init__(self) -> None:
        if self.settlement not in SETTLEMENTS:
            raise ValueError(f"unknown settlement '{self.settlement}'; expected {SETTLEMENTS}")
        if self.objective not in OBJECTIVES:
            raise ValueError(f"unknown objective '{self.objective}'; expected {OBJECTIVES}")
        if self.objective == "cost_and_penalty" and self.settlement != "cumulative_offtake":
            raise ValueError(
                "cost_and_penalty only makes sense against a delivery obligation; "
                "use settlement='cumulative_offtake'"
            )
        if self.yield_response is not None:
            if self.settlement != "cumulative_offtake":
                raise ValueError(
                    "a measured yield response is scored on cumulative position; "
                    "use settlement='cumulative_offtake'"
                )
            if self.objective != "cost_and_penalty":
                raise ValueError(
                    "a measured yield response bounds production from above, which prices "
                    "revenue optimistically; use objective='cost_and_penalty'"
                )
        if self.settlement == "cumulative_offtake" and self.optimize_contract_quantity:
            raise ValueError(
                "cumulative_offtake settles a signed contract; the quantity is not a decision"
            )
        if self.affine_rule and self.scenario_disturbances is None:
            raise ValueError(
                "affine_rule=True requires scenario_disturbances: one flattened per-regime "
                "disturbance vector per scenario"
            )
        if self.affine_lookback_regimes is not None:
            lookback = self.affine_lookback_regimes
            if isinstance(lookback, bool) or not isinstance(lookback, (int, np.integer)):
                raise ValueError(
                    "affine_lookback_regimes must be a positive int or None, got "
                    f"{lookback!r} of type {type(lookback).__name__}"
                )
            if int(lookback) < 1:
                raise ValueError(
                    f"affine_lookback_regimes must be >= 1 (or None for unrestricted), got "
                    f"{int(lookback)}"
                )
        if self.affine_b_tie_break_weight < 0.0:
            raise ValueError(
                "affine_b_tie_break_weight must be >= 0 (0 disables the ||B||_1 tie-break), got "
                f"{self.affine_b_tie_break_weight}"
            )
        if self.affine_rule:
            n_expected = self.n_regimes() * N_DISTURBANCE_CHANNELS
            if len(self.scenario_disturbances) != len(self.scenarios):
                raise ValueError(
                    f"affine_rule=True: expected {len(self.scenarios)} scenario disturbance "
                    f"vectors, got {len(self.scenario_disturbances)}"
                )
            for index, w in enumerate(self.scenario_disturbances):
                w_array = np.asarray(w, dtype=float)
                if w_array.shape != (n_expected,):
                    raise ValueError(
                        f"affine_rule=True: scenario {index} disturbance vector has shape "
                        f"{w_array.shape}, expected ({n_expected},)"
                    )
                if not np.all(np.isfinite(w_array)):
                    raise ValueError(
                        f"affine_rule=True: scenario {index} disturbance vector is not finite"
                    )
            self._validate_zero_mean_disturbances()

    def _validate_zero_mean_disturbances(self) -> None:
        """Enforce the affine pricing contract: ``sum_s p_s == 1`` and ``sum_s p_s w_s == 0``.

        The affine formulation only means what it says when the disturbances are centred on the
        *same* weights the LP prices them with: ``a_r = sum_s p_s u_{r,s}`` expands to
        ``sum_s p_s (a_r + M_s b) = (sum_s p_s) a_r + M_{sum_s p_s w_s} b``, so it needs **both**
        halves — unit probability mass and zero-mean regressors. Without them the reported plan
        (the intercept vector) is not the policy the objective costed — a caller applying
        ``light_w_m2`` beyond regime 0 would apply a setpoint the LP never priced — and the
        tie-break ramp on the mean lever can be arbitraged by moving lever mass through ``B``
        against a constant regressor. With probabilities ``(0.5, 0.3)`` the centring check alone
        passes while ``a_r`` is 0.8x the mean lever, silently.

        Centring must therefore happen at the producer, with these probabilities. Producers that
        centre on the unweighted mean are correct only for a uniform ensemble.
        """

        stacked = np.array(
            [np.asarray(w, dtype=float) for w in self.scenario_disturbances], dtype=float
        )
        probabilities = np.array([s.probability for s in self.scenarios], dtype=float)
        probability_mass = float(np.sum(probabilities))
        if abs(probability_mass - 1.0) > ZERO_MEAN_RELATIVE_TOLERANCE:
            raise ValueError(
                "affine_rule=True: the scenario probabilities must sum to 1, got "
                f"{probability_mass!r}. a_r is priced as the mean lever sum_s p_s u_{{r,s}}, "
                "which is only the intercept when the weights carry unit mass — a deficient "
                "mass scales the reported plan away from the policy the objective costed."
            )
        weighted_mean = probabilities @ stacked
        scale = float(np.max(np.abs(stacked))) if stacked.size else 0.0
        tolerance = ZERO_MEAN_RELATIVE_TOLERANCE * max(1.0, scale)
        offending = np.flatnonzero(np.abs(weighted_mean) > tolerance)
        if offending.size == 0:
            return
        index = int(offending[0])
        regime = index // N_DISTURBANCE_CHANNELS
        channel = DISTURBANCE_CHANNELS[index % N_DISTURBANCE_CHANNELS]
        raise ValueError(
            "affine_rule=True: scenario_disturbances must be centred on the scenario "
            f"probabilities; channel '{channel}' of regime {regime} has probability-weighted "
            f"mean {float(weighted_mean[index])!r} (tolerance {tolerance!r}); "
            f"{int(offending.size)} of {weighted_mean.size} components violate the contract. "
            "a_r is priced as the mean lever sum_s p_s u_{r,s}, which is only the intercept when "
            "the regressors are centred — centre w_s at the producer, using these probabilities."
        )


@dataclass(frozen=True)
class PlanningResult:
    """The committed plan (one value per weekly regime) + expected economics."""

    status: str
    expected_margin: float
    temperature_c: tuple[float, ...]
    light_w_m2: tuple[float, ...]
    co2_ppm: tuple[float, ...]
    per_scenario_delivered_kg_m2: tuple[float, ...]
    per_scenario_shortfall_kg_m2: tuple[float, ...]
    contract_quantity_kg_m2: tuple[float, ...] = ()
    #: The fitted causal affine rule, present only when ``affine_rule=True`` and the solve reached
    #: an optimum. ``temperature_c``/``light_w_m2``/``co2_ppm`` above are this policy's intercepts;
    #: the policy additionally carries the ``B`` blocks, so the rule can be pinned and scored on a
    #: fresh disturbance set with ``evaluate_affine_policy``.
    affine_policy: "AffinePolicy | None" = None


@dataclass(frozen=True)
class _AffineBlock:
    """One regime's permitted ``B`` block: which ``w`` columns it reads and where it is packed.

    ``column_start``/``column_stop`` index the flattened disturbance vector ``w_s``;
    ``offset``/``width`` index the packed per-lever rule vector. ``width == 0`` for regime 0 (and
    for any regime whose lookback window is empty), which carries no rule coefficients at all.
    """

    regime: int
    column_start: int
    column_stop: int
    offset: int
    width: int


def _effective_lookback(lookback: int | None, n_regimes: int) -> int | None:
    """Normalize a lookback to the canonical value that yields the same window.

    ``max(0, r - L)`` is ``0`` for every ``r < n_regimes`` as soon as ``L >= n_regimes - 1``, so
    every such ``L`` — including ``None`` — describes the *same* unrestricted rule and the same
    packed layout. This is the comparison ``_check_policy_matches`` uses: a policy fitted at
    ``L = 10**6`` on a 4-regime instance is byte-identical to one fitted at ``L = None``, and
    refusing to score it on an equivalent instance would be a false alarm. The stored field is
    left untouched — callers (studies, artifacts) report the lookback they asked for.
    """

    if lookback is None:
        return None
    return None if int(lookback) >= max(0, n_regimes - 1) else int(lookback)


def _affine_blocks(
    n_regimes: int, n_channels: int, lookback: int | None
) -> tuple[tuple[_AffineBlock, ...], int]:
    """The permitted ``B`` blocks and the packed rule length, for the causal + lookback window.

    Causality is what block ``r`` spans: columns ``max(0, r - lookback) * n_channels`` up to
    ``r * n_channels``, i.e. the disturbances of regimes **strictly before** ``r`` and, with a
    finite ``lookback``, only the ``lookback`` most recent of those. Regime 0's block is empty, so
    its lever is the plain constant ``a_0`` (non-anticipative). ``lookback=None`` keeps the full
    history.

    Declaring ``B`` over exactly these entries makes causality and the lookback **structural**
    rather than data-enforced: an entry the window forbids is not a variable at all, so it cannot
    be a free zero-cost column whose value is a solver convention, and ``||B||`` sums only over
    coefficients the formulation actually permits. There is deliberately no second (mask-shaped)
    definition of the window to drift out of step with this one.
    """

    blocks = []
    offset = 0
    for regime in range(n_regimes):
        first = 0 if lookback is None else max(0, regime - int(lookback))
        column_start = first * n_channels
        column_stop = regime * n_channels
        width = column_stop - column_start
        blocks.append(
            _AffineBlock(
                regime=regime,
                column_start=column_start,
                column_stop=column_stop,
                offset=offset,
                width=width,
            )
        )
        offset += width
    return tuple(blocks), offset


def _affine_regressor(
    w: np.ndarray, blocks: tuple[_AffineBlock, ...], total: int
):
    """Sparse (n_regimes, total) matrix ``M`` with ``M @ b`` == the per-regime rule response.

    Row ``r`` holds this scenario's permitted disturbance components in the packed positions of
    regime ``r``'s block, so ``u_s = a + M_s @ b`` reproduces
    ``u_{r,s} = a_r + Σ_{j in window(r)} B_{r,j} · w_{s,j}`` with no masked-away variables.
    """

    from scipy import sparse

    rows: list[int] = []
    cols: list[int] = []
    data: list[float] = []
    for block in blocks:
        if block.width == 0:
            continue
        rows.extend([block.regime] * block.width)
        cols.extend(range(block.offset, block.offset + block.width))
        data.extend(float(x) for x in w[block.column_start : block.column_stop])
    return sparse.csr_matrix(
        (np.asarray(data, dtype=float), (rows, cols)),
        shape=(len(blocks), total),
    )


def _affine_apply(
    intercept: np.ndarray,
    rule: np.ndarray,
    w: np.ndarray,
    blocks: tuple[_AffineBlock, ...],
) -> np.ndarray:
    """Numeric ``u = a + B·(mask ⊙ w)`` for one scenario (numpy only, no solver, no scipy)."""

    out = np.array(intercept, dtype=float, copy=True)
    for block in blocks:
        if block.width == 0:
            continue
        out[block.regime] += float(
            np.dot(
                rule[block.offset : block.offset + block.width],
                w[block.column_start : block.column_stop],
            )
        )
    return out


@dataclass(frozen=True)
class AffinePolicy:
    """A fitted causal affine decision rule: intercepts plus the packed ``B`` blocks.

    ``u_{r,s} = a_r + Σ_{j in window(r)} B_{r,j} · w_{s,j}``, with
    ``window(r) = [max(0, r - lookback_regimes), r)``. Intercept units are °C (temperature),
    W/m² (supplemental light) and ppm (CO2) per regime; rule units are lever-units per unit of
    the corresponding disturbance channel (see ``DISTURBANCE_CHANNELS`` for channel units).
    Sign: a positive coefficient raises the lever when that channel runs above the ensemble mean.

    The rule vectors are packed over the permitted blocks only (regime-major, then the block's own
    ``w`` columns in flattened order); use ``blocks()`` to recover the mapping. This is the object
    that makes an **out-of-sample** evaluation possible: pin ``(a, B)`` and score them on a fresh
    disturbance set with ``evaluate_affine_policy``.
    """

    n_regimes: int
    n_channels: int
    lookback_regimes: int | None
    intercept_temperature_c: tuple[float, ...]
    intercept_light_w_m2: tuple[float, ...]
    intercept_co2_ppm: tuple[float, ...]
    rule_temperature_c: tuple[float, ...]
    rule_light_w_m2: tuple[float, ...]
    rule_co2_ppm: tuple[float, ...]

    def blocks(self) -> tuple[_AffineBlock, ...]:
        """The permitted ``B`` blocks this policy's packed rule vectors are indexed by."""

        return _affine_blocks(self.n_regimes, self.n_channels, self.lookback_regimes)[0]

    def levers_for(self, w) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        """Realized ``(temperature_c, light_w_m2, co2_ppm)`` per regime for one disturbance vector.

        No bounds are applied here — this is the raw rule output. ``evaluate_affine_policy``
        saturates it to the actuator limits and reports the clipped magnitude.
        """

        blocks = self.blocks()
        w_array = np.asarray(w, dtype=float)
        expected = self.n_regimes * self.n_channels
        if w_array.shape != (expected,):
            raise ValueError(
                f"disturbance vector has shape {w_array.shape}, expected ({expected},)"
            )
        return (
            _affine_apply(
                np.asarray(self.intercept_temperature_c, dtype=float),
                np.asarray(self.rule_temperature_c, dtype=float),
                w_array,
                blocks,
            ),
            _affine_apply(
                np.asarray(self.intercept_light_w_m2, dtype=float),
                np.asarray(self.rule_light_w_m2, dtype=float),
                w_array,
                blocks,
            ),
            _affine_apply(
                np.asarray(self.intercept_co2_ppm, dtype=float),
                np.asarray(self.rule_co2_ppm, dtype=float),
                w_array,
                blocks,
            ),
        )

    def b_norm_frobenius(self) -> float:
        """Frobenius norm of the stacked rule blocks.

        **Not identified** unless the regressor blocks have full column rank (see the module
        docstring): two LP solvers can report materially different norms at the same optimum.
        Prefer ``affine_lever_spread``, which is a function of the realized policy rather than of
        the basis the solver happened to land on.
        """

        total = 0.0
        for rule in (self.rule_temperature_c, self.rule_light_w_m2, self.rule_co2_ppm):
            total += float(np.sum(np.asarray(rule, dtype=float) ** 2))
        return float(np.sqrt(total))


@dataclass(frozen=True)
class AffineLeverSpread:
    """Per-regime ``max_s |u_{r,s} − a_r|``: how far the rule moves each lever off its intercept.

    Units match the levers (°C, W/m², ppm). Unlike ``||B||`` this is a function of the *policy*
    (the realized per-scenario levers) and not of the basis, so it is identified at a degenerate
    optimum and is the diagnostic worth reporting. Zero in every regime means the rule is inert:
    the affine solve has found no adaptivity at all.
    """

    temperature_c: tuple[float, ...]
    light_w_m2: tuple[float, ...]
    co2_ppm: tuple[float, ...]

    def max_abs(self) -> float:
        """The largest spread over all levers and regimes (0.0 when the rule is inert)."""

        values = [
            *self.temperature_c,
            *self.light_w_m2,
            *self.co2_ppm,
        ]
        return max((abs(float(v)) for v in values), default=0.0)


def affine_lever_spread(policy: AffinePolicy, disturbances) -> AffineLeverSpread:
    """``max_s |u_{r,s} − a_r|`` per regime for a fitted policy over a disturbance set."""

    spreads = {
        "temperature_c": np.zeros(policy.n_regimes),
        "light_w_m2": np.zeros(policy.n_regimes),
        "co2_ppm": np.zeros(policy.n_regimes),
    }
    intercepts = (
        np.asarray(policy.intercept_temperature_c, dtype=float),
        np.asarray(policy.intercept_light_w_m2, dtype=float),
        np.asarray(policy.intercept_co2_ppm, dtype=float),
    )
    for w in disturbances:
        levers = policy.levers_for(w)
        for key, lever, intercept in zip(spreads, levers, intercepts):
            spreads[key] = np.maximum(spreads[key], np.abs(lever - intercept))
    return AffineLeverSpread(
        temperature_c=tuple(float(x) for x in spreads["temperature_c"]),
        light_w_m2=tuple(float(x) for x in spreads["light_w_m2"]),
        co2_ppm=tuple(float(x) for x in spreads["co2_ppm"]),
    )


@dataclass(frozen=True)
class AffineRegimeRank:
    """Identifiability diagnostic for one regime's masked regressor block.

    ``masked_columns`` is the number of ``B`` coefficients the causal + lookback window permits
    for this regime; ``rank`` is the rank of the ``(n_scenarios, masked_columns)`` block of the
    stacked disturbance matrix. ``saturated`` is ``rank >= n_scenarios - 1``: at that point the
    map ``s -> B_r @ mw_s`` spans every zero-mean vector of per-scenario values, so ``u_{r,s}``
    is an unrestricted scenario-wise decision and the restricted affine class has collapsed into
    perfect foresight *on the sampled tree*.
    """

    regime: int
    masked_columns: int
    rank: int
    saturated: bool


def affine_regressor_ranks(inputs: "PlanningInputs") -> tuple[AffineRegimeRank, ...]:
    """Per-regime masked column count and rank of ``mask_r ⊙ W`` across scenarios.

    Pure and cheap (one small SVD per regime, at most ``n_scenarios × masked_columns``). Raises
    when the instance carries no disturbances — a silent empty answer would hide the very thing
    this diagnostic exists to expose.
    """

    if inputs.scenario_disturbances is None:
        raise ValueError(
            "affine_regressor_ranks needs scenario_disturbances; the instance carries none"
        )
    stacked = np.array(
        [np.asarray(w, dtype=float) for w in inputs.scenario_disturbances], dtype=float
    )
    n_scenarios = stacked.shape[0]
    blocks, _ = _affine_blocks(
        inputs.n_regimes(), N_DISTURBANCE_CHANNELS, inputs.affine_lookback_regimes
    )
    out = []
    for block in blocks:
        if block.width == 0:
            rank = 0
        else:
            rank = int(
                np.linalg.matrix_rank(stacked[:, block.column_start : block.column_stop])
            )
        out.append(
            AffineRegimeRank(
                regime=block.regime,
                masked_columns=block.width,
                rank=rank,
                saturated=bool(rank >= n_scenarios - 1),
            )
        )
    return tuple(out)


def _regime_map(n_days: int, regime_length_days: int) -> np.ndarray:
    """Binary (n_days × n_regimes) map expanding per-regime values to per-day values."""

    n_regimes = (n_days + regime_length_days - 1) // regime_length_days
    matrix = np.zeros((n_days, n_regimes), dtype=float)
    for day in range(n_days):
        matrix[day, day // regime_length_days] = 1.0
    return matrix


@dataclass(frozen=True)
class _Assembled:
    """Internal: a built LP plus handles needed to read the solution."""

    problem: object
    temperature: object
    light: object
    co2: object
    delivered: list
    shortfall: list
    committed: list
    #: On the affine branch these are the rule matrices ``(B_temperature, B_light, B_co2)``; on
    #: the two-stage path it is None and the ``temperature``/``light``/``co2`` handles are the
    #: lever variables. On the affine branch those same handles hold the ``a`` (intercept)
    #: vectors, so ``solve_stochastic_plan`` reads the reported plan unchanged. The matrices are
    #: **packed**: one flat variable per lever over the permitted blocks (see ``_affine_blocks``).
    affine: tuple | None = None
    #: On the affine branch, the packed-block layout and lookback the ``affine`` vectors use.
    affine_blocks: tuple | None = None


def _scenario_economics(
    cp,
    *,
    inputs: PlanningInputs,
    scenario,
    temperature_daily,
    light_daily,
    co2_daily,
    committed_out,
    constraints: list,
    delivered_out: list,
    shortfall_out: list,
):
    """One scenario's recourse, contract settlement and resource costs -> its margin.

    Shared by every assembly path (two-stage, affine, fitted-policy evaluation). The caller owns
    the *levers*: it supplies the per-day lever expansions, which are cvxpy expressions in the
    two-stage / affine cases and constants in the policy-evaluation case. Everything downstream of
    the levers — the daily light integral, the biomass path, the off-take or incremental
    settlement, the heating deficit and the three resource costs — lives here, once.

    Sign convention: the returned margin is a **revenue minus costs** quantity in currency/m²;
    penalties, gas, light and CO2 all enter negatively. ``constraints``, ``delivered_out`` and
    ``shortfall_out`` are appended to in place, in the same order the two-stage path built them,
    so the assembled program is unchanged by the extraction.

    Keeping this in one place is deliberate: the affine arm is *compared against* the two-stage
    arm, so a contract or cost change applied to only one of two copies would silently price a
    different problem — the same failure mode ``CLAUDE.md`` names for diverging fixed-step and
    IVP physics.
    """

    n_days = inputs.n_days
    c = inputs.coefficients

    outdoor = np.asarray(scenario.period_outdoor_temperature_c, dtype=float)
    solar_dli = np.asarray(scenario.period_solar_light_sum_mol_m2_day, dtype=float)

    dli_daily = solar_dli + inputs.light_w_to_mol_m2_day * light_daily
    biomass_rate = c.biomass_kg_per_light_mol * dli_daily + c.biomass_kg_per_co2_ppm * co2_daily
    potential_yield = inputs.initial_biomass_kg_m2 + cp.cumsum(biomass_rate)

    spot_price = (
        scenario.spot_price_per_kg
        if getattr(scenario, "spot_price_per_kg", None) is not None
        else inputs.spot_price_per_kg
    )

    if inputs.settlement == "cumulative_offtake":
        # The signed off-take agreement: the whole crop sells at the nominal price and the
        # asymmetric deviation cost is charged on the CUMULATIVE position at every date.
        # There is no harvest-timing decision — the position is what the plant has grown.
        # With a cost-and-penalty objective the crop is not a source of income to the
        # planner: the obligation is the only reason to grow anything. Dropping the term
        # (rather than pricing it) is what stops a profitable lever being saturated
        # regardless of the contract, which would make every planning mode identical.
        scenario_revenue = (
            0.0
            if inputs.objective == "cost_and_penalty"
            else inputs.contracts[0].price_per_kg * potential_yield[n_days - 1]
        )
        scenario_penalty = 0.0
        cumulative_light = inputs.initial_light_mol + cp.cumsum(dli_daily)
        for contract in inputs.contracts:
            if inputs.yield_response is None:
                realized = potential_yield[contract.due_period - 1]
            else:
                # Production follows the MEASURED concave response, not a linear coefficient.
                # The affine pieces' minimum is the concave interpolant, so bounding the
                # variable above by every piece reproduces it exactly while keeping the
                # program linear. It is an upper bound rather than an equality because
                # equality with a concave function is not convex; under a cost objective the
                # shortfall side (which wants the bound tight) is therefore exact, and the
                # surplus side is optimistic. See yield_response for the declared limits.
                pieces = inputs.yield_response.anchored_segments(
                    day=inputs.replan_day + contract.due_period,
                    realized_yield_kg_m2=inputs.initial_biomass_kg_m2,
                    realized_light_mol=inputs.initial_light_mol,
                    replan_day=inputs.replan_day,
                )
                realized = cp.Variable()
                for slope, intercept in pieces:
                    constraints.append(
                        realized <= slope * cumulative_light[contract.due_period - 1] + intercept
                    )
            shortfall = cp.Variable(nonneg=True)
            surplus = cp.Variable(nonneg=True)
            constraints.append(shortfall >= contract.lower_band_kg_m2() - realized)
            constraints.append(surplus >= realized - contract.upper_band_kg_m2())
            scenario_penalty = (
                scenario_penalty
                + contract.shortfall_penalty_per_kg * shortfall
                + contract.surplus_penalty_per_kg * surplus
            )
            delivered_out.append(realized)
            shortfall_out.append(shortfall)
    else:
        harvest = cp.Variable(n_days, nonneg=True)
        cumulative_harvest = cp.cumsum(harvest)
        constraints.append(cumulative_harvest <= potential_yield)

        scenario_revenue = 0.0
        scenario_penalty = 0.0
        cumulative_contract_delivery = 0.0
        for contract, committed in zip(inputs.contracts, committed_out):
            deliver = cp.Variable(nonneg=True)
            constraints.append(
                deliver
                <= cumulative_harvest[contract.due_period - 1] - cumulative_contract_delivery
            )
            constraints.append(deliver <= committed)
            cumulative_contract_delivery = cumulative_contract_delivery + deliver
            scenario_revenue = scenario_revenue + contract.price_per_kg * deliver

            shortfall = cp.Variable(nonneg=True)
            constraints.append(shortfall >= committed - deliver)
            scenario_penalty = scenario_penalty + contract.shortfall_penalty_per_kg * shortfall

            delivered_out.append(deliver)
            shortfall_out.append(shortfall)

        surplus = cumulative_harvest[n_days - 1] - cumulative_contract_delivery
        scenario_revenue = scenario_revenue + spot_price * surplus

    # lamps offset heating: deficit = max(T - T_out - k*light, 0), still affine inside pos()
    deficit = cp.pos(
        temperature_daily - cp.Constant(outdoor) - c.heating_offset_c_per_light_w * light_daily
    )
    # the fitted coefficient is already FUEL kWh per degree-day (no second efficiency divide)
    gas_kwh = c.gas_kwh_per_degreeday_m2 * cp.sum(deficit)
    gas_cost = scenario.gas_price_per_kwh * gas_kwh
    light_cost = inputs.electricity_price_per_kwh * inputs.light_kwh_per_w * cp.sum(light_daily)
    co2_cost = inputs.co2_price_per_kg * inputs.co2_kg_per_ppm * cp.sum(co2_daily)

    return scenario_revenue - scenario_penalty - gas_cost - light_cost - co2_cost


def _expected_objective(cp, inputs: PlanningInputs, expected_terms, scenario_margins, constraints):
    """Expectation, optionally blended with CVaR (Rockafellar-Uryasev), shared by every path."""

    objective_expr = cp.sum(cp.hstack(expected_terms))
    if inputs.cvar_weight > 0.0:
        # Rockafellar-Uryasev: CVaR_alpha(margin) = max_eta { eta - (1/alpha) E[(eta - margin)+] }
        # Blending it with the expectation keeps the problem an LP and makes the grower
        # risk-averse: a forward contract converts uncertain spot revenue into certain revenue,
        # which is exactly why forward contracts exist and what a risk-neutral objective misses.
        eta = cp.Variable()
        shortfalls = []
        for probability, margin in scenario_margins:
            u = cp.Variable(nonneg=True)
            constraints.append(u >= eta - margin)
            shortfalls.append(probability * u)
        cvar = eta - cp.sum(cp.hstack(shortfalls)) / inputs.cvar_alpha
        objective_expr = (1.0 - inputs.cvar_weight) * objective_expr + inputs.cvar_weight * cvar
    return objective_expr


def _assemble_affine(cp, scenarios, inputs: PlanningInputs, *, fixed_plan=None) -> "_Assembled":
    """The causal affine decision-rule assembly (``affine_rule=True``).

    Committed levers ``u_{r,s} = a_r + B_r @ w_s|window(r)`` replace the two-stage first-stage
    variables: an intercept vector ``a`` (the reported plan) plus, per lever, a rule vector packed
    over the **permitted blocks only** — regime ``r`` reads the disturbances of regimes
    ``max(0, r - affine_lookback_regimes) <= j < r``. Causality and the lookback are therefore
    structural: a forbidden coefficient is not a variable, so it cannot be a free zero-cost column
    whose value is a solver convention, and ``||B||`` sums over permitted entries only. Regime 0
    carries no rule coefficients at all, so its lever is the plain constant ``a_0`` —
    scenario-independent within a solve (non-anticipative).

    The objective reads the ``a`` vectors as the reported plan exactly as the two-stage path reads
    its levers; the packed rule vectors and per-scenario lever values are internal, exposed via
    ``_Assembled.affine`` / ``_Assembled.affine_blocks``.

    ``fixed_plan`` is a two-stage concept; under an affine rule it pins ``a`` to the plan's
    per-regime values and ``B`` to zero, evaluating the baseline (intercept) part of the policy
    so ``stochastic_value_metrics`` stays well-defined on the affine path's intercepts. To score a
    *fitted* rule — the honest out-of-sample number — use ``evaluate_affine_policy``, which pins
    both ``a`` and ``B`` and leaves only the recourse free.
    """

    n_days = inputs.n_days
    n_regimes = inputs.n_regimes()
    regime_map = _regime_map(n_days, inputs.regime_length_days)
    n_channels = N_DISTURBANCE_CHANNELS
    blocks, n_rule = _affine_blocks(n_regimes, n_channels, inputs.affine_lookback_regimes)

    # intercepts (the reported plan) and the packed rule vectors, per lever
    a_temperature = cp.Variable(n_regimes, name="a_temperature_c")
    a_light = cp.Variable(n_regimes, name="a_light_w_m2")
    a_co2 = cp.Variable(n_regimes, name="a_co2_ppm")
    if n_rule > 0:
        b_temperature = cp.Variable(n_rule, name="B_temperature_c")
        b_light = cp.Variable(n_rule, name="B_light_w_m2")
        b_co2 = cp.Variable(n_rule, name="B_co2_ppm")
    else:
        # a single-regime horizon (or an empty window) permits no rule coefficients at all; a
        # zero-length cvxpy variable is not worth the special cases downstream
        b_temperature = b_light = b_co2 = None

    if fixed_plan is None:
        # The intercepts ARE the committed (reported) plan, so they must be feasible setpoints,
        # bounded exactly as the two-stage path bounds its lever variables. Given the enforced
        # probability-weighted zero-mean contract on the disturbances, a_r == sum_s p_s u_{r,s} is
        # a convex combination of per-scenario levers that are themselves bounded below, so these
        # rows are redundant rather than restrictive (measured on the 112-regime instance: active
        # in 53 regimes, never distorting — max |mean_s(u_light) - a_light| = 2.0e-13). They are
        # kept because they are the bounds the *reported* plan is read against: a caller applying
        # PlanningResult.light_w_m2 is entitled to an in-range setpoint whatever the ensemble, and
        # because they preserve feasibility cheaply if a future producer weakens the centring.
        constraints = [
            a_temperature >= inputs.min_temperature_c,
            a_temperature <= inputs.max_temperature_c,
            a_light >= 0.0,
            a_light <= inputs.max_light_w_m2,
            a_co2 >= 0.0,
            a_co2 <= inputs.max_co2_ppm,
        ]
    else:
        # pin the intercepts to the plan and the rule to zero: with B == 0 the per-scenario
        # lever collapses to the plan's per-regime values — evaluating the baseline (intercept)
        # part of the policy. Without the B pin the evaluation would re-choose the rule knowing
        # the ensemble, which would make the EEV-style comparison dishonest.
        constraints = [
            a_temperature == np.asarray(fixed_plan[0], dtype=float),
            a_light == np.asarray(fixed_plan[1], dtype=float),
            a_co2 == np.asarray(fixed_plan[2], dtype=float),
        ]
        if n_rule > 0:
            constraints.extend(
                [b_temperature == 0.0, b_light == 0.0, b_co2 == 0.0]
            )

    disturbances = [np.asarray(w, dtype=float) for w in inputs.scenario_disturbances]
    probabilities = np.array([s.probability for s in scenarios], dtype=float)
    scenario_levers = []
    for w_s in disturbances:
        # M_s @ b is exactly sum_{j in window(r)} B_{r,j} w_{s,j}; forbidden entries have no
        # variable, so regime 0 (empty window) reads a_0 alone
        if n_rule > 0:
            regressor = _affine_regressor(w_s, blocks, n_rule)
            u_temperature_s = a_temperature + regressor @ b_temperature
            u_light_s = a_light + regressor @ b_light
            u_co2_s = a_co2 + regressor @ b_co2
        else:
            u_temperature_s, u_light_s, u_co2_s = a_temperature, a_light, a_co2
        if fixed_plan is None:
            # the lever bounds are per-scenario under an affine rule
            constraints.append(u_temperature_s >= inputs.min_temperature_c)
            constraints.append(u_temperature_s <= inputs.max_temperature_c)
            constraints.append(u_light_s >= 0.0)
            constraints.append(u_light_s <= inputs.max_light_w_m2)
            constraints.append(u_co2_s >= 0.0)
            constraints.append(u_co2_s <= inputs.max_co2_ppm)
        scenario_levers.append((u_temperature_s, u_light_s, u_co2_s))

    # First-stage commitment per contract (identical to the two-stage path).
    committed_out = []
    for index, contract in enumerate(inputs.contracts):
        if not inputs.optimize_contract_quantity:
            committed_out.append(contract.quantity_kg_m2)
            continue
        q = cp.Variable(nonneg=True)
        if fixed_plan is not None and len(fixed_plan) > 3:
            constraints.append(q == float(fixed_plan[3][index]))
        else:
            constraints.append(q <= contract.quantity_kg_m2)
        committed_out.append(q)

    expected_terms = []
    scenario_margins = []
    delivered_out = []
    shortfall_out = []
    for s_index, scenario in enumerate(scenarios):
        # the committed lever for THIS scenario: the daily expansion of u_s (per-scenario because
        # u_s depends on the scenario's masked disturbance)
        u_temperature_s, u_light_s, u_co2_s = scenario_levers[s_index]
        temperature_daily = regime_map @ u_temperature_s
        light_daily = regime_map @ u_light_s
        co2_daily = regime_map @ u_co2_s

        # degree-day timing is per-scenario under an affine rule (temperature_daily varies by
        # scenario), so the delivery-timing constraints are enforced scenario by scenario
        cumulative_dd = inputs.initial_degree_days + cp.cumsum(
            temperature_daily - inputs.base_temperature_c
        )
        for due_day, cdd_req in inputs.cdd_required_per_contract.items():
            constraints.append(cumulative_dd[due_day - 1] >= cdd_req)

        scenario_margin = _scenario_economics(
            cp,
            inputs=inputs,
            scenario=scenario,
            temperature_daily=temperature_daily,
            light_daily=light_daily,
            co2_daily=co2_daily,
            committed_out=committed_out,
            constraints=constraints,
            delivered_out=delivered_out,
            shortfall_out=shortfall_out,
        )
        expected_terms.append(scenario.probability * scenario_margin)
        scenario_margins.append((scenario.probability, scenario_margin))

    objective_expr = _expected_objective(
        cp, inputs, expected_terms, scenario_margins, constraints
    )
    if inputs.tie_break_weight > 0.0 and n_regimes > 0:
        # The LP is degenerate in the TIMING of light/CO2: production accumulates linearly and the
        # contract is due at the end, so only the total matters — many schedules are exactly
        # optimal and each solver picks a different vertex. This epsilon term breaks those ties
        # deterministically, preferring to apply light/CO2 EARLIEST (banking biomass sooner reduces
        # exposure to bad late-season weather). Under an affine rule it reads the
        # PROBABILITY-WEIGHTED REALIZED lever sum_s p_s u_{r,s}, not the intercept: pricing the
        # intercept would let the LP move lever mass through B against an uncentred regressor and
        # drop a_r to dodge the ramp, changing nothing real. With the zero-mean contract enforced
        # the two agree exactly (M_mean == 0); reading the realized mean makes the split
        # un-arbitrageable even if the centring were imperfect. It is a declared modelling choice,
        # and is far too small to trade against real margin.
        ramp = np.arange(n_regimes, dtype=float) / max(n_regimes, 1)
        if n_rule > 0:
            mean_regressor = _affine_regressor(
                probabilities @ np.array(disturbances), blocks, n_rule
            )
            mean_light = a_light + mean_regressor @ b_light
            mean_co2 = a_co2 + mean_regressor @ b_co2
        else:
            mean_light, mean_co2 = a_light, a_co2
        objective_expr = objective_expr - inputs.tie_break_weight * (
            ramp @ mean_light + ramp @ mean_co2
        )
    if inputs.affine_b_tie_break_weight > 0.0 and n_rule > 0:
        # Opt-in identification of B itself: among the optimal rules prefer the minimum-L1 one.
        # Off by default because it adds |B| epigraph rows per lever; the zero-cost identified
        # diagnostic is affine_lever_spread, which reads the policy rather than the basis.
        objective_expr = objective_expr - inputs.affine_b_tie_break_weight * (
            cp.norm1(b_temperature) + cp.norm1(b_light) + cp.norm1(b_co2)
        )
    objective = cp.Maximize(objective_expr)
    problem = cp.Problem(objective, constraints)
    return _Assembled(
        problem,
        a_temperature,
        a_light,
        a_co2,
        delivered_out,
        shortfall_out,
        committed_out,
        affine=(b_temperature, b_light, b_co2),
        affine_blocks=blocks,
    )


def _check_policy_matches(inputs: PlanningInputs, policy: "AffinePolicy") -> None:
    """Refuse to score a policy against an instance it was not fitted for.

    A silent shape mismatch here would report a number for the wrong problem, which is exactly
    the failure the out-of-sample arm exists to rule out.
    """

    if policy.n_regimes != inputs.n_regimes():
        raise ValueError(
            f"policy has {policy.n_regimes} regimes, instance has {inputs.n_regimes()}"
        )
    if policy.n_channels != N_DISTURBANCE_CHANNELS:
        raise ValueError(
            f"policy has {policy.n_channels} disturbance channels, this build pins "
            f"{N_DISTURBANCE_CHANNELS}"
        )
    # compare the EFFECTIVE windows, not the raw fields: any L >= n_regimes - 1 describes the
    # same unrestricted rule as None, so raw equality would refuse a policy whose packed layout
    # lines up exactly (the L=10**6 vs L=None case).
    policy_window = _effective_lookback(policy.lookback_regimes, policy.n_regimes)
    instance_window = _effective_lookback(inputs.affine_lookback_regimes, inputs.n_regimes())
    if policy_window != instance_window:
        raise ValueError(
            f"policy lookback {policy.lookback_regimes!r} (effective {policy_window!r}) != "
            f"instance affine_lookback_regimes {inputs.affine_lookback_regimes!r} (effective "
            f"{instance_window!r}); the packed rule layout would not line up"
        )
    _, n_rule = _affine_blocks(
        policy.n_regimes, policy.n_channels, policy.lookback_regimes
    )
    for name, rule in (
        ("rule_temperature_c", policy.rule_temperature_c),
        ("rule_light_w_m2", policy.rule_light_w_m2),
        ("rule_co2_ppm", policy.rule_co2_ppm),
    ):
        if len(rule) != n_rule:
            raise ValueError(
                f"policy.{name} has {len(rule)} coefficients, the block layout needs {n_rule}"
            )


def _affine_policy_from(built: "_Assembled", inputs: PlanningInputs) -> "AffinePolicy | None":
    """Read the fitted ``(a, B)`` off a solved affine assembly, or None if it did not solve."""

    if built.affine is None:
        return None
    if built.temperature.value is None:
        return None
    b_temperature, b_light, b_co2 = built.affine

    def _rule(variable):
        if variable is None or variable.value is None:
            return ()
        return tuple(float(x) for x in np.atleast_1d(variable.value))

    return AffinePolicy(
        n_regimes=inputs.n_regimes(),
        n_channels=N_DISTURBANCE_CHANNELS,
        lookback_regimes=inputs.affine_lookback_regimes,
        intercept_temperature_c=tuple(float(x) for x in built.temperature.value),
        intercept_light_w_m2=tuple(float(x) for x in built.light.value),
        intercept_co2_ppm=tuple(float(x) for x in built.co2.value),
        rule_temperature_c=_rule(b_temperature),
        rule_light_w_m2=_rule(b_light),
        rule_co2_ppm=_rule(b_co2),
    )


@dataclass(frozen=True)
class AffinePolicyEvaluation:
    """Out-of-sample score of a fitted affine rule on a fresh disturbance set.

    ``expected_margin`` is the probability-weighted margin (currency/m²) with ``(a, B)`` held
    fixed and only the recourse free — the honest measure of the rule's value. The in-sample
    optimum reported by ``solve_stochastic_plan`` is an upper bound on it.

    **Scale (review cycle 3).** The reported value carries the same ``tie_break_weight`` ramp
    term the fitting objective and ``evaluate_fixed_plan`` carry, evaluated on the
    probability-weighted *applied* levers. It is a constant here (the levers are pinned), so it
    cannot change what the LP chooses; it exists so the affine arm and the two-stage control are
    scored on **one scale**. Omitting it credited the affine arm a ramp the control was still
    debited, overstating every affine-minus-two-stage comparison — measured at 0.0058 currency/m²
    on the 112-regime study instance, which is 0.0058 of a reported +1.18 advantage but 17% of
    the ``L=1`` overfit gap the lookback is now selected on.

    Saturation diagnostics follow the repository's clipping convention: the rule's raw output is
    a real number, the actuator is not, so out-of-range levers are saturated to the physical
    bounds and the removed magnitude is **reported, never silently dropped**.
    ``clipped_*`` are probability-weighted sums over regimes of ``|u_raw − u_applied|`` in lever
    units. ``min_degree_day_slack`` is the smallest (over scenarios and delivery dates) value of
    ``cumulative_degree_days − cdd_required``: negative means the applied temperature rule misses
    a maturation deadline out of sample. It is reported rather than enforced because no recourse
    variable can repair it — an equality-infeasible LP would report ``inf`` instead of a number.
    """

    status: str
    expected_margin: float
    clipped_temperature_c: float
    clipped_light_w_m2: float
    clipped_co2_ppm: float
    min_degree_day_slack: float
    lever_spread: AffineLeverSpread
    per_scenario_delivered_kg_m2: tuple[float, ...]
    per_scenario_shortfall_kg_m2: tuple[float, ...]


def evaluate_affine_policy(
    inputs: PlanningInputs, policy: AffinePolicy
) -> AffinePolicyEvaluation:
    """Score a **fitted** affine rule on a fresh scenario/disturbance set, ``(a, B)`` held fixed.

    ``inputs`` carries the fresh ensemble: its ``scenarios`` and ``scenario_disturbances`` are the
    out-of-sample draw, and it must have ``affine_rule=True`` so the disturbance shape and the
    probability-weighted zero-mean contract are validated the same way the fitting instance was.
    The levers are computed numerically from the policy, saturated to the actuator bounds, and
    pinned as constants, so the LP has **no first-stage freedom at all** — only the recourse
    (harvest/delivery/shortfall/CVaR) is optimised. That is what makes the number a policy
    evaluation rather than a re-fit.
    """

    if not inputs.affine_rule:
        raise ValueError(
            "evaluate_affine_policy needs affine_rule=True on the evaluation instance so the "
            "fresh disturbance set is validated (shape, finiteness, probability-weighted "
            "centring) exactly as the fitting instance was"
        )
    if inputs.optimize_contract_quantity:
        raise ValueError(
            "evaluate_affine_policy is undefined with optimize_contract_quantity=True: the "
            "committed quantity is a first-stage decision an AffinePolicy does not carry, so it "
            "would be re-chosen knowing the fresh ensemble"
        )
    _check_policy_matches(inputs, policy)

    cp = require_cvxpy()
    n_days = inputs.n_days
    regime_map = _regime_map(n_days, inputs.regime_length_days)

    # lever order is pinned here and matches AffinePolicy.levers_for
    lever_names = ("temperature_c", "light_w_m2", "co2_ppm")
    clipped = dict.fromkeys(lever_names, 0.0)
    bounds = (
        (inputs.min_temperature_c, inputs.max_temperature_c),
        (0.0, inputs.max_light_w_m2),
        (0.0, inputs.max_co2_ppm),
    )
    constraints: list = []
    expected_terms = []
    scenario_margins = []
    delivered_out: list = []
    shortfall_out: list = []
    committed_out = [contract.quantity_kg_m2 for contract in inputs.contracts]
    min_slack = float("inf")
    n_regimes = inputs.n_regimes()
    # probability-weighted APPLIED levers, accumulated for the tie-break ramp below (same
    # quantity the affine fit prices: sum_s p_s u_{r,s}, here after actuator saturation)
    mean_applied_light = np.zeros(n_regimes)
    mean_applied_co2 = np.zeros(n_regimes)

    for scenario, w_s in zip(inputs.scenarios, inputs.scenario_disturbances):
        raw = policy.levers_for(np.asarray(w_s, dtype=float))
        applied = []
        for key, values, (low, high) in zip(lever_names, raw, bounds):
            saturated = np.clip(values, low, high)
            clipped[key] += scenario.probability * float(np.sum(np.abs(values - saturated)))
            applied.append(saturated)
        mean_applied_light += scenario.probability * applied[1]
        mean_applied_co2 += scenario.probability * applied[2]

        temperature_daily = cp.Constant(regime_map @ applied[0])
        light_daily = cp.Constant(regime_map @ applied[1])
        co2_daily = cp.Constant(regime_map @ applied[2])

        cumulative_dd = inputs.initial_degree_days + np.cumsum(
            (regime_map @ applied[0]) - inputs.base_temperature_c
        )
        for due_day, cdd_req in inputs.cdd_required_per_contract.items():
            min_slack = min(min_slack, float(cumulative_dd[due_day - 1] - cdd_req))

        scenario_margin = _scenario_economics(
            cp,
            inputs=inputs,
            scenario=scenario,
            temperature_daily=temperature_daily,
            light_daily=light_daily,
            co2_daily=co2_daily,
            committed_out=committed_out,
            constraints=constraints,
            delivered_out=delivered_out,
            shortfall_out=shortfall_out,
        )
        expected_terms.append(scenario.probability * scenario_margin)
        scenario_margins.append((scenario.probability, scenario_margin))

    objective_expr = _expected_objective(
        cp, inputs, expected_terms, scenario_margins, constraints
    )
    if inputs.tie_break_weight > 0.0 and n_regimes > 0:
        # The SAME ramp the fitting objective (_assemble_affine) and the two-stage control
        # (_assemble, read back by evaluate_fixed_plan) subtract, on the same quantity: the
        # probability-weighted realized lever. Here the levers are pinned constants, so this is a
        # constant offset that cannot move the argmax — its only job is to put the affine arm and
        # the two-stage control on one scale. Leaving it out credited the rule a ramp the control
        # was still debited, overstating every affine-minus-two-stage comparison by that offset.
        ramp = np.arange(n_regimes, dtype=float) / max(n_regimes, 1)
        objective_expr = objective_expr - inputs.tie_break_weight * float(
            ramp @ mean_applied_light + ramp @ mean_applied_co2
        )
    problem = cp.Problem(cp.Maximize(objective_expr), constraints)
    _solve(problem, cp)

    def _scalars(variables):
        return tuple(float(v.value) if v.value is not None else 0.0 for v in variables)

    return AffinePolicyEvaluation(
        status=problem.status,
        expected_margin=float(problem.value) if problem.value is not None else float("nan"),
        clipped_temperature_c=clipped["temperature_c"],
        clipped_light_w_m2=clipped["light_w_m2"],
        clipped_co2_ppm=clipped["co2_ppm"],
        min_degree_day_slack=min_slack if min_slack != float("inf") else float("nan"),
        lever_spread=affine_lever_spread(policy, inputs.scenario_disturbances),
        per_scenario_delivered_kg_m2=_scalars(delivered_out),
        per_scenario_shortfall_kg_m2=_scalars(shortfall_out),
    )


def _assemble(cp, scenarios, inputs: PlanningInputs, *, fixed_plan=None) -> "_Assembled":
    """Build the two-stage daily/regime LP over ``scenarios``.

    First-stage levers are always cvxpy variables; when ``fixed_plan`` is given they are pinned
    by equality constraints (so only the recourse is free) — used to evaluate a fixed plan's
    expected cost. This keeps one assembly path for every metric.

    When ``inputs.affine_rule`` is True the assembly is dispatched to ``_assemble_affine`` (the
    causal affine decision-rule branch); the two-stage path below is untouched and stays the
    byte-identical baseline.
    """

    # Dispatch on the flag alone. ``PlanningInputs.__post_init__`` already guarantees that
    # affine_rule=True carries a validated disturbance set, so an ``and ... is not None`` guard
    # here could only ever be a silent downgrade to a *different problem* — the caller asked for
    # an affine rule and would have been handed the two-stage solve without a word.
    if inputs.affine_rule:
        return _assemble_affine(cp, scenarios, inputs, fixed_plan=fixed_plan)

    n_days = inputs.n_days
    n_regimes = inputs.n_regimes()
    regime_map = _regime_map(n_days, inputs.regime_length_days)

    temperature = cp.Variable(n_regimes, name="temperature_c")
    light = cp.Variable(n_regimes, name="light_w_m2", nonneg=True)
    co2 = cp.Variable(n_regimes, name="co2_ppm", nonneg=True)

    if fixed_plan is None:
        constraints = [
            temperature >= inputs.min_temperature_c,
            temperature <= inputs.max_temperature_c,
            light <= inputs.max_light_w_m2,
            co2 <= inputs.max_co2_ppm,
        ]
    else:
        # pin the first stage to a given plan; only recourse remains free
        constraints = [
            temperature == np.asarray(fixed_plan[0], dtype=float),
            light == np.asarray(fixed_plan[1], dtype=float),
            co2 == np.asarray(fixed_plan[2], dtype=float),
        ]

    temperature_daily = regime_map @ temperature
    light_daily = regime_map @ light
    co2_daily = regime_map @ co2

    cumulative_dd = inputs.initial_degree_days + cp.cumsum(
        temperature_daily - inputs.base_temperature_c
    )
    for due_day, cdd_req in inputs.cdd_required_per_contract.items():
        constraints.append(cumulative_dd[due_day - 1] >= cdd_req)

    # First-stage commitment per contract. When optimized this is a newsvendor decision: the
    # configured quantity becomes the CAP the buyer will take and the grower chooses how much of
    # it to commit, before the weather is known (one variable shared by every scenario).
    committed_out = []
    for index, contract in enumerate(inputs.contracts):
        if not inputs.optimize_contract_quantity:
            committed_out.append(contract.quantity_kg_m2)
            continue
        q = cp.Variable(nonneg=True)
        if fixed_plan is not None and len(fixed_plan) > 3:
            # the commitment is FIRST STAGE: when evaluating a fixed plan it must be pinned too,
            # otherwise the evaluation would re-choose it knowing the ensemble (and VSS collapses)
            constraints.append(q == float(fixed_plan[3][index]))
        else:
            constraints.append(q <= contract.quantity_kg_m2)
        committed_out.append(q)

    expected_terms = []
    scenario_margins = []
    delivered_out = []
    shortfall_out = []
    for scenario in scenarios:
        scenario_margin = _scenario_economics(
            cp,
            inputs=inputs,
            scenario=scenario,
            temperature_daily=temperature_daily,
            light_daily=light_daily,
            co2_daily=co2_daily,
            committed_out=committed_out,
            constraints=constraints,
            delivered_out=delivered_out,
            shortfall_out=shortfall_out,
        )
        expected_terms.append(scenario.probability * scenario_margin)
        scenario_margins.append((scenario.probability, scenario_margin))

    objective_expr = _expected_objective(
        cp, inputs, expected_terms, scenario_margins, constraints
    )
    if inputs.tie_break_weight > 0.0 and n_regimes > 0:
        # The LP is degenerate in the TIMING of light/CO2: production accumulates linearly and the
        # contract is due at the end, so only the total matters — many schedules are exactly
        # optimal and each solver picks a different vertex. This epsilon term breaks those ties
        # deterministically, preferring to apply light/CO2 EARLIEST (banking biomass sooner reduces
        # exposure to bad late-season weather). It is a declared modelling choice, and is far too
        # small to trade against real margin.
        ramp = np.arange(n_regimes, dtype=float) / max(n_regimes, 1)
        objective_expr = objective_expr - inputs.tie_break_weight * (ramp @ light + ramp @ co2)
    objective = cp.Maximize(objective_expr)
    problem = cp.Problem(objective, constraints)
    return _Assembled(
        problem, temperature, light, co2, delivered_out, shortfall_out, committed_out
    )


def _solve(problem, cp) -> None:
    """Solve with HiGHS (LP-native and deterministic); fall back to the default if unavailable."""

    if "HIGHS" in cp.installed_solvers():
        problem.solve(solver="HIGHS")
    else:
        problem.solve()


def solve_stochastic_plan(inputs: PlanningInputs) -> PlanningResult:
    """Assemble and solve the two-stage daily/regime LP; return the committed plan."""

    cp = require_cvxpy()
    built = _assemble(cp, inputs.scenarios, inputs)
    _solve(built.problem, cp)

    def _scalars(variables):
        return tuple(float(v.value) if v.value is not None else 0.0 for v in variables)

    def _vector(variable):
        return tuple(float(x) for x in variable.value) if variable.value is not None else tuple()

    return PlanningResult(
        status=built.problem.status,
        expected_margin=float(built.problem.value)
        if built.problem.value is not None
        else float("nan"),
        temperature_c=_vector(built.temperature),
        light_w_m2=_vector(built.light),
        co2_ppm=_vector(built.co2),
        per_scenario_delivered_kg_m2=_scalars(built.delivered),
        per_scenario_shortfall_kg_m2=_scalars(built.shortfall),
        contract_quantity_kg_m2=tuple(
            float(q.value) if hasattr(q, "value") else float(q) for q in built.committed
        ),
        affine_policy=_affine_policy_from(built, inputs),
    )


@dataclass(frozen=True)
class StochasticValueMetrics:
    """Value-of-stochastic-solution diagnostics (all in currency/m², margins).

    RP  — recourse-problem value: expected margin of the stochastic plan.
    EEV — expected result of the expected-value (mean-forecast) plan.
    WS  — wait-and-see: mean of per-scenario perfect-information optima.
    VSS = RP - EEV (gain from planning stochastically vs. the mean forecast; >= 0).
    EVPI = WS - RP (value of perfect information; >= 0).
    """

    rp: float
    eev: float
    ws: float
    vss: float
    evpi: float


def _mean_scenario(scenarios) -> PlanningScenario:
    """Collapse the ensemble to one mean scenario (per-day mean weather, mean gas price)."""

    temps = np.mean([s.period_outdoor_temperature_c for s in scenarios], axis=0)
    solar = np.mean([s.period_solar_light_sum_mol_m2_day for s in scenarios], axis=0)
    gas = float(np.mean([s.gas_price_per_kwh for s in scenarios]))
    return PlanningScenario(
        period_outdoor_temperature_c=tuple(float(x) for x in temps),
        period_solar_light_sum_mol_m2_day=tuple(float(x) for x in solar),
        gas_price_per_kwh=gas,
        probability=1.0,
    )


def solve_mean_value_plan(inputs: PlanningInputs) -> tuple:
    """Solve the deterministic problem on the mean scenario.

    Returns the full first stage ``(T, light, CO2, committed_quantity)`` — the commitment is part
    of the here-and-now decision, so it must travel with the plan for the EEV evaluation to be
    honest (otherwise it would be re-chosen with knowledge of the ensemble and VSS would collapse
    to zero).
    """

    if inputs.affine_rule:
        raise ValueError(
            "solve_mean_value_plan is undefined under affine_rule=True: the mean scenario "
            "collapses the ensemble and an affine rule over a single scenario is undefined — "
            "scenario_disturbances is ensemble-shaped and a wrong-number silent read is worse "
            "than a loud refusal"
        )
    cp = require_cvxpy()
    built = _assemble(cp, (_mean_scenario(inputs.scenarios),), inputs)
    _solve(built.problem, cp)
    return (
        tuple(float(x) for x in built.temperature.value),
        tuple(float(x) for x in built.light.value),
        tuple(float(x) for x in built.co2.value),
        tuple(float(q.value) if hasattr(q, "value") else float(q) for q in built.committed),
    )


def evaluate_fixed_plan(inputs: PlanningInputs, plan: tuple) -> float:
    """Expected margin over the full ensemble with the first stage pinned to ``plan``."""

    cp = require_cvxpy()
    built = _assemble(cp, inputs.scenarios, inputs, fixed_plan=plan)
    _solve(built.problem, cp)
    return float(built.problem.value)


def wait_and_see_value(inputs: PlanningInputs) -> float:
    """Mean of per-scenario perfect-information optima (each solved with probability 1)."""

    if inputs.affine_rule:
        raise ValueError(
            "wait_and_see_value is undefined under affine_rule=True: each perfect-information "
            "solve is a single scenario and an affine rule over a collapsed scenario set is "
            "undefined — scenario_disturbances is ensemble-shaped and a wrong-number silent "
            "read is worse than a loud refusal"
        )
    cp = require_cvxpy()
    total = 0.0
    for scenario in inputs.scenarios:
        built = _assemble(cp, (replace(scenario, probability=1.0),), inputs)
        _solve(built.problem, cp)
        total += scenario.probability * float(built.problem.value)
    return total


def stochastic_value_metrics(inputs: PlanningInputs) -> StochasticValueMetrics:
    """Compute RP, EEV, WS and the derived VSS / EVPI for the planning instance."""

    if inputs.affine_rule:
        raise ValueError(
            "stochastic_value_metrics is undefined under affine_rule=True: EEV and WS solve "
            "mean/single scenarios, where an affine rule is undefined (see "
            "solve_mean_value_plan and wait_and_see_value)"
        )
    rp = solve_stochastic_plan(inputs).expected_margin
    eev = evaluate_fixed_plan(inputs, solve_mean_value_plan(inputs))
    ws = wait_and_see_value(inputs)
    return StochasticValueMetrics(rp=rp, eev=eev, ws=ws, vss=rp - eev, evpi=ws - rp)
