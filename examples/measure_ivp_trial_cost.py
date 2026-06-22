"""Time a single IVP recalibration trial to size the Optuna budget (Pitfall 1).

Each staged-Optuna trial replays >=12 periods, and every period under the IVP path
runs one ``solve_ivp`` per 300 s record interval. Before scheduling a long calibration
run, this script measures one ``validate_greenlight_periods(..., ivp_options=...)`` call
and prints ``seconds_per_trial`` so Plan 05-03 can pick a tractable ``trials`` /
``max_periods`` / ``--ivp-method`` budget from a real number rather than a guess.

This is a timed diagnostic script, NOT a unit test — it is not part of the pytest suite.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from greenflux.analysis.greenlight_periods import validate_greenlight_periods
from greenflux.analysis.greenlight_validation import GreenLightCalibrationParameters
from greenflux.io.calibration_data import load_greenlight_raw_records
from greenflux.simulators.scipy import ScipyIVPOptions


def _calibration_parameters() -> GreenLightCalibrationParameters:
    return GreenLightCalibrationParameters(
        pipe_heat_transfer_multiplier=1.0,
        effective_envelope_u_w_m2_k=2.0,
        ventilation_opening_scale=1.0,
        co2_injection_duty_factor=1.0,
        condensation_multiplier=0.0,
    )


def _ivp_options(method: str, relative_tolerance: float, absolute_tolerance: float) -> ScipyIVPOptions:
    return ScipyIVPOptions(
        method=method,
        relative_tolerance=relative_tolerance,
        absolute_tolerance=absolute_tolerance,
    )


def _time_single_trial(
    *,
    data_root: Path,
    installation: str,
    record_limit: int,
    period_days: float,
    stride_days: float,
    max_periods: int,
    ivp_options: ScipyIVPOptions,
) -> dict[str, object]:
    records = load_greenlight_raw_records(data_root, installation=installation, limit=record_limit)
    start_s = time.perf_counter()
    summary = validate_greenlight_periods(
        records,
        _calibration_parameters(),
        installation=installation,
        period_days=period_days,
        stride_days=stride_days,
        max_periods=max_periods,
        ivp_options=ivp_options,
    )
    elapsed_s = time.perf_counter() - start_s
    return {
        "installation": installation.upper(),
        "ivp_method": ivp_options.method,
        "record_limit": record_limit,
        "max_periods": max_periods,
        "evaluated_periods": len(summary.evaluated_periods),
        "seconds_per_trial": elapsed_s,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Measure one IVP recalibration trial cost")
    parser.add_argument("--data-root", type=Path, default=Path("data/raw/greenlight_led_hps"))
    parser.add_argument("--installation", default="HPS", help="HPS or LED")
    parser.add_argument("--record-limit", type=int, default=4000, help="measured records to load for the slice")
    parser.add_argument("--period-days", type=float, default=1.0)
    parser.add_argument("--stride-days", type=float, default=8.0)
    parser.add_argument("--max-periods", type=int, default=12)
    parser.add_argument("--ivp-method", default="RK45")
    parser.add_argument("--ivp-rtol", type=float, default=1e-6)
    parser.add_argument("--ivp-atol", type=float, default=1e-9)
    args = parser.parse_args()

    payload = _time_single_trial(
        data_root=args.data_root,
        installation=args.installation,
        record_limit=args.record_limit,
        period_days=args.period_days,
        stride_days=args.stride_days,
        max_periods=args.max_periods,
        ivp_options=_ivp_options(args.ivp_method, args.ivp_rtol, args.ivp_atol),
    )
    print(json.dumps(payload, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
