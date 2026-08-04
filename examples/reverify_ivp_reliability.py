"""Re-verify GreenLight IVP reliability with CO2 setpoint dosing applied.

The staged recalibration in ``recalibrate_greenlight_ivp`` scores every replay
with CO2 setpoint dosing OFF (``validate_greenlight_periods`` historically never
threaded ``co2_setpoint_gain_mg_m2_s_per_ppm`` into ``simulate_greenlight_open_loop``),
so its ``reliability_assessment`` measured CO2 in the raw, structurally-inverted
open-loop regime and failed the CO2 checks (mean_co2_rmse ~420/258 ppm). The
validated audit/figure path runs the same replay with the setpoint gain (0.03),
where CO2 RMSE collapses to ~90 ppm.

This driver re-verifies the EXISTING ``ivp_params_{hps,led}.json`` parameter sets
in the dosing-ON regime -- no Optuna, no re-calibration -- so the reliability
verdict reflects the deployment CO2 handling. Exit code 0 iff both installations
are accepted.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from greenflux.analysis import (
    GREENLIGHT_SHORT_REPLAY_RELIABILITY_THRESHOLDS,
    GreenLightCalibrationParameters,
    assess_greenlight_reliability,
    validate_greenlight_periods,
)
from greenflux.analysis.greenlight_periods import split_greenlight_records_into_periods
from greenflux.io.calibration_data import load_greenlight_raw_records
from greenflux.projects.store import load_project
from greenflux.simulators.scipy import ScipyIVPOptions

# CO2 setpoint dosing gain is PER-INSTALLATION. HPS still benefits from dosing
# (raw CO2 RMSE ~420 ppm -> ~96 ppm at 0.03), but LED's CO2 is already resolved by
# the co2_distribution calibration (~230-258 ppm at gain 0), and any positive gain
# over-doses it (monotonically worse). The single "0.03 for both" documented in
# the uncertainty and residual-diagnostics notes (internal) is stale for the recalibrated params.
DEFAULT_CO2_SETPOINT_GAIN_MG_M2_S_PER_PPM = {"HPS": 0.03, "LED": 0.0}

_INSTALLATIONS = ("HPS", "LED")


def _load_cached_parameters(params_path: Path) -> GreenLightCalibrationParameters:
    """Rebuild a parameter set from a committed ivp_params_*.json artifact."""
    payload = json.loads(params_path.read_text(encoding="utf-8"))["parameters"]
    fields = set(GreenLightCalibrationParameters.__dataclass_fields__)
    return GreenLightCalibrationParameters(**{key: value for key, value in payload.items() if key in fields})


def _reverify_installation(
    installation: str,
    *,
    data_root: Path,
    project_path: Path,
    params_path: Path,
    period_days: float,
    stride_days: float,
    max_periods: int,
    co2_setpoint_gain: float,
    ivp_options: ScipyIVPOptions,
) -> dict[str, Any]:
    project = load_project(str(project_path))
    parameters = _load_cached_parameters(params_path)
    records = load_greenlight_raw_records(str(data_root), installation=installation, limit=None)

    # Dosing-OFF and dosing-ON summaries over the SAME OOS windows, so the block
    # documents exactly what the gate saw vs. the deployment regime.
    def _assessment(gain: float):
        summary = validate_greenlight_periods(
            records,
            parameters,
            installation=installation,
            period_days=period_days,
            stride_days=stride_days,
            max_periods=max_periods,
            project=project,
            ivp_options=ivp_options,
            co2_setpoint_gain_mg_m2_s_per_ppm=gain,
        )
        return assess_greenlight_reliability(summary, thresholds=GREENLIGHT_SHORT_REPLAY_RELIABILITY_THRESHOLDS)

    dosed = _assessment(co2_setpoint_gain)
    undosed = _assessment(0.0)
    return {
        "installation": installation,
        "co2_setpoint_gain_mg_m2_s_per_ppm": co2_setpoint_gain,
        "dosed": dosed.as_dict(),
        "undosed_reference": undosed.as_dict(),
    }


def _mean_co2_rmse(assessment_dict: dict[str, Any]) -> float | None:
    for check in assessment_dict.get("checks", ()):  # type: ignore[union-attr]
        if isinstance(check, dict) and check.get("name") == "mean_co2_rmse":
            return float(check["value"])
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, default=Path("data/raw/greenlight_led_hps"))
    parser.add_argument("--output-dir", type=Path, default=Path("outputs/calibration"))
    parser.add_argument("--params-dir", type=Path, default=Path("outputs/calibration"))
    parser.add_argument("--period-days", type=float, default=1.0)
    parser.add_argument("--stride-days", type=float, default=8.0)
    parser.add_argument("--max-periods", type=int, default=12)
    parser.add_argument("--ivp-method", type=str, default="RK45")
    parser.add_argument("--relative-tolerance", type=float, default=1e-6)
    parser.add_argument("--absolute-tolerance", type=float, default=1e-9)
    parser.add_argument(
        "--co2-setpoint-gain-hps",
        type=float,
        default=DEFAULT_CO2_SETPOINT_GAIN_MG_M2_S_PER_PPM["HPS"],
        help="CO2 setpoint dosing gain for the HPS reliability replay (default 0.03)",
    )
    parser.add_argument(
        "--co2-setpoint-gain-led",
        type=float,
        default=DEFAULT_CO2_SETPOINT_GAIN_MG_M2_S_PER_PPM["LED"],
        help="CO2 setpoint dosing gain for the LED reliability replay (default 0.0; LED over-doses)",
    )
    args = parser.parse_args()
    gain_by_installation = {"HPS": args.co2_setpoint_gain_hps, "LED": args.co2_setpoint_gain_led}

    ivp_options = ScipyIVPOptions(
        method=args.ivp_method,
        relative_tolerance=args.relative_tolerance,
        absolute_tolerance=args.absolute_tolerance,
    )

    blocks: dict[str, Any] = {}
    for installation in _INSTALLATIONS:
        blocks[installation] = _reverify_installation(
            installation,
            data_root=args.data_root,
            project_path=Path(f"projects/greenlight_{installation.lower()}_bleiswijk/project.json"),
            params_path=args.params_dir / f"ivp_params_{installation.lower()}.json",
            period_days=args.period_days,
            stride_days=args.stride_days,
            max_periods=args.max_periods,
            co2_setpoint_gain=gain_by_installation[installation],
            ivp_options=ivp_options,
        )

    all_accepted = all(bool(block["dosed"]["accepted"]) for block in blocks.values())
    payload = {
        "co2_setpoint_gain_mg_m2_s_per_ppm": gain_by_installation,
        "all_accepted": all_accepted,
        "installations": blocks,
    }

    output_dir = args.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)
    out_path = output_dir / "ivp_reliability_dosed.json"
    out_path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")

    for installation, block in blocks.items():
        dosed = block["dosed"]
        undosed = block["undosed_reference"]
        print(
            f"{installation}: reliability_accepted={dosed['accepted']} "
            f"(dosed mean_co2_rmse={_mean_co2_rmse(dosed):.1f} ppm "
            f"vs undosed {_mean_co2_rmse(undosed):.1f} ppm); "
            f"failed={[c['name'] for c in dosed['failed_checks']]}"
        )
    print(f"all_accepted={all_accepted}")
    print(f"artifact={out_path}")
    return 0 if all_accepted else 1


if __name__ == "__main__":
    raise SystemExit(main())
