---
phase: 04-replay-and-project-run-wiring
reviewed: 2026-06-20T00:00:00Z
depth: deep
files_reviewed: 4
files_reviewed_list:
  - src/greenflux/analysis/greenlight_validation.py
  - src/greenflux/systems/greenhouse_unit_ode.py
  - src/greenflux/projects/builder.py
  - src/greenflux/projects/runs.py
findings:
  critical: 0
  warning: 4
  info: 3
  total: 7
status: issues_found
---

# Phase 4: Code Review Report

**Reviewed:** 2026-06-20
**Depth:** deep
**Files Reviewed:** 4 (production); test files cross-checked for coverage gaps
**Status:** issues_found

## Summary

Phase 4 wires the parity-verified nine-state IVP derivative into the two production
entry points (GreenLight replay + `project-run`), extracts a single shared CO2 dose
helper, adds a moisture-buffer (index-8) clip accumulator, threads IVP clip counts into
`numerical_diagnostics`, and adds two buffer columns to the timeseries CSV.

The core wiring is sound and well-tested for the **enabled-node, smooth-window** cases:
the shared dose helper genuinely is a single source of truth (D-01), the IVP driver is
per-interval (D-02), the index-8 clip accounting is internally consistent, and the four
bare `numerical_diagnostics` keys are always present. The `ivp_options=None` explicit
path is a clean pure-extraction refactor.

No BLOCKER-class crashes or security issues were found. However, two design-contract
divergences between the fixed-step and IVP paths weaken the parity story the milestone
is built on, and they are exactly the kind of fixed-vs-IVP drift CLAUDE.md weights most
heavily. Recommendation: **fix-first** on WR-01 and WR-02 before promotion claims; the
remainder can ship with follow-ups.

## Warnings

### WR-01: Supersaturation diagnostic on the IVP path reports the fixed-step Euler re-clip, not the IVP integration (contradicts D-05)

**File:** `src/greenflux/projects/runs.py:865` (and `:855`); source of the underlying step at `src/greenflux/projects/builder.py:289`
**Issue:** On the IVP path the other three bare keys correctly read from the IVP
accumulator via `result.diagnostics["clip_event_counts"]`
(`runs.py:838-848`), but `vapour_pressure_supersaturation_clipping_pa` is
*unconditionally* set to `supersaturation_clipping_event_count`, which is derived from
`record.step.fluxes.vapour_pressure_supersaturation_clipping_pa` (`runs.py:815-819`).
Those fluxes come from the **recomputed diagnostic `unit.step`** Euler re-evaluation
(`builder.py:289`), which applies a hard supersaturation clip over the full interval
`dt_s` (`greenhouse_unit.py:485-487`). The IVP integration itself never hard-clips
supersaturation — it uses the smooth relaxation sink (DERIV-03). So on any humid IVP
run this key reports clip events that the IVP integration never produced, conflating the
hard-clip mechanism with the smooth sink — the exact non-comparability D-05 forbids
("never repurpose the clip key to carry the sink"; the inverse failure, but same
mechanism-mismatch). D-05 explicitly states this key should be "~0 on IVP". It is not
guaranteed to be, and is sourced from the wrong (under-/over-reporting) path that D-03
told the code to avoid for the other three keys.
**Fix:** Source the supersaturation count from the IVP accumulator like the other three
keys. There is no IVP hard-supersaturation accumulator today (the sink replaces it), so
the honest IVP value is a structural zero — thread an explicit
`"supersaturation": 0` (or a real hard-clip-event count if `unpack_*` ever floors above
saturation) through `clip_event_counts` and read it here, instead of falling back to the
diagnostic-step flux:
```python
if clip_event_counts is not None:
    supersaturation_for_bare_key = int(clip_event_counts.get("supersaturation", 0))
else:
    supersaturation_for_bare_key = supersaturation_clipping_event_count
...
"vapour_pressure_supersaturation_clipping_pa": supersaturation_for_bare_key,
```
Add `"supersaturation": 0` to the `clip_event_counts` dict in `builder.py:247-252`.

