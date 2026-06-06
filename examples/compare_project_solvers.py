"""Compare fixed-step and adaptive IVP project simulations."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from greenflux.projects.runs import run_project_greenhouse_unit_case


def _quality_payload(path: Path | None) -> dict[str, object]:
    if path is None or not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _metric_row(metrics: dict[str, object], variable: str) -> dict[str, float | int] | None:
    item = metrics.get(variable)
    if not isinstance(item, dict):
        return None
    level = item.get("level")
    increments = item.get("increments")
    if not isinstance(level, dict) or not isinstance(increments, dict):
        return None
    return {
        "count": int(level.get("count", 0)),
        "rmse": float(level.get("rmse", 0.0)),
        "bias": float(level.get("bias", 0.0)),
        "increment_rmse": float(increments.get("rmse", 0.0)),
    }


def _comparison_payload(fixed_run, ivp_run) -> dict[str, object]:
    fixed_quality = _quality_payload(fixed_run.paths.quality_json)
    ivp_quality = _quality_payload(ivp_run.paths.quality_json)
    variables = sorted(set(fixed_quality) | set(ivp_quality))
    metrics = {}
    for variable in variables:
        fixed = _metric_row(fixed_quality, variable)
        ivp = _metric_row(ivp_quality, variable)
        metrics[variable] = {
            "fixed": fixed,
            "ivp": ivp,
            "rmse_delta_ivp_minus_fixed": None if fixed is None or ivp is None else ivp["rmse"] - fixed["rmse"],
            "increment_rmse_delta_ivp_minus_fixed": (
                None
                if fixed is None or ivp is None
                else ivp["increment_rmse"] - fixed["increment_rmse"]
            ),
        }
    return {
        "project_id": fixed_run.project.project_id,
        "case": fixed_run.case_name,
        "fixed": {
            "run_id": fixed_run.run_id,
            "output_dir": str(fixed_run.paths.output_dir),
            "records": len(fixed_run.result.records),
            "final_air_temperature_c": fixed_run.result.final_state.air_temperature_k - 273.15,
        },
        "ivp": {
            "run_id": ivp_run.run_id,
            "output_dir": str(ivp_run.paths.output_dir),
            "records": len(ivp_run.result.records),
            "final_air_temperature_c": ivp_run.result.final_state.air_temperature_k - 273.15,
        },
        "metrics": metrics,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Compare fixed-step Euler and adaptive IVP project runs")
    parser.add_argument("project", type=Path, help="path to projects/<project_id>/project.json")
    parser.add_argument("--case", default=None, help="simulation case name; defaults to the first case")
    parser.add_argument("--data-root", type=Path, default=Path("data/raw"), help="root for external measured datasets")
    parser.add_argument("--run-id-prefix", default="solver_compare", help="prefix for generated run folders")
    parser.add_argument("--ivp-method", default="RK45", help="SciPy solve_ivp method")
    parser.add_argument("--ivp-rtol", type=float, default=1e-6)
    parser.add_argument("--ivp-atol", type=float, default=1e-9)
    parser.add_argument("--constant-controls", action="store_true", help="ignore measured controls when available")
    parser.add_argument("--plots", action="store_true", help="write figures for both runs")
    parser.add_argument("--output-json", type=Path, default=None, help="optional comparison JSON path")
    args = parser.parse_args()

    common = {
        "case_name": args.case,
        "data_root": args.data_root,
        "use_measured_controls": not args.constant_controls,
        "plots": args.plots,
    }
    fixed = run_project_greenhouse_unit_case(
        args.project,
        run_id=f"{args.run_id_prefix}_fixed",
        solver="fixed",
        **common,
    )
    ivp = run_project_greenhouse_unit_case(
        args.project,
        run_id=f"{args.run_id_prefix}_ivp",
        solver="ivp",
        ivp_method=args.ivp_method,
        ivp_relative_tolerance=args.ivp_rtol,
        ivp_absolute_tolerance=args.ivp_atol,
        **common,
    )
    payload = _comparison_payload(fixed, ivp)
    text = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    if args.output_json is not None:
        args.output_json.parent.mkdir(parents=True, exist_ok=True)
        args.output_json.write_text(text, encoding="utf-8")
        print(f"comparison_json={args.output_json}")
    print(text, end="")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
