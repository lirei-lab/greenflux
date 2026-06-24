"""CLI --solver default + fixed-determinism scaffolds (CAL-04)."""

import unittest

from greenflux.cli import build_parser


class CliSolverDefaultTest(unittest.TestCase):
    def test_project_run_solver_default_is_ivp(self):
        args = build_parser().parse_args(["project-run", "p.json"])
        # CAL-04 / Plan 05-05 flipped cli.py's --solver default to "ivp" (the
        # recommended default). This is now a real pass; --solver fixed remains
        # selectable for deterministic dataset generation (test below).
        self.assertEqual(args.solver, "ivp")

    def test_project_run_solver_fixed_survives_default_flip(self):
        args = build_parser().parse_args(["project-run", "p.json", "--solver", "fixed"])
        # Guards that an explicit --solver fixed keeps selecting the deterministic
        # explicit path even after the default flips to ivp (dataset generation depends
        # on it). Plain pass now and after the flip.
        self.assertEqual(args.solver, "fixed")


if __name__ == "__main__":
    unittest.main()
