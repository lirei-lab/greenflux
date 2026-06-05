"""Validate this GreenLight LED project against measured replay records."""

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
    parser.add_argument("--hours", type=float, default=24.0)
    parser.add_argument("--calibration-hours", type=float, default=6.0)
    parser.add_argument("--data-root", type=Path, default=None, help="GreenLight dataset root; defaults to <repo>/data/raw/greenlight_led_hps")
    parser.add_argument("--run-id", default=None, help="validation folder name; defaults to a UTC timestamp")
    parser.add_argument("--output-dir", type=Path, default=None)
    parser.add_argument("--pipe-heat-multiplier", type=float, default=None)
    parser.add_argument("--effective-envelope-u", type=float, default=None)
    parser.add_argument("--ventilation-opening-scale", type=float, default=None)
    parser.add_argument("--co2-duty-factor", type=float, default=None)
    parser.add_argument("--condensation-multiplier", type=float, default=None)
    args = parser.parse_args()

    workspace = ProjectWorkspace.from_project_file(Path(__file__).resolve().parents[1] / "project.json")
    run = workspace.validate_greenlight_open_loop(
        installation=INSTALLATION,
        run_id=args.run_id,
        output_dir=args.output_dir,
        data_root=args.data_root or _repo_root() / "data" / "raw" / "greenlight_led_hps",
        hours=args.hours,
        calibration_hours=args.calibration_hours,
        pipe_heat_transfer_multiplier=args.pipe_heat_multiplier,
        effective_envelope_u_w_m2_k=args.effective_envelope_u,
        ventilation_opening_scale=args.ventilation_opening_scale,
        co2_injection_duty_factor=args.co2_duty_factor,
        condensation_multiplier=args.condensation_multiplier,
    )

    print(f"project_id={run.project.project_id}")
    print(f"installation={run.installation}")
    print(f"run_id={run.run_id}")
    print(f"assessment={run.result.assessment()}")
    for name, metrics in run.result.metrics.items():
        print(f"{name}: rmse={metrics.rmse:.3g}, mae={metrics.mae:.3g}, bias={metrics.bias:.3g}")
    print(f"timeseries_csv={run.paths.timeseries_csv}")
    print(f"report={run.paths.report_md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
