"""Graph-based causal effect estimation over a GreenFlux causal frame, through DoWhy.

The causal schema (``causal_schema``) declares what role each exported variable plays and
deliberately declares no edges. This module is where edges live, because an effect estimate is
only as good as the graph that licenses it, and the graph belongs beside the estimate it defends.

Every estimate walks DoWhy's four steps and keeps what each one produced:

1. **model** -- the question's variable-level DAG, stated as data (``CausalQuestion.edges``);
2. **identify** -- the adjustment set the graph implies, reported rather than assumed;
3. **estimate** -- the effect under that adjustment;
4. **refute** -- the estimate re-run against deliberately broken versions of the data: a permuted
   placebo treatment, an added random common cause, random subsets. A refutation that moves the
   estimate significantly is a failed check, and ``CausalEffectEstimate.robust`` says whether any
   did.

Two things the frame knows and DoWhy does not are carried through:

* **roles** -- a question whose treatment the frame declares an outcome is rejected, not estimated;
* **field observability** -- every node a real greenhouse cannot measure is listed on the result,
  because an estimate that relies on one is a statement about the simulation, not about field data.

Two degenerate designs are caught before anything is estimated, because both let a regression
return a confident number that means nothing:

* **a variable that never varies** cannot confound anything in the sample -- adjusting for a
  constant is the same as not adjusting -- so it is set aside and recorded rather than left to make
  the design rank-deficient;
* **a treatment with no variation of its own** once the adjustment set is accounted for cannot have
  its effect separated from theirs, and is refused. In closed-loop simulation this is the normal
  case, not an edge case: a deterministic controller's command is a function of what it reads, so
  the effect of that command is identifiable only from exogenous variation -- noise on the control
  sensor, a dithered command, a designed intervention.

A graph is an assumption, and nothing here tests that its edges are right: refutations test that
the estimate is stable GIVEN the graph. DoWhy is imported only when an effect is estimated (extra:
``greenflux[causal]``), so the core package never depends on it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from greenflux.analysis._optional import require_dowhy

#: Refutations run by default. DoWhy flags ``is_statistically_significant`` when a refutation MOVES
#: the estimate, and for all three that is a failed check.
DEFAULT_REFUTERS = ("placebo_treatment_refuter", "random_common_cause", "data_subset_refuter")

#: Below this fraction of its own spread left unexplained by the adjustment set, the treatment is
#: judged to have no variation of its own. The failure it guards against is exact -- a saturated
#: controller whose command is a linear function of a confounder leaves ~1e-10 -- so the threshold
#: sits far from any design with genuine exogenous variation.
MIN_INDEPENDENT_TREATMENT_VARIATION = 1e-3

_REFUTER_OPTIONS: dict[str, dict[str, Any]] = {
    "placebo_treatment_refuter": {"placebo_type": "permute"},
    "random_common_cause": {},
    "data_subset_refuter": {"subset_fraction": 0.8},
}


def _independent_variation(data: Any, treatment: str, adjustment: tuple[str, ...]) -> float:
    """Share of the treatment's spread a linear fit on the adjustment set leaves unexplained.

    1 means the treatment varies entirely on its own; 0 means the adjustment set determines it.
    Linear, because the default estimator is linear -- so a treatment that is a NONLINEAR function
    of its adjusters passes this check while still lacking variation of its own. That case is not
    detected here.
    """

    values = data[treatment].to_numpy(dtype=float)
    spread = float(np.std(values))
    if spread == 0.0:
        return 0.0
    if not adjustment:
        return 1.0
    design = np.column_stack([np.ones(len(values)), data[list(adjustment)].to_numpy(dtype=float)])
    coefficients, *_ = np.linalg.lstsq(design, values, rcond=None)
    return float(np.std(values - design @ coefficients)) / spread


def _require_acyclic(name: str, edges: tuple[tuple[str, str], ...]) -> None:
    children: dict[str, list[str]] = {}
    for source, target in edges:
        children.setdefault(source, []).append(target)
    visiting: set[str] = set()
    done: set[str] = set()

    def visit(node: str) -> None:
        if node in done:
            return
        if node in visiting:
            raise ValueError(f"'{name}': the graph has a cycle through '{node}'")
        visiting.add(node)
        for child in children.get(node, ()):
            visit(child)
        visiting.discard(node)
        done.add(node)

    for node in list(children):
        visit(node)


@dataclass(frozen=True, kw_only=True)
class CausalQuestion:
    """One effect to estimate, and the variable-level graph that licenses estimating it."""

    name: str
    treatment: str
    outcome: str
    edges: tuple[tuple[str, str], ...]
    description: str = ""

    def nodes(self) -> tuple[str, ...]:
        ordered: dict[str, None] = {}
        for source, target in self.edges:
            ordered.setdefault(source)
            ordered.setdefault(target)
        return tuple(ordered)

    def validate(self) -> None:
        if not self.name:
            raise ValueError("a causal question needs a name")
        if self.treatment == self.outcome:
            raise ValueError(f"'{self.name}': treatment and outcome must differ")
        if not self.edges:
            raise ValueError(f"'{self.name}': a causal question needs a graph")
        for edge in self.edges:
            if len(edge) != 2 or edge[0] == edge[1]:
                raise ValueError(f"'{self.name}': invalid edge {edge!r}")
        nodes = set(self.nodes())
        for role, variable in (("treatment", self.treatment), ("outcome", self.outcome)):
            if variable not in nodes:
                raise ValueError(f"'{self.name}': the {role} '{variable}' is not in the graph")
        _require_acyclic(self.name, self.edges)


@dataclass(frozen=True)
class RefutationResult:
    """One refutation: the check run, what it did to the effect, and whether it moved it."""

    method: str
    new_effect: float
    p_value: float | None
    moved_the_estimate: bool | None

    @property
    def passed(self) -> bool | None:
        """``None`` when the refuter reported no significance test -- untested is not passed."""

        return None if self.moved_the_estimate is None else not self.moved_the_estimate


@dataclass(frozen=True)
class CausalEffectEstimate:
    """An effect estimate together with every assumption and check that stands behind it."""

    question: str
    treatment: str
    outcome: str
    method: str
    value: float
    adjustment_set: tuple[str, ...]
    unobservable_in_field: tuple[str, ...]
    n_rows: int
    n_rows_dropped: int
    constant_nodes: tuple[str, ...]
    treatment_independent_variation: float
    refutations: tuple[RefutationResult, ...]
    estimand: str

    @property
    def robust(self) -> bool:
        """True only if every refutation ran a significance test and none moved the estimate.

        Robust is not correct. Refutations test that the estimate is stable GIVEN the graph, so they
        cannot see an estimate that is stably wrong -- and a closed loop without exogenous variation
        produces exactly that: every refutation passes at half the true effect (see
        ``tests/test_causal_effects.py``).
        """

        return bool(self.refutations) and all(r.passed is True for r in self.refutations)


#: The effect of CO2 dosing on enclosure CO2. Each edge is a physical claim, stated where it is made.
CO2_DOSING_QUESTION = CausalQuestion(
    name="co2_dosing_on_co2",
    treatment="co2_injection_mg_m2_s",
    outcome="co2_mg_m3",
    edges=(
        # the dosing controller acts on the CO2 it last read, and that CO2 carries into the next state
        ("previous_co2_mg_m3", "co2_injection_mg_m2_s"),
        ("previous_co2_mg_m3", "co2_mg_m3"),
        # open vents cut the dose (the actuator's ventilation reduction) and exchange air with outside
        ("roof_opening", "co2_injection_mg_m2_s"),
        ("roof_opening", "co2_mg_m3"),
        ("outside_co2_mg_m3", "co2_mg_m3"),
        # light drives crop uptake, which draws the enclosure down
        ("global_radiation_w_m2", "co2_mg_m3"),
        # day/night dosing schedules follow the clock, and so does the sun
        ("time_of_day_h", "co2_injection_mg_m2_s"),
        ("time_of_day_h", "global_radiation_w_m2"),
        # the effect being estimated
        ("co2_injection_mg_m2_s", "co2_mg_m3"),
    ),
    description=(
        "Effect of the CO2 dose on enclosure CO2, adjusting for what the dosing controller reacts to "
        "(the previous CO2, vent opening, the clock) and what drives CO2 without being dosed."
    ),
)


def estimate_effect(
    frame: Any,
    question: CausalQuestion,
    *,
    method: str = "backdoor.linear_regression",
    refuters: tuple[str, ...] = DEFAULT_REFUTERS,
    num_simulations: int = 50,
    random_seed: int = 0,
) -> CausalEffectEstimate:
    """Model, identify, estimate and refute ``question`` on ``frame`` (a ``causal_frame``).

    Rows missing any graph variable are dropped and counted -- a frame's first row has no
    ``previous_*`` value and a forward run has no fluxes -- rather than imputed. Variables that never
    vary are set aside and listed in ``constant_nodes``; a constant treatment or outcome, or a
    treatment with no variation of its own given the adjustment set, raises ``ValueError``.
    """

    question.validate()
    nodes = question.nodes()
    missing = [node for node in nodes if node not in frame.columns]
    if missing:
        raise ValueError(f"'{question.name}': the frame has no column for {missing}")
    roles = frame.attrs.get("causal_roles", {})
    for role, variable in (("treatment", question.treatment), ("outcome", question.outcome)):
        declared = roles.get(variable)
        if declared is not None and declared != role:
            raise ValueError(
                f"'{question.name}': the frame declares '{variable}' a {declared}, not a {role}"
            )
    unknown = sorted(set(refuters) - set(_REFUTER_OPTIONS))
    if unknown:
        raise ValueError(f"'{question.name}': unknown refuters {unknown}")

    dowhy = require_dowhy()
    import networkx as nx  # a DoWhy dependency, so present whenever DoWhy is

    data = frame.loc[:, list(nodes)].dropna()
    if len(data) < 3:
        raise ValueError(f"'{question.name}': fewer than three complete rows to estimate from")

    constant = tuple(node for node in nodes if data[node].nunique(dropna=True) <= 1)
    for role, variable in (("treatment", question.treatment), ("outcome", question.outcome)):
        if variable in constant:
            raise ValueError(f"'{question.name}': the {role} '{variable}' never varies in this data")
    edges = tuple(
        edge for edge in question.edges if edge[0] not in constant and edge[1] not in constant
    )
    kept = [node for node in nodes if any(node in edge for edge in edges)]
    if question.treatment not in kept or question.outcome not in kept:
        raise ValueError(
            f"'{question.name}': setting aside the constant variables {list(constant)} disconnects "
            "the treatment or the outcome"
        )
    data = data.loc[:, kept]

    model = dowhy.CausalModel(
        data=data,
        treatment=question.treatment,
        outcome=question.outcome,
        graph=nx.DiGraph(list(edges)),
    )
    estimand = model.identify_effect(proceed_when_unidentifiable=False)
    adjustment = tuple(estimand.get_backdoor_variables() or ())
    independent = _independent_variation(data, question.treatment, adjustment)
    if independent < MIN_INDEPENDENT_TREATMENT_VARIATION:
        raise ValueError(
            f"'{question.name}': '{question.treatment}' has no variation of its own once "
            f"{list(adjustment)} are accounted for (unexplained share {independent:.2e}), so this "
            "data cannot separate its effect from theirs. In closed-loop simulation a deterministic "
            "controller makes this the normal case: its command is a function of what it reads. "
            "Estimating the effect needs exogenous variation -- noise on the control sensor, a "
            "dithered command, or a designed intervention."
        )
    estimate = model.estimate_effect(estimand, method_name=method)

    refutations = []
    for refuter in refuters:
        result = model.refute_estimate(
            estimand,
            estimate,
            method_name=refuter,
            random_seed=random_seed,
            num_simulations=num_simulations,
            **_REFUTER_OPTIONS[refuter],
        )
        verdict = getattr(result, "refutation_result", None) or {}
        p_value = verdict.get("p_value")
        significant = verdict.get("is_statistically_significant")
        refutations.append(
            RefutationResult(
                method=refuter,
                new_effect=float(result.new_effect),
                p_value=None if p_value is None else float(p_value),
                moved_the_estimate=None if significant is None else bool(significant),
            )
        )

    observable = frame.attrs.get("observable_in_field", {})
    return CausalEffectEstimate(
        question=question.name,
        treatment=question.treatment,
        outcome=question.outcome,
        method=method,
        value=float(estimate.value),
        adjustment_set=adjustment,
        unobservable_in_field=tuple(node for node in kept if observable.get(node) is False),
        n_rows=len(data),
        n_rows_dropped=len(frame) - len(data),
        constant_nodes=constant,
        treatment_independent_variation=independent,
        refutations=tuple(refutations),
        estimand=str(estimand),
    )
