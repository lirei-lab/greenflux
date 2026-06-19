# Phase 3: Parity Harness - Context

**Gathered:** 2026-06-19
**Status:** Ready for planning

<domain>
## Phase Boundary

Build the **automated parity test suite** that proves the nine-state IVP derivative
(shipped in Phase 2) is physically correct by agreeing with a **fine-step explicit
gold standard** on smooth windows. This is the **hard correctness gate** for the whole
milestone — Phases 4 (wiring) and 5 (recalibration/promotion) may not begin until it is
green, and it must stay green thereafter.

Deliverables (PAR-01…PAR-04):

1. **24 h parity test** — IVP (`rtol=1e-8, atol=1e-10`) vs fine-step explicit
   (`integration_substeps=300`) within per-state tolerances: air T ≤ 0.05 K, vapour
   pressure ≤ 5 Pa, CO2 ≤ 5 mg/m³, thermal-mass T ≤ 0.1 K, moisture-buffer VP ≤ 5 Pa.
2. **72 h multi-day parity test** — same comparison, tolerances relaxed ×3, to catch slow
   derivative drift the 24 h window misses.
3. **Clip/conservation zero-count assertion** — clip and conservation counts must be zero
   on **both** paths for both smooth windows; a non-zero count fails the test.
4. **Saturation-sink audit (PAR-04)** — on a high-humidity stress window: RH never
   materially exceeds 100%, and total excess vapour removed by the smooth relaxation sink
   matches the explicit path's supersaturation clip integral within 5%.

**This is verification, not wiring.** The IVP path is deliberately **not** routed through
`simulate_greenlight_open_loop` here — that is Phase 4 (WIRE-01). The harness drives both
paths directly. No accuracy or default-promotion claims belong in this phase.

</domain>

<decisions>
## Implementation Decisions

The ROADMAP success criteria already **lock** the numbers (tolerances, `rtol=1e-8/atol=1e-10`,
gold standard `integration_substeps=300`, 24 h + 72 h windows, zero-clip requirement, 5% sink
audit). The discussion captured **how the harness is constructed** — these are not re-litigations
of the locked SCs.

### Forcing source & sharing (the architectural spine — discussed in depth)

- **D-01: Real Bleiswijk measured forcing, not synthetic.** The smooth 24 h/72 h parity
  windows are sliced from the **actual GreenLight measured records** (per-interval weather,
  actuator positions, etc.), so parity holds on the canonical validation forcing rather than
  an analytic stand-in. Window-finding uses the existing clipping/stress tooling (see
  `code_context`).

- **D-02: One shared forcing closure feeds BOTH paths.** Build a single per-interval
  forcing/input closure from the record slice and feed the **identical** closure to the
  explicit fine-step gold standard AND the IVP derivative. This guarantees bit-identical
  forcing on both sides — eliminating the "did the two paths see different inputs?" failure
  mode that would make a parity test meaningless. A parity test is only valid if forcing is
  shared, not independently reconstructed.

- **D-03: New harness helper — do NOT modify `simulate_greenlight_open_loop`.** The shared
  closure and the dual-path driver live in a **new harness module/helper** (test-scoped or a
  small `analysis`-level helper). `simulate_greenlight_open_loop` is left untouched so no
  Phase 4 (WIRE-01) work leaks into the Phase 3 gate. Rejected alternative: pulling
  `_inputs_from_record` into a shared production helper now (cleaner long-term but pulls WIRE-01
  forward into the gate). Rejected alternative: reuse the replay verbatim for the gold standard
  while building a separate IVP closure (two forcing code paths → forcing-match risk).

- **D-04: Gold-standard semantics match SC-1.** The shared closure **holds forcing constant
  over each record interval** (matching the replay's substep behaviour — forcing fixed per
  interval, only state-driven flows re-evaluate per sub-step), and the explicit side sub-steps
  **state** at `sub_dt = dt / 300`. This makes the harness's explicit gold standard equivalent
  to the replay's `integration_substeps=300`, keeping it consistent with SC-1 even though it
  does not call `simulate_greenlight_open_loop`. (See `greenlight_validation.py:551-559` for the
  substep semantics being mirrored.)

### Dataset coverage

- **D-05: Both HPS and LED Bleiswijk.** Run the 24 h + 72 h windows on **both** installations
  (4 parity runs total) for the hard gate. The derivative code is shared across installations;
  only calibration parameters differ — and different parameter regimes can have different
  stiffness, so both are exercised. Higher test cost is accepted for gate confidence (see the
  deferred test-cost decision below).

### Window selection & freezing

