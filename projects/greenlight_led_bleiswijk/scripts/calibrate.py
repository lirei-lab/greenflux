"""Calibrate this GreenLight LED project from measured replay records.

WARNING: ``--limit`` defaults to one day (289 records at 5 min). A one-day fit
overfits badly and must not be promoted without a train/test check. Measured
2026-07-29 against 14 strided out-of-sample periods, the default fit scores 40-67 %
better in-sample and 3x worse out of sample (LED temperature RMSE 2.17 -> 6.45 C,
RH 8.1 -> 26.5 %), landing on non-physical parameters such as an envelope U of
1.11 W/m2/K. Raise ``--limit`` or use the multi-period calibrator, and always
evaluate on periods the fit never saw. See docs/physics_audit_2026_07.md.
"""

from __future__ import annotations

import argparse
from pathlib import Path

from greenflux.projects.runs import ProjectWorkspace


INSTALLATION = "LED"


def _repo_root() -> Path:
    for parent in Path(__file__).resolve().parents:
        if (parent / "pyproject.toml").exists():
            return parent
    return Path.cwd()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=289, help="maximum raw records to load; 289 is about 24 h at 5 min")
    parser.add_argument("--data-root", type=Path, default=None, help="GreenLight dataset root; defaults to <repo>/data/raw/greenlight_led_hps")
    parser.add_argument("--run-id", default=None, help="calibration folder name; defaults to a UTC timestamp")
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--strategy", choices=("environment", "sequential"), default="environment")
    parser.add_argument("--no-scipy", action="store_true", help="disable SciPy continuous refinement")
    parser.add_argument("--scipy-max-evaluations", type=int, default=300)
    args = parser.parse_args()

    workspace = ProjectWorkspace.from_project_file(Path(__file__).resolve().parents[1] / "project.json")
    run = workspace.calibrate_greenlight_replay(
        installation=INSTALLATION,
        run_id=args.run_id,
        output_dir=args.output_dir,
        data_root=args.data_root or _repo_root() / "data" / "raw" / "greenlight_led_hps",
        limit=args.limit,
        strategy=args.strategy,
        use_scipy=not args.no_scipy,
        scipy_max_evaluations=args.scipy_max_evaluations,
    )

    print(f"project_id={run.project.project_id}")
    print(f"installation={run.installation}")
    print(f"run_id={run.run_id}")
    print(f"score={run.result.score:.4g}")
    print(f"valid_record_count={run.result.valid_record_count}")
    print(f"dropped_record_count={run.result.dropped_record_count}")
    print(f"parameters_json={run.paths.parameters_json}")
    print(f"report={run.paths.report_md}")
    print(f"validation_csv={run.paths.validation_csv}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
