# Phase 1: Solver API Foundation - Discussion Log

> **Audit trail only.** Do not use as input to planning, research, or execution agents.
> Decisions are captured in CONTEXT.md — this log preserves the alternatives considered.

**Date:** 2026-06-15
**Phase:** 1-Solver API Foundation
**Areas discussed:** atol field shape, atol length validation, guard timing, breaking IVP project-run

---

## atol field shape

| Option | Description | Selected |
|--------|-------------|----------|
| Broaden field in place | Change `absolute_tolerance: float` → `float \| NDArray`, normalize to np.asarray, element-wise __post_init__ validation. Scalar callers unchanged. | ✓ |
| Add separate vector field | Keep scalar field, add `absolute_tolerance_vector: NDArray \| None`. Two fields, same meaning. | |
| Let researcher recommend | Defer shape to research/planning. | |

**User's choice:** Broaden field in place
**Notes:** Fewest moving parts; scalar back-compat is the hard constraint.

---

## atol length validation

| Option | Description | Selected |
|--------|-------------|----------|
| Validate at simulate_ivp call site | Assert `len(atol) == y0.size` where y0 is known; clear ValueError on mismatch. | ✓ |
| No length check (defer to scipy) | Pass through; let solve_ivp error on shape mismatch. | |
| Let researcher recommend | Defer to research/planning. | |

**User's choice:** Validate at simulate_ivp call site
**Notes:** Catches the off-by-one when the vector goes 7→9 states in Phase 2.

---

## Guard timing

| Option | Description | Selected |
|--------|-------------|----------|
| Fail-fast before integration | Raise at IVP setup / derivative-context build, before solve_ivp runs. One clean error, no partial run. | ✓ |
| Raise inside the derivative | Raise on first derivative evaluation; surfaces mid-integration wrapped by solve_ivp. | |
| Let researcher recommend | Defer placement to research/planning. | |

**User's choice:** Fail-fast before integration
**Notes:** Checks thermal_mass_node_enabled / moisture_buffer_node_enabled on params.

---

## Breaking IVP project-run

| Option | Description | Selected |
|--------|-------------|----------|
| Yes — loud is correct, fix in Phase 2 | IVP-with-nodes is silently wrong today; raising until Phase 2 lands physics is right. Message points to --solver fixed. | ✓ |
| No — needs a softer path | Interim warn-and-drop opt-in so IVP project-run still runs in Phase 1. | |

**User's choice:** Yes — loud is correct, fix in Phase 2
**Notes:** Accepted that `project-run --solver ivp` on node-enabled project.json files will now raise.

## Claude's Discretion

- Exact guard message wording (must be actionable per D-06).
- Exact function/location for the fail-fast guard (single build-time entry shared by replay + project-run).
- Test structure for the per-node `NotImplementedError` assertions.

## Deferred Ideas

- Node physics in the derivative (nine-state vector, smooth saturation sink, clip accumulator) → Phase 2.
- Softer warn-and-drop IVP-run path → rejected for Phase 1; made moot by Phase 2.