### WR-02: IVP path writes populated buffer CSV columns even when a node is disabled (fixed path blanks them) — D-06 schema divergence

**File:** `src/greenflux/projects/runs.py:764-765`; root cause in `src/greenflux/systems/greenhouse_unit_ode.py:248-253, 282-283`
**Issue:** D-06 requires the buffer columns to be "blank/empty when a node is disabled,
matching the existing absent-flux pattern." The fixed path honors this: when
`thermal_mass_node_enabled` is False, `unit.step` sets
`next_thermal_mass_temperature_k = None` (`greenhouse_unit.py:382`), so the CSV writes
`""`. The IVP path does not: `pack_greenhouse_unit_climate_state` *always seeds*
the node states from the air values when unset (`ode.py:248-253`), and
`unpack_greenhouse_unit_climate_state` *always returns concrete floats*
(`ode.py:282-283`, never None). Result: an IVP run with a disabled node writes a
non-blank, physically-meaningless seeded value (air temperature / air vapour pressure)
into `thermal_mass_temperature_k` / `moisture_buffer_vapour_pressure_pa`, while the fixed
run writes blanks for the same case. The CSV schema is now solver-dependent in its
*values* — the footgun D-06 was written to prevent. This is untested: every Phase-4 test
(`_project_with_buffer_nodes`) enables both nodes, so the disabled-node divergence never
runs.
**Fix:** Gate the CSV emission on node-enabled in a solver-agnostic way, e.g. read the
enabled flags from the unit parameters in `_write_greenhouse_unit_timeseries` and emit
`""` when disabled, rather than relying on the state field being None (which only the
fixed path guarantees). Add a disabled-node IVP test asserting the columns are blank.

### WR-03: The index-8 non-negativity floor is reached inside the derivative evaluation, not only at reported points (DERIV-05 policy edge)

**File:** `src/greenflux/systems/greenhouse_unit_ode.py:283` (called from the derivative at `:768` and `:813`)
**Issue:** DERIV-05 / D-04 state the moisture-buffer floor must fire "only at reported
points — no clamp inside the derivative." But `unpack_greenhouse_unit_climate_state`
(which now floors index 8 via `max(0.0, values[8])`) is invoked inside the `derivative`
closure (`ode.py:768`, `:813`) at *every* intermediate `solve_ivp` evaluation, to build
the state passed to `input_schedule` and `greenhouse_unit_*_derivatives`. So the RHS the
integrator sees uses a floored buffer value — a C0 discontinuity at vp=0, exactly what
DERIV-03 introduced the smooth sink to avoid. This is a pre-existing pattern for indices
1-3 (vapour/co2/local_co2 were already floored in the same function before Phase 4), so
Phase 4 *extends* the latent issue to the moisture buffer rather than introducing it. It
is a WARNING not a BLOCKER because: (a) the post-hoc count is reconstructed from the
unfloored `ivp_result.states`, so the *reported* counts stay honest; (b) on calibrated
smooth windows the buffer stays positive and the floor never bites. But if a stiff
transient drives the buffer toward zero, the derivative will see a clamped value and the
step controller can stall — the precise failure DERIV-03/05 exist to prevent.
**Fix:** Use an unfloored unpack inside the derivative closures (e.g. a
`floor=False` variant or a dedicated `_unpack_for_derivative`) and keep the floored
`max(0.0, …)` only in the output-point unpack used to build `states`/samples. This makes
the "floor only at reported points" guarantee real for all four floored indices, not
just nominal on smooth windows.

### WR-04: The "byte-for-byte" determinism test only asserts `assertAlmostEqual`

