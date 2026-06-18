---
phase: 02-nine-state-derivative-extension
reviewed: 2026-06-18T15:53:45Z
depth: deep
files_reviewed: 6
files_reviewed_list:
  - src/greenflux/equations/fluid_heat_transfer.py
  - src/greenflux/equations/psychrometrics.py
  - src/greenflux/systems/greenhouse_unit.py
  - src/greenflux/systems/greenhouse_unit_ode.py
  - tests/test_equations_shared_primitives.py
  - tests/test_greenhouse_unit_ode.py
findings:
  critical: 0
  warning: 2
  info: 3
  total: 5
status: issues_found
---

# Phase 2: Code Review Report

**Reviewed:** 2026-06-18T15:53:45Z
**Depth:** deep (cross-file: explicit `.step` vs IVP derivative parity)
**Files Reviewed:** 6
**Status:** issues_found (advisory / non-blocking)

## Summary

Phase 2 extends the SciPy adaptive IVP climate derivative from 7 to 9 states
(thermal-mass node + moisture-buffer node), introduces two shared scalar
primitives (`linear_exchange`, `saturation_relaxation_flux`), routes the
explicit path through `linear_exchange`, adds per-state clip-event counts to the
IVP result dataclasses, and removes the `_reject_unsupported_ivp_nodes`
NotImplementedError guard.

Numeric correctness is solid. I traced every new derivative term against the
explicit `GreenhouseUnit.step` and confirm sign and capacity-division parity:

- Thermal mass: explicit `next = T + dt*(net/C)`; IVP `T_s = net/C` with
  `net = -mass_air_heat + solar_fraction*floor_global` — identical.
- Moisture buffer: explicit `next = mb - dt*(flux/C)`; IVP `mb_s = -flux/C` —
  identical.
- Air-side aggregation: both add `+ thermal_mass_air_heat_w_m2` to `sensible_w`
  and `+ moisture_buffer_air_flux_kg_m2_s` to `vapour_net`; both divide
  air sensible by `air.heat_capacity_j_k` (the explicit path via
  `air.temperature_derivative`, which is exactly `power/heat_capacity_j_k`).
- Disabled-node fallbacks zero both flux terms in both paths.
- Both paths source `saturated_vapour_pressure` from the same psychrometric
  function (the explicit path evaluates it at the post-step air temperature;
  the IVP necessarily at the current state — a legitimate explicit-Euler vs
  derivative difference, not a divergence).
- pack/unpack ordering for the new indices 7/8 is consistent; the crop-block
  offset is computed from `len(GREENHOUSE_UNIT_CLIMATE_STATE_NAMES)`, so the
  7->9 extension shifts the crop block correctly with no off-by-one.
- `_climate_clip_event_counts` indexes rows 1/2/3 (vapour/co2/local_co2), which
  match the `unpack_*` floor indices for BOTH the 9-row climate vector and the
  full-state vector (climate is the leading block), and `ScipyIVPResult.states`
  is `result.y` shaped `(n_states, n_points)` so the row indexing is correct.

Full suite green: 441 passed, 1 skipped.

No security findings (offline numeric simulator; no network/auth/untrusted
input surface).

## Narrative Findings (AI reviewer)

## Warnings

### WR-01: Dead import `GreenhouseUnitParameters` left behind by guard removal