- **D-06: Pinned start times + runtime smoothness guard.** Discover the smooth, non-clipping
  windows **offline** via `diagnose_project_clipping_stress.py` / `select_high_humidity_windows`,
  then **hardcode** the window start/duration per installation in the test with a provenance
  comment documenting how each was found. Additionally **assert at runtime** that each pinned
  window is still non-clipping, so silent dataset/calibration drift fails loudly rather than
  quietly invalidating the gold standard. (SC-3's zero-clip-count assertion partially doubles as
  this guard, but the smoothness guard is explicit at window-selection time.) Rejected: pinned
  only (silent-drift risk); runtime auto-select (non-reproducible failures, runtime cost).

### Claude's Discretion (surfaced as gray areas, user deferred to researcher/planner defaults)

These were presented but **not deep-dived** — the user chose to leave them to sensible defaults.
The planner/researcher should resolve them with rationale; recommended starting positions:

- **Gold-standard convergence proof:** Consider adding a lightweight substep-refinement check
  (e.g. confirm 150 vs 300 vs 600 substeps agree to well within the per-state tolerances) so the
  `integration_substeps=300` reference is *provably* converged before the suite gates on it —
  rather than trusting 300 on faith. Cheap insurance for a hard gate; recommended but not mandated.
- **Test cost & determinism:** 72 h × 300 substeps × (HPS + LED) is the expensive part. Decide
  between a frozen golden-trajectory fixture (fast, deterministic, staleness risk) vs a live
  double-run (always faithful, slower), and whether the heavy windows sit in the default `pytest`
  suite or behind a slow/opt-in marker. Recommended: keep at least the 24 h windows in the default
  suite; if cost demands it, gate the 72 h windows behind a marker — but document the trade so the
  gate is never silently skipped.
- **PAR-04 audit form:** Decide whether the saturation-sink audit is a hard `pytest` assertion or
  a diagnostic example script, and define the exact metric for "sink-removed vapour vs explicit
  supersaturation clip integral within 5%" (time-integral of the smooth relaxation sink flux vs the
  explicit path's accumulated `vapour_pressure_supersaturation_clipping_pa`). Recommended: a hard
  pytest assertion so the 5% bound actually gates.

</decisions>

<canonical_refs>
## Canonical References

**Downstream agents MUST read these before planning or implementing.**

### Requirements & roadmap
- `.planning/ROADMAP.md` §"Phase 3: Parity Harness" — goal + 4 success criteria (the locked
  tolerances, `rtol=1e-8/atol=1e-10`, `integration_substeps=300`, 24 h/72 h, zero-clip, 5% audit).
- `.planning/REQUIREMENTS.md` — PAR-01…PAR-04 (Parity Verification section); Out-of-Scope table
  (no hard cap inside the derivative; CO2 dosing stays a setpoint controller, not a constant rate).
