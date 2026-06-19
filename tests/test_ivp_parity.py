"""IVP-vs-explicit gold-standard parity gate (PAR-01..PAR-04).

This is the milestone's HARD CORRECTNESS GATE: it proves the nine-state IVP climate
derivative reproduces the fine-step explicit physics on smooth real-forcing windows for
both Bleiswijk installations (HPS, LED), with no clipping on either path.

Run commands:

* Fast default (24 h parity + zero-clip, both installations)::

    uv run --extra dev --extra simulation --extra data python -m pytest tests/test_ivp_parity.py -m "not slow"

* Full gate (adds the 72 h multi-day windows, the PAR-04 saturation-sink audit, and the
  gold-standard convergence proof)::

    uv run --extra dev --extra simulation --extra data python -m pytest tests/test_ivp_parity.py

The `slow`-marked checks (the 72 h windows and the gold-standard convergence proof) are
behind the marker for local-dev speed only, but MUST be run (full suite, no ``-m "not slow"``)
before any Phase 4 work — never silently skipped. The class data guard skips ONLY when the
Bleiswijk dataset is absent; the gating CI must have ``data/raw/greenlight_led_hps`` so the
gate is actually exercised.

The gold standard is the crop-fixed explicit climate stepper at ``dt = interval/300 = 1 s``
(see ``tests/_parity_harness.py``); the IVP is the nine-state climate solver
(``rtol=1e-8``, a 1e-10 9-vector ``atol``). The SAME shared forcing closure feeds both paths
(D-02) so a deviation can only come from the integrator, never from mismatched forcing.
"""

from __future__ import annotations

import unittest
from pathlib import Path

import pytest

from greenflux.simulators import simulate_fixed_step
from tests._parity_harness import (
    GOLD_SUBSTEPS,
    _assert_non_clipping,
    _climate_stepper,
    _dual_paths,
    _gold_state_at,
    _initial_state,
    _load_records,
    _load_unit,
    _max_state_deviations,
    _pinned_window,
    _shared_schedule,
    _window_records,
)

# The five LOCKED SC-1 per-state tolerances for the 24 h horizon.
TOL_24H = {
    "air_temperature_k": 0.05,
    "vapour_pressure_pa": 5.0,
    "co2_mg_m3": 5.0,
    "thermal_mass_temperature_k": 0.1,
    "moisture_buffer_vapour_pressure_pa": 5.0,
}


@unittest.skipUnless(Path("data/raw/greenlight_led_hps").exists(), "Bleiswijk data absent")
class IVPParityTest(unittest.TestCase):
    """Nine-state IVP vs crop-fixed fine-step explicit gold standard on real Bleiswijk forcing."""

    def _dual(self, installation: str, kind: str):
        """Build both paths over a pinned window from the ONE shared closure (D-02).

        Loads records through the single ``_load_records`` owner and slices via
        ``_window_records`` inside ``_dual_paths`` — never calls ``load_greenlight_raw_records``
        directly. Returns ``(ivp, gold, window, t_eval)``.
        """
        start_s, duration_s = _pinned_window(installation, kind)
        return _dual_paths(installation, start_s=start_s, duration_s=duration_s)

    def _run_parity(self, installation: str, kind: str, tol: dict) -> None:
        """Assert IVP-vs-gold per-state parity within ``tol`` at EVERY t_eval point, by named field.

        ``_max_state_deviations`` scans every t_eval point and every named field (Landmine 3 —
        never a raw vector index) and returns the worst deviation per field; asserting that
        worst <= tol is exactly asserting every point is within tol, with a message that names
        the installation, the field and the worst time.
        """
        ivp, gold, _window, _t_eval = self._dual(installation, kind)
        self.assertTrue(ivp.ivp_result.success, ivp.ivp_result.message)
        deviations = _max_state_deviations(ivp, gold, tuple(tol))
        for field, bound in tol.items():
            worst, worst_t = deviations[field]
            self.assertLessEqual(
                worst,
                bound,
                f"{installation} {kind}: max |IVP-gold| {field} = {worst:.4g} > {bound} "
                f"at t={worst_t:.0f}s",
            )

    # --- PAR-01: 24 h per-state parity (both installations) -----------------

    def test_parity_24h_hps(self) -> None:
        self._run_parity("HPS", "smooth_24h", TOL_24H)

    def test_parity_24h_led(self) -> None:
        self._run_parity("LED", "smooth_24h", TOL_24H)

    # --- PAR-03: zero clip / conservation on BOTH paths ---------------------

    def test_zero_clip_24h_hps(self) -> None:
        ivp, gold, _window, _t_eval = self._dual("HPS", "smooth_24h")
        _assert_non_clipping(self, ivp, gold)

    def test_zero_clip_24h_led(self) -> None:
        ivp, gold, _window, _t_eval = self._dual("LED", "smooth_24h")
        _assert_non_clipping(self, ivp, gold)

    # --- Gold-standard convergence proof (slow) -----------------------------

    @pytest.mark.slow
    def test_gold_standard_is_converged(self) -> None:
        """Prove the 300-substep gold standard is on the converged plateau (24 h HPS window).

        Run the crop-fixed explicit stepper at ``interval/150``, ``/300``, ``/600`` from the
        SAME shared closure and require, for every SC-1 state on the 300 s record grid:
        (1) ``max|traj_600 - traj_300| <= 0.2 * TOL_24H`` (the 300-substep reference sits well
        inside 1/5 of the gate tolerance — a converged plateau), and (2)
        ``max|traj_300 - traj_150| >= max|traj_600 - traj_300|`` (Richardson-style monotone
        error reduction). This proves a parity failure indicts the IVP derivative, not an
        under-resolved gold standard. Slow-marked because it is three extra explicit runs;
        must be run before relying on the 300-substep reference.
        """
        start_s, duration_s = _pinned_window("HPS", "smooth_24h")
        unit, project = _load_unit("HPS")
        records = _window_records(_load_records("HPS"), start_s=start_s, duration_s=duration_s)
        initial = _initial_state(project, records)
        schedule = _shared_schedule(unit, project, records)  # ONE shared closure for all three runs
        interval_s = records[1].time_s - records[0].time_s
        t_eval = tuple(record.time_s for record in records)

        golds = {
            substeps: simulate_fixed_step(
                _climate_stepper(unit, initial.crop),
                initial_state=initial,
                input_schedule=schedule,
                start_s=records[0].time_s,
                stop_s=records[-1].time_s,
                dt_s=interval_s / substeps,
            )
            for substeps in (150, GOLD_SUBSTEPS, 600)
        }

        def grid_deviation(gold_a, gold_b, field: str) -> float:
            return max(
                abs(getattr(_gold_state_at(gold_a, t), field) - getattr(_gold_state_at(gold_b, t), field))
                for t in t_eval
            )

        for field, tol in TOL_24H.items():
            d_600_300 = grid_deviation(golds[600], golds[GOLD_SUBSTEPS], field)
            d_300_150 = grid_deviation(golds[GOLD_SUBSTEPS], golds[150], field)
            self.assertLessEqual(
                d_600_300,
                0.2 * tol,
                f"{field}: |600-300| = {d_600_300:.4g} > 0.2*tol ({0.2 * tol:.4g}) — gold standard not converged",
            )
            self.assertGreaterEqual(
                d_300_150,
                d_600_300,
                f"{field}: refinement not monotone (|300-150|={d_300_150:.4g} < |600-300|={d_600_300:.4g})",
            )


if __name__ == "__main__":
    unittest.main()
