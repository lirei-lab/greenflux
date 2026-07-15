"""Command-line interface for GreenFlux."""

from __future__ import annotations

import argparse
from pathlib import Path

from greenflux.projects.builder import GreenhouseUnitWeatherControls
from greenflux.projects.runs import (
    run_project_greenhouse_unit_case,
    run_project_greenhouse_unit_forward_case,
)
from greenflux.scenarios.tomato import run_tomato_scenario, validate_tomato_scenario, write_tomato_scenario_outputs
from greenflux.studies.paths import study_results_dir
from greenflux.studies.runners import run_study
from greenflux.studies.store import load_study


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="greenflux")
    subparsers = parser.add_subparsers(dest="command", required=True)

    run = subparsers.add_parser("run", help="run a greenhouse scenario file")
    run.add_argument("scenario", type=Path, help="TOML/YAML scenario file")
    run.add_argument("--output-dir", type=Path, default=Path("outputs/scenario"), help="directory for generated outputs")
    run.add_argument("--staged", action="store_true", help="use the staged tomato fruit-development model")
    run.add_argument("--plots", action="store_true", help="write PNG plots")
    run.add_argument("--xarray", action="store_true", help="write a NetCDF dataset")
    run.set_defaults(func=_run)

    project_run = subparsers.add_parser("project-run", help="run a project simulation into the project results folder")
    project_run.add_argument("project", type=Path, help="path to projects/<project_id>/project.json")
    project_run.add_argument("--case", help="simulation case name; defaults to the first case in project.json")
    project_run.add_argument("--run-id", help="result folder name; defaults to a UTC timestamp")
    project_run.add_argument("--output-dir", type=Path, help="override the default project-local results directory")
    project_run.add_argument("--data-root", type=Path, default=Path("data/raw"), help="root for external measured datasets")
    project_run.add_argument("--constant-controls", action="store_true", help="ignore measured actuator/control signals when available")
    project_run.add_argument("--solver", choices=("fixed", "ivp"), default="ivp", help="integration solver for greenhouse unit runs (ivp recommended)")
    project_run.add_argument("--ivp-method", default="RK45", help="SciPy solve_ivp method used when --solver=ivp")
    project_run.add_argument("--ivp-rtol", type=float, default=1e-6, help="relative tolerance used when --solver=ivp")
    project_run.add_argument("--ivp-atol", type=float, default=1e-9, help="absolute tolerance used when --solver=ivp")
    project_run.add_argument("--plots", action="store_true", help="write standard PNG figures into the project results folder")
    project_run.add_argument("--initial-air-temperature-c", type=float, default=20.0)
    project_run.add_argument("--initial-rh-percent", type=float, default=70.0)
    project_run.add_argument("--initial-co2-ppm", type=float, default=400.0)
    project_run.add_argument("--heating-power-w-m2", type=float, default=0.0)
    project_run.add_argument("--lighting-power-w-m2", type=float, default=0.0)
    project_run.add_argument("--co2-injection-mg-m2-s", type=float, default=0.0)
    project_run.add_argument("--crop-water-stress", type=float, default=1.0)
    project_run.add_argument("--dehumidifier-control", type=float, default=0.0)
    project_run.add_argument("--fogging-control", type=float, default=0.0)
    project_run.add_argument("--irrigation-control", type=float, default=0.0)
    project_run.add_argument("--drain-target-fraction", type=float, default=0.0)
    project_run.add_argument("--roof-opening", type=float, default=0.0)
    project_run.add_argument("--screen-closure", type=float, default=0.0)
    project_run.add_argument("--outside-co2-mg-m3", type=float, default=700.0)
    project_run.add_argument(
        "--calibration-profile",
        default=None,
        help="name of the calibration profile in project.json to apply "
        "(default: the project's declared default_calibration_profile)",
    )
    project_run.add_argument(
        "--mode",
        choices=("replay", "forward"),
        default="replay",
        help="replay (measured forcing, default) or forward (closed-loop actuators from "
        "the project's forward_control block)",
    )
    project_run.set_defaults(func=_project_run)

    study = subparsers.add_parser("study", help="run a declarative study over a project")
    study_sub = study.add_subparsers(dest="study_command", required=True)
    study_run = study_sub.add_parser("run", help="run a studies/<id>/study.json")
    study_run.add_argument("study", type=Path, help="path to studies/<id>/study.json")
    study_run.add_argument("--projects-root", type=Path, default=Path("projects"),
                           help="root directory holding <project_id>/project.json")
    study_run.add_argument("--data-root", type=Path, default=Path("data/raw"),
                           help="root for external measured datasets")
    study_run.add_argument("--run-id", help="result folder name; defaults to a UTC timestamp")
    study_run.set_defaults(func=_study_run)
    return parser


