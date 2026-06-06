"""Run this GreenFlux project and store outputs under its results folder."""

from __future__ import annotations

import argparse
from pathlib import Path

from greenflux.projects.builder import GreenhouseUnitWeatherControls
from greenflux.projects.runs import ProjectWorkspace


def _repo_root() -> Path:
    for parent in Path(__file__).resolve().parents:
        if (parent / "pyproject.toml").exists():
            return parent
    return Path.cwd()


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the greenlight_hps_bleiswijk project simulation")
    parser.add_argument("--case", default=None, help="simulation case name; defaults to the first case in project.json")
    parser.add_argument("--run-id", default=None, help="results folder name; defaults to a UTC timestamp")
    parser.add_argument("--data-root", type=Path, default=None, help="external dataset root; defaults to <repo>/data/raw")
    parser.add_argument("--constant-controls", action="store_true", help="ignore measured actuator/control traces when available")
    parser.add_argument("--solver", choices=("fixed", "ivp"), default="fixed", help="integration solver")
    parser.add_argument("--ivp-method", default="RK45", help="SciPy solve_ivp method used when --solver=ivp")
    parser.add_argument("--ivp-rtol", type=float, default=1e-6, help="relative tolerance used when --solver=ivp")
    parser.add_argument("--ivp-atol", type=float, default=1e-9, help="absolute tolerance used when --solver=ivp")
    parser.add_argument("--plots", action="store_true", help="write standard PNG figures into the project results folder")
    parser.add_argument("--heating-power-w-m2", type=float, default=0.0)
    parser.add_argument("--lighting-power-w-m2", type=float, default=0.0)
    parser.add_argument("--co2-injection-mg-m2-s", type=float, default=0.0)
    parser.add_argument("--crop-water-stress", type=float, default=1.0)
    parser.add_argument("--dehumidifier-control", type=float, default=0.0)
    parser.add_argument("--fogging-control", type=float, default=0.0)
    parser.add_argument("--irrigation-control", type=float, default=0.0)
    parser.add_argument("--drain-target-fraction", type=float, default=0.0)
    parser.add_argument("--roof-opening", type=float, default=0.0)
    parser.add_argument("--screen-closure", type=float, default=0.0)
    parser.add_argument("--outside-co2-mg-m3", type=float, default=700.0)
    args = parser.parse_args()

    workspace = ProjectWorkspace.from_project_file(
        Path(__file__).resolve().parents[1] / "project.json",
        data_root=args.data_root or _repo_root() / "data" / "raw",
    )
    run = workspace.run_greenhouse_unit_case(
        case_name=args.case,
        run_id=args.run_id,
        plots=args.plots,
        use_measured_controls=not args.constant_controls,
        solver=args.solver,
        ivp_method=args.ivp_method,
        ivp_relative_tolerance=args.ivp_rtol,
        ivp_absolute_tolerance=args.ivp_atol,
        controls=GreenhouseUnitWeatherControls(
            outside_co2_mg_m3=args.outside_co2_mg_m3,
            roof_opening=args.roof_opening,
            screen_closure=args.screen_closure,
            heating_power_w_m2=args.heating_power_w_m2,
            lighting_power_w_m2=args.lighting_power_w_m2,
            co2_injection_mg_m2_s=args.co2_injection_mg_m2_s,
            crop_water_stress=args.crop_water_stress,
            dehumidifier_control=args.dehumidifier_control,
            fogging_control=args.fogging_control,
            irrigation_control=args.irrigation_control,
            drain_target_fraction=args.drain_target_fraction,
        ),
    )
    print(f"project_id={run.project.project_id}")
    print(f"case={run.case_name}")
    print(f"run_id={run.run_id}")
    print(f"solver={args.solver}")
    print(f"records={len(run.result.records)}")
    print(f"output_dir={run.paths.output_dir}")
    print(f"timeseries_csv={run.paths.timeseries_csv}")
    print(f"summary_json={run.paths.summary_json}")
    if run.paths.resource_statistics_report is not None:
        print(f"resource_statistics={run.paths.resource_statistics_report}")
    if run.paths.resource_comparison_report is not None:
        print(f"resource_comparison={run.paths.resource_comparison_report}")
    if run.paths.quality_report is not None:
        print(f"quality_report={run.paths.quality_report}")
    for path in run.paths.figures:
        print(f"figure={path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