**File:** `src/greenflux/systems/greenhouse_unit_ode.py:28`
**Issue:** Removing `_reject_unsupported_ivp_nodes` deleted the only consumer of
the `GreenhouseUnitParameters` symbol (it was the guard's parameter type hint).
The import is now unused. `ruff check` flags it as F401, and CLAUDE.md states
F-rules (unused imports) are enforced — so this is a convention violation
introduced by this phase, not pre-existing.
```
$ ruff check src/greenflux/systems/greenhouse_unit_ode.py
F401 `greenflux.systems.greenhouse_unit.GreenhouseUnitParameters` imported but unused --> :28:5
```
**Fix:** Drop the line from the `from greenflux.systems.greenhouse_unit import (...)`
block:
```python
from greenflux.systems.greenhouse_unit import (
    GreenhouseUnit,
    GreenhouseUnitInputs,
    GreenhouseUnitState,   # GreenhouseUnitParameters removed
    solve_canopy_equilibrium,
    ...
)
```

### WR-02: `tau_sat_s` has no positivity precondition guard; `<= 0` divides by zero / inverts the sink

**File:** `src/greenflux/equations/psychrometrics.py:34` (consumer), `src/greenflux/systems/greenhouse_unit.py:132` (parameter)
**Issue:** `saturation_relaxation_flux` computes
`max(0.0, (vp - svp) / tau_sat_s)` with no guard on `tau_sat_s`. The field is a
calibratable parameter (the comment explicitly notes Phase 5 Optuna will tune it
and it may differ HPS vs LED). A sampler or a hand-edited project that produces
`tau_sat_s == 0.0` yields a `ZeroDivisionError` (Python float division) or, if a
negative value reaches it, the `max(0.0, ...)` flips meaning: a negative `tau`
turns the positive supersaturation excess into a negative argument, the `max`
floors it to 0, so above saturation the sink silently does nothing — the IVP
would no longer cap RH at 100% with no error raised. This is the exact class of
"silent wrong physics" the removed SOLV-02 guard was protecting against, now
reachable through calibration rather than node flags. CLAUDE.md's error-handling
convention validates physical preconditions at the top of functions
(`dt_s <= 0` raises `ValueError`); `tau_sat_s` is analogous (a time constant
must be strictly positive).
**Fix:** Add a precondition where the parameter is constructed/validated (e.g. a
`GreenhouseUnitParameters` validation or a guard in the derivative before the
call), raising `ValueError` for `tau_sat_s <= 0`:
```python
if p.tau_sat_s <= 0.0:
    raise ValueError(f"tau_sat_s must be > 0, got {p.tau_sat_s}")
```
Keeping the primitive itself pure is fine; validate at the dataclass/assembly
boundary consistent with the repo's existing guard pattern.

## Info

### IN-01: Smooth IVP sink and explicit hard-min are intentionally different above saturation — parity test only exercises the sub-saturation regime

**File:** `src/greenflux/systems/greenhouse_unit_ode.py:573-575`, `tests/test_greenhouse_unit_ode.py:105`
**Issue:** Above saturation the explicit path applies a hard
`min(vp, svp)` (instant clamp) while the IVP relaxes at rate
`(vp - svp)/tau_sat_s`. This is documented and deliberate (DERIV-03, smoothness
for the adaptive controller), not a defect. However the finite-difference parity
test (`test_full_state_derivatives_match_short_fixed_step_increment`) runs at
`vapour_pressure_pa=1800` against `svp(20degC) ~= 2335 Pa`, so it stays strictly
below saturation where both paths agree exactly. The supersaturation regime —
where the two paths legitimately diverge — is therefore covered only by the
sink-isolation tests, not by an explicit-vs-IVP integrated comparison.
**Fix:** No code change. Consider a note in the parity test (or a Phase-3/4
integrated parity window) documenting that above-saturation behaviour is
expected to differ between paths and is validated separately.

### IN-02: Clip-event counts default to `0` and are populated only at output points

**File:** `src/greenflux/systems/greenhouse_unit_ode.py:84-89, 121-124, 725-741`
**Issue:** The counts are derived from `ivp_result.states` (the reported
`t_eval` columns), so they count negativity at output points only, not at every
internal adaptive step the solver took and discarded. The docstring
("how many reported output points the floor fired on") is accurate, but a
consumer in Phase 4 (WIRE-04) could misread the count as a measure of total
clipping pressure during integration. This is a known/intentional design
(keeping `unpack_*` pure, no in-derivative state), just worth flagging for the
downstream consumer.
**Fix:** No change required; ensure the WIRE-04 consumer documentation repeats
"output-point counts, not internal-step counts."

### IN-03: New `linear_exchange` callsites are long single-line statements

**File:** `src/greenflux/systems/greenhouse_unit_ode.py:491, 571`, `src/greenflux/systems/greenhouse_unit.py:371, 455`
**Issue:** The `linear_exchange(coefficient=..., driver=..., local=...)` calls
are packed onto single ~110-char lines. CLAUDE.md explicitly permits long
single-line statements when readable, so this is not a violation — noted only
because the surrounding code wraps similar multi-arg calls. The keyword-only
signature keeps them readable.
**Fix:** Optional: wrap for consistency with neighbouring multi-line kw-only
calls. No correctness impact.

---

_Reviewed: 2026-06-18T15:53:45Z_
_Reviewer: Claude (gsd-code-reviewer)_
_Depth: deep_