- `.planning/PROJECT.md` — Core Value ("parity-verified physics — if that one thing fails, the
  milestone has no value"); Constraints (correctness bar: parity test before any accuracy claim).

### Code the harness drives / mirrors
- `src/greenflux/simulators/scipy.py` — `simulate_ivp` (line 111) + `ScipyIVPOptions`; the IVP
  entry the harness calls. Note the per-state `atol` vector validation (must match the 9-state size).
- `src/greenflux/systems/greenhouse_unit_ode.py` — the nine-state derivative (Phase 2 output);
  `pack_*`/`unpack_*` (the clip-count accumulator surfaced in `unpack_*` feeds the SC-3 zero-count
  assertion), `_greenhouse_unit_derivative_context`, `GREENHOUSE_UNIT_CLIMATE_STATE_NAMES`.
- `src/greenflux/analysis/greenlight_validation.py` — `simulate_greenlight_open_loop`
  (signature/params around lines 460-487); the substep loop at **lines 551-559** is the gold-standard
  semantics the shared closure mirrors (`sub_dt_s = dt_s / integration_substeps`, forcing constant
  per interval). `_inputs_from_record` is the per-interval forcing construction to reuse the *shape*
  of — but **do not modify this function** (D-03). The explicit supersaturation clip used by PAR-04
  lives on the fixed-step path (`greenhouse_unit.py:477-485`,
  `vapour_pressure_supersaturation_clipping_pa`).
- `src/greenflux/simulators/core.py` — `simulate_fixed_step` (line 69) and the `Steppable`
  protocol; an option for driving the explicit fine-step side of the shared closure.

### Window selection tooling
- `examples/diagnose_project_clipping_stress.py` — offline window discovery (the STATE blocker
  explicitly points here for finding smooth, non-clipping 24 h/72 h windows).
- `src/greenflux/analysis/clipping_stress.py` — `select_high_humidity_windows`,
  `HumidityStressWindow`; used both for window discovery (D-06) and the PAR-04 high-humidity audit.
- `src/greenflux/io/calibration_data.py` — `load_greenlight_raw_records` (loads the Bleiswijk
  measured records the windows are sliced from).

### Conventions & prior context
- `.planning/codebase/CONVENTIONS.md` — frozen dataclasses, kw-only flux fns, unit-suffixed names,
  no silent `max(0.0,…)`, `*_clipping_*` diagnostics, absolute `greenflux.` imports, acyclic layering.
- `.planning/codebase/TESTING.md` — test suite conventions and how to add/mark tests.
- `.planning/phases/02-nine-state-derivative-extension/02-CONTEXT.md` — the nine-state derivative
  decisions this phase verifies (shared scalar primitives, `tau_sat_s=60` smooth sink, clip
  accumulator, seeding states 7–8 at t0). PAR-04 audits the `saturation_relaxation_flux` extracted there.

</canonical_refs>

<code_context>
## Existing Code Insights

### Reusable Assets
- `simulate_ivp` (`simulators/scipy.py:111`) — the IVP entry point; takes a `VectorDerivative`,
  `initial_state`, `start_s/stop_s`, `t_eval_s`, and `ScipyIVPOptions(rtol/atol/...)`. Already
  validates the per-state `atol` vector against state size — pass a 9-vector.
- The replay substep loop (`greenlight_validation.py:551-559`) is the exact reference for the
  gold-standard semantics: forcing held constant per record interval, state sub-stepped at
  `dt_s / integration_substeps`. The shared closure replicates this shape without calling the
  replay function.
- `select_high_humidity_windows` / `HumidityStressWindow` (`analysis/clipping_stress.py`) — already
  built for finding stress windows; reusable for both D-06 window discovery and the PAR-04 audit.
- `load_greenlight_raw_records` (`io/calibration_data.py`) — loads the measured Bleiswijk records.
- The Phase-2 clip-count accumulator surfaced on the IVP result (via `unpack_*`) directly feeds the
  SC-3 zero-count assertion — no new diagnostic plumbing needed to read it.

### Established Patterns
- Two integration paths share the same physics by design (explicit `.step` / `simulate_fixed_step`
  and IVP `simulate_ivp`); the parity test institutionalizes the "diverging fixed-step/IVP physics"
  anti-pattern guard from CLAUDE.md.
- Conservation/clipping surfaced as named `*_clipping_*` fields — PAR-04's "explicit clip integral"
  is the accumulated `vapour_pressure_supersaturation_clipping_pa` on the fixed-step path.
- Tests live under `tests/`; `test_greenhouse_unit_ode.py` is the existing home for ODE-path tests
  and a natural neighbour (or sibling) for the parity suite.

### Integration Points
- The shared forcing closure is the single integration surface: it consumes a record slice and
  produces per-interval inputs consumed by BOTH the explicit fine-step and the IVP derivative.
- `pack_*`/`unpack_*` is the dataclass↔flat-vector bridge both sides agree on (9-entry order);
  the harness compares the nine unpacked climate states at matching `t_eval` points.

</code_context>

<specifics>
## Specific Ideas

- The gold standard is the **explicit path at `integration_substeps=300`**, mirrored via the shared
  closure (forcing constant per record interval, state sub-stepped at `dt/300`) — NOT a call into
  `simulate_greenlight_open_loop`.
- Forcing parity is the non-negotiable: ONE closure, fed to both paths. If the two sides ever
  construct forcing independently, the test is invalid.
- Runtime smoothness guard: every pinned window asserts non-clipping at test time so dataset or
  calibration drift fails loudly.

</specifics>

<deferred>
## Deferred Ideas

- **Gold-standard convergence proof**, **test-cost/determinism strategy** (frozen fixture vs live
  double-run; default suite vs slow marker), and **PAR-04 audit form** (pytest vs example, exact 5%
  metric) — surfaced as gray areas, left to researcher/planner discretion with the recommended
  defaults noted in `<decisions>` → Claude's Discretion. These are construction details *within*
  Phase 3, not separate phases.
- **Phase 4 (WIRE-01…04)** — wiring IVP into `simulate_greenlight_open_loop` and `project-run`,
  CO2 setpoint dosing in the input schedule, `numerical_diagnostics` reporting. Explicitly out of
  this gate; do not pull forward (D-03 keeps the replay untouched).
- **Phase 5 (CAL-01…04)** — recalibration through the IVP path and promotion to default. Gated on
  this parity suite passing.

None of the above expands Phase 3 scope — the first bullet is in-phase detail; the rest are
explicitly later-phase work.

</deferred>

---

*Phase: 3-Parity Harness*
*Context gathered: 2026-06-19*
