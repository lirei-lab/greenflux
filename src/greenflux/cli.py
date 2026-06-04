"""Command-line interface for GreenFlux."""

from __future__ import annotations

import argparse
from pathlib import Path

from greenflux.scenarios import run_tomato_scenario, validate_tomato_scenario, write_tomato_scenario_outputs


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


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
