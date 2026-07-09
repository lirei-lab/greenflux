# Calibration-Forcing Reconciliation

GreenFlux applies a GreenLight calibration profile to build a greenhouse unit through
**two** code paths, which had silently diverged. This documents the reconciliation.

## The two paths

| | Definition transform (unit params) | Per-step input transform (forcing) |
|---|---|---|
| **Builder / `project-run`** | `projects/builder.py::_apply_profile_to_project` | `projects/builder.py::_apply_measured_controls` |
| **Analysis / replay** | `analysis/greenlight_validation.py::_project_with_greenlight_calibration` | `analysis/greenlight_validation.py::_inputs_from_record` |

The **definition transforms already match** (envelope U / condensation-enable,
ventilation area/discharge/resistance/wind, CO2 capacity/loss/mixing). The divergence
was entirely in the **per-step input transforms**.

## Fixed in this increment: cover-condensation vapour sink

The replay's `_inputs_from_record` applied the profile's `condensation_multiplier` as a
`vapour_sink_kg_m2_s` (cover condensation), but the builder's `_apply_measured_controls`
**dropped it entirely** — so `project-run` silently ignored a real calibrated sink
(`measured_replay` carries `condensation_multiplier ≈ 0.16`). This distorted the humidity
and latent-heat balance of any `project-run` study relative to the validated replay.

**Reconciliation:** the computation is now a single shared pure helper,
`flows.mass_transfer.cover_condensation_vapour_sink_kg_m2_s(...)` (lives in `flows/`, below
both `projects` and `analysis`, so both import it without a cycle). Both per-step input
builders call it:

- The replay path delegates to it — verified **byte-identical** by
  `tests/test_replay_byte_stability.py` (pinned SHA-256 of the replay trajectory) plus all
  `test_greenlight_*` tests. The replay physics did not move.
- `project-run` now applies it too, so it reproduces the replay's calibrated
  humidity/latent behaviour. (`project-run` output changes intentionally; only the builder
  path moves.)

## Deferred: CO2 injection signal shaping

The replay also shapes the CO2 injection signal through a current/next blend
(`co2_injection_timing_blend`) and a stateful pulse filter (`co2_pulse_gain`,
`co2_pulse_time_constant_s`) via `CO2DosingMemory` threaded through its substep loop.
`project-run`'s per-step input schedule is **stateless** (`(time_s, state) -> inputs`), so
it cannot thread the pulse-memory state, and it applies a raw injection signal instead.

This is **deliberately deferred**:
- **Low value.** The GreenLight CO2 injection signal is a data-limited diagnostic (binary
  dosing status, off ~97 % of the time), not a predictive flux — see the CO2 notes in the
  project memory / `docs/`.
- **Needs infrastructure.** Wiring it requires a stateful builder input schedule — the same
  mechanism the forward heating mode uses to carry controller state. When a forward CO2
  actuator is built (a later equipment-realism increment), that stateful schedule can host
  the pulse memory and the shaping can be reconciled through a shared helper the same way
  condensation was.

Until then, CO2 dosing trajectories differ between `project-run` and the replay for
profiles with non-default `co2_pulse_*` / `co2_injection_timing_blend`. The CO2 injection
*magnitude* (duty × capacity × signal) already matches.

## Guard

`tests/test_replay_byte_stability.py` pins the replay trajectory for HPS/LED ×
`measured_replay`/`measured_replay_physical`. Any future change that moves the replay
physics fails this guard — do not re-pin to make it pass; a changed hash means the replay
is no longer byte-stable.