**File:** `tests/test_greenlight_validation.py:584-594` (verifying `greenlight_validation.py:601-667`)
**Issue:** `test_ivp_options_none_is_byte_for_byte_explicit_path` claims byte-for-byte
parity with the explicit dataset generator (a hard milestone constraint:
"explicit fixed-step path must remain deterministic/byte-identical when
`ivp_options=None`") but verifies with `assertAlmostEqual` (~7 decimal places). The
`_interval_inputs` extraction *should* be exactly equal, but the test cannot catch a
sub-1e-7 drift if the refactor ever introduces one (e.g. a reordered float op). For a
determinism guarantee the assertion should be exact.
**Fix:** Use `assertEqual` on the sample floats (or compare full repr/serialized state)
so the test actually enforces the byte-identity it documents.

## Info

### IN-01: IVP moisture-buffer clip surfaces only an event count, no magnitude (asymmetric with fixed-path vapour/co2 diagnostics)

**File:** `src/greenflux/projects/runs.py:867`, `src/greenflux/systems/greenhouse_unit_ode.py:730-749`
**Issue:** The fixed-path vapour/co2 clips surface `event_count`, `total_pa`/`mg_m3`,
and `max_pa`/`mg_m3`. The new `moisture_buffer_clipping_pa` surfaces only an integer
event count — no clipped-magnitude total or max. This is consistent with WIRE-04's
"event counts" contract and is acceptable, but the asymmetry means a non-zero
moisture-buffer clip count gives no magnitude to gauge severity.
**Fix:** Optionally accumulate the clipped magnitude (sum of `-min(0, raw_states[8])`) as
`moisture_buffer_clipping_total_pa` alongside the count for parity with the other nodes.

### IN-02: `_interval_inputs` ignores its `time_s` parameter

**File:** `src/greenflux/analysis/greenlight_validation.py:601`
**Issue:** The closure takes `time_s` (required by the `input_schedule` signature) but
never uses it — `_inputs_from_record` is time-independent within the interval (forcing is
piecewise-constant by design). Harmless, but a reader may expect time-varying forcing.
**Fix:** Add a one-line comment that `time_s` is intentionally unused (forcing is constant
per interval), or name it `_time_s` to signal intent.

### IN-03: IVP sample fluxes come from a single diagnostic Euler step from `prev_state`, while the reported state is the IVP endpoint

**File:** `src/greenflux/analysis/greenlight_validation.py:651-654` (mirrors `builder.py:288-289`)
**Issue:** In the IVP branch, the sample's `state` is `ivp.final_state` but
`step.fluxes` are recomputed by one `unit.step(prev_state, …, dt_s=dt_s)` Euler
re-evaluation. The reported fluxes are therefore not the integral-consistent fluxes of
the adaptive solve; they are a start-of-interval Euler snapshot. This is the documented
builder pattern and is fine for metrics-format parity (SC-1), but any downstream consumer
reading per-sample fluxes on the IVP path should know they are diagnostic, not the
integrated flux. Worth a comment cross-reference so it is not mistaken for the true IVP
flux during the Phase-5 accuracy audit.
**Fix:** Add a comment noting the flux is a diagnostic start-of-interval Euler snapshot,
not the adaptive integral (already partially noted at line 651-652; extend to the sample
site).

---

## Narrative Findings (AI reviewer)

All findings above are narrative (no structural pre-pass was supplied). Counts:
**0 Critical / 4 Warning / 3 Info.**

Two findings (WR-01, WR-02) are fixed-step-vs-IVP divergences in the diagnostics/CSV
contract — the parity dimension CLAUDE.md weights heavily — and should be fixed before
any promotion or accuracy claims (Phase 5). WR-03 is a latent parity/step-controller risk
that is nominal on smooth windows but violates the literal DERIV-05 "no clamp inside the
derivative" policy. The remaining items are robustness/clarity follow-ups.

**Overall recommendation: fix-first (WR-01, WR-02), then ship.** The physics wiring is
correct on the tested enabled-node smooth-window path; the gaps are in disabled-node and
humid-window diagnostic honesty, which are exactly the cases that feed Phase-5's
accuracy audit.

---

_Reviewed: 2026-06-20_
_Reviewer: Claude (gsd-code-reviewer)_
_Depth: deep_
