"""Run the pre-recalibration IVP drift gate over HPS and LED (CAL-02).

This drives the Plan-05-01 ``greenlight_ivp_drift_check`` comparator over BOTH
Bleiswijk installations using the EXISTING explicit-calibrated project parameters
(no recalibration), comparing the SciPy adaptive IVP replay's out-of-sample RMSE
to the explicit replay's. The 115% gate (``IVP_DRIFT_RMSE_REL_TOL``) is a hard
go/no-go that must pass before the staged Optuna recalibration (Plan 05-03) runs:
it proves the IVP derivative carries no systematic path bias before Optuna spends
its budget.

This is a measurement, not a tuning step. The runner reads project parameters
immutably (no project-file writes) and reuses the existing comparator — it does
not reimplement RMSE or the replay. It exits 0 iff BOTH installations are within
the 115% gate, else non-zero (so CI / the operator sees the failure).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from greenflux.analysis.greenlight_validation import (
    GreenLightCalibrationParameters,
    greenlight_ivp_drift_check,
)
from greenflux.io.calibration_data import load_greenlight_raw_records
from greenflux.projects.schema import GreenhouseProject
from greenflux.projects.store import load_project
from greenflux.simulators.scipy import ScipyIVPOptions

INSTALLATIONS = ("HPS", "LED")


def _profile_parameters(project: GreenhouseProject) -> GreenLightCalibrationParameters:
    """Read the existing ``measured_replay`` calibration profile immutably."""

    profile = project.calibration_profile("measured_replay")
    return GreenLightCalibrationParameters(
        **{name: getattr(profile, name) for name in GreenLightCalibrationParameters.__dataclass_fields__}
    )


def _resolve_records_root(data_root: Path) -> Path:
    """Resolve the directory that holds ``Raw data`` (descend one level if needed).

    The plan default is ``--data-root data/raw`` while the loader expects the
    directory containing ``Raw data/`` (``data/raw/greenlight_led_hps``). If the
    given root has no ``Raw data`` child but a ``greenlight_led_hps`` subdirectory
    does, descend into it so both forms work without mutating the loader contract.
    """

    if (data_root / "Raw data").is_dir():
        return data_root
    nested = data_root / "greenlight_led_hps"
    if (nested / "Raw data").is_dir():
        return nested
    return data_root


def _run_installation(
    installation: str,
    *,
    records_root: Path,
    ivp_options: ScipyIVPOptions,
    period_days: float,
    stride_days: float,
    max_periods: int,
) -> dict[str, Any]:
    records = load_greenlight_raw_records(records_root, installation=installation, limit=None)
    project = load_project(Path(f"projects/greenlight_{installation.lower()}_bleiswijk/project.json"))
    parameters = _profile_parameters(project)
    drift = greenlight_ivp_drift_check(
        records,
        parameters,
        installation=installation,
        ivp_options=ivp_options,
        period_days=period_days,
        stride_days=stride_days,
        max_periods=max_periods,
        project=project,
    )
    return {
        "explicit_oos_rmse": drift.explicit_oos_rmse,
        "ivp_oos_rmse": drift.ivp_oos_rmse,
        "ratio": drift.ratio,
        "within_115pct": drift.within_115pct,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Run the CAL-02 IVP drift gate over HPS and LED")
    parser.add_argument("--data-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--ivp-method", type=str, default="RK45")
    parser.add_argument("--relative-tolerance", type=float, default=1e-6)
    parser.add_argument("--absolute-tolerance", type=float, default=1e-9)
    parser.add_argument("--period-days", type=float, default=1.0)
    parser.add_argument("--stride-days", type=float, default=8.0)
    parser.add_argument("--max-periods", type=int, default=14)
    parser.add_argument("--output", type=Path, default=Path("outputs/calibration/ivp_drift_check.json"))
    args = parser.parse_args()

    records_root = _resolve_records_root(args.data_root)
    ivp_options = ScipyIVPOptions(
        method=args.ivp_method,
        relative_tolerance=args.relative_tolerance,
        absolute_tolerance=args.absolute_tolerance,
    )

    payload: dict[str, Any] = {
        installation: _run_installation(
            installation,
            records_root=records_root,
            ivp_options=ivp_options,
            period_days=args.period_days,
            stride_days=args.stride_days,
            max_periods=args.max_periods,
        )
        for installation in INSTALLATIONS
    }

    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"json={args.output}")
    for installation in INSTALLATIONS:
        block = payload[installation]
        print(f"{installation}: within_115pct={block['within_115pct']} ratio={block['ratio']}")

    return 0 if all(payload[installation]["within_115pct"] for installation in INSTALLATIONS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
