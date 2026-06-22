"""CLI --solver default + fixed-determinism scaffolds (CAL-04)."""

import unittest

import pytest

from greenflux.cli import build_parser


class CliSolverDefaultTest(unittest.TestCase):
    @pytest.mark.xfail(
        reason="default flips fixed->ivp in CAL-04 / Plan 05-05",
        strict=True,
    )
    def test_project_run_solver_default_is_ivp(self):
        args = build_parser().parse_args(["project-run", "p.json"])
        # NOTE: the assertion target is deliberately the not-yet-existing "ivp" default
        # (the current default is still "fixed"), so this strict xfail stays a genuine
        # XFAIL until Plan 05-05 flips cli.py's --solver default to "ivp", at which point
        # it auto-converts to a real pass.
        self.assertEqual(args.solver, "ivp")

    def test_project_run_solver_fixed_survives_default_flip(self):
        args = build_parser().parse_args(["project-run", "p.json", "--solver", "fixed"])
        # Guards that an explicit --solver fixed keeps selecting the deterministic
        # explicit path even after the default flips to ivp (dataset generation depends
        # on it). Plain pass now and after the flip.
        self.assertEqual(args.solver, "fixed")


if __name__ == "__main__":
    unittest.main()