def _run(args: argparse.Namespace) -> int:
    result = run_tomato_scenario(args.scenario, staged=args.staged)
    written = write_tomato_scenario_outputs(result, args.output_dir, plots=args.plots, xarray=args.xarray)
    checks = validate_tomato_scenario(result)
    failed = [check for check in checks if not check.passed]
    final = result.final_record
    print(f"mode={'staged' if result.staged else 'compact'}")
    print(f"records={len(result.records)}")
    print(f"final_lai={final.lai:.3f}")
    print(f"harvested_kg_dm_m2={final.harvested_mg_m2 / 1e6:.3f}")
    print(f"fruit_pool_g_m2={final.fruit_mg_m2 / 1000.0:.1f}")
    print(f"checks={len(checks)}")
    print(f"failed={len(failed)}")
    for path in written:
        print(f"wrote={path}")
    if failed:
        for check in failed:
            print(f"FAIL {check.name}: {check.detail}")
        return 1
    return 0


def _project_run(args: argparse.Namespace) -> int:
    if args.mode == "forward":
        run = run_project_greenhouse_unit_forward_case(
            args.project,
            case_name=args.case,
            run_id=args.run_id,
            output_dir=args.output_dir,
            data_root=args.data_root,
            solver=args.solver,
            ivp_method=args.ivp_method,
            ivp_relative_tolerance=args.ivp_rtol,
            ivp_absolute_tolerance=args.ivp_atol,
            initial_air_temperature_c=args.initial_air_temperature_c,
            initial_relative_humidity_percent=args.initial_rh_percent,
            initial_co2_ppm=args.initial_co2_ppm,
            plots=args.plots,
            calibration_profile_name=args.calibration_profile,
        )
    else:
        run = run_project_greenhouse_unit_case(
            args.project,
            case_name=args.case,
            run_id=args.run_id,
            output_dir=args.output_dir,
            data_root=args.data_root,
            use_measured_controls=not args.constant_controls,
            solver=args.solver,
            ivp_method=args.ivp_method,
            ivp_relative_tolerance=args.ivp_rtol,
            ivp_absolute_tolerance=args.ivp_atol,
            initial_air_temperature_c=args.initial_air_temperature_c,
            initial_relative_humidity_percent=args.initial_rh_percent,
            initial_co2_ppm=args.initial_co2_ppm,
            plots=args.plots,
            calibration_profile_name=args.calibration_profile,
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
    final = run.result.final_state
    print(f"mode={args.mode}")
    print(f"project_id={run.project.project_id}")
    print(f"case={run.case_name}")
    print(f"run_id={run.run_id}")
    print(f"solver={args.solver}")
    print(f"records={len(run.result.records)}")
    print(f"final_air_temperature_c={final.air_temperature_k - 273.15:.2f}")
    print(f"final_co2_mg_m3={final.co2_mg_m3:.1f}")
    print(f"output_dir={run.paths.output_dir}")
    print(f"timeseries_csv={run.paths.timeseries_csv}")
    print(f"summary_json={run.paths.summary_json}")
    if run.paths.resource_statistics_report is not None:
        print(f"resource_statistics={run.paths.resource_statistics_report}")
    if run.paths.resource_comparison_report is not None:
        print(f"resource_comparison={run.paths.resource_comparison_report}")
    for path in run.paths.figures:
        print(f"figure={path}")
    return 0


def _study_run(args: argparse.Namespace) -> int:
    import json

    study = load_study(args.study)
    result = run_study(
        study, projects_root=args.projects_root, data_root=args.data_root, run_id=args.run_id
    )
    out_dir = study_results_dir(args.study, run_id=args.run_id)
    out_dir.mkdir(parents=True, exist_ok=True)
    result_path = out_dir / "result.json"
    result_path.write_text(json.dumps(result, indent=2, sort_keys=True))
    print(f"study '{study.study_id}' -> {result_path}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
