"""GreenLight measured-replay validation -- the stable import surface.

This module was 2702 lines across four responsibilities. It is now a facade: the implementation
lives in greenlight_types, greenlight_replay, greenlight_calibration, greenlight_metrics and
greenlight_reports, and this file re-exports it.

The facade exists because 103 files import from here. Splitting without it would have touched all
of them and put the validated path at risk for a cosmetic gain; splitting behind it made the risk
"did the move preserve behaviour", which the replay byte-stability test answers directly.

Import the focused module when you are working inside one. Import this one when you just want the
validated path.
"""

from __future__ import annotations

from greenflux.analysis.greenlight_metrics import (
    _metrics,
    _metrics_objective_score,
    _regime_objective_score,
    _regime_samples,
    _residual_objective_score,
    greenlight_dynamic_metrics,
    greenlight_regime_metrics,
    greenlight_regime_sample_counts,
)

from greenflux.analysis.greenlight_types import (
    GreenLightCalibrationObjective,
    GreenLightCalibrationParameters,
    GreenLightCalibrationSplitResult,
    GreenLightFidelityTargets,
    GreenLightHumidityControlCommand,
    GreenLightHumidityControlInferenceSample,
    GreenLightIVPDriftCheck,
    GreenLightReplayCalibrationResult,
    GreenLightResidualAttributionSample,
    GreenLightResidualStats,
    GreenLightResidualSummary,
    GreenLightSimulationSample,
    GreenLightValidationResult,
    _defined,
    _fraction,
    _humidity_controls_by_time,
    _required,
    greenlight_residual_attribution,
    greenlight_residual_summary,
    infer_greenlight_humidity_control_schedule,
    load_greenlight_humidity_control_schedule,
)

from greenflux.analysis.greenlight_replay import (
    GREENLIGHT_CO2_CAPACITY_MG_M2_S,
    GREENLIGHT_CO2_TANK_CAPACITY_MG_S,
    GREENLIGHT_FLOOR_AREA_M2,
    IVP_DRIFT_RMSE_REL_TOL,
    _co2_replay_signal,
    _co2_setpoint_dose_mg_m2_s,
    _cover_condensation_kg_m2_s,
    _greenlight_oos_mean_rmse,
    _greenlight_open_loop_param_kwargs,
    _greenlight_pipe_heating_w_m2,
    _inputs_from_record,
    _project_with_greenlight_calibration,
    _record_has_replay_fields,
    _sample_from_state,
    build_greenlight_project,
    greenlight_ivp_drift_check,
    simulate_greenlight_open_loop,
)

from greenflux.analysis.greenlight_calibration import (
    _co2_mixing_candidate_fields,
    _cover_condensation_candidate_fields,
    _cover_condensation_envelope_candidate_fields,
    _greenlight_parameters_from_dict,
    _greenlight_parameters_payload,
    _refine_environment_parameters_with_scipy,
    _require_candidates,
    _require_co2_mixing_candidates,
    _require_cover_condensation_candidates,
    calibrate_and_validate_greenlight,
    calibrate_greenlight_environment,
    calibrate_greenlight_parameters,
    calibrate_greenlight_replay,
    choose_climate_parameters,
    choose_co2_injection_duty_factor,
    choose_condensation_multiplier,
    choose_effective_envelope_u,
    choose_pipe_heat_transfer_multiplier,
    filter_greenlight_replay_records,
    split_calibration_records,
    validate_greenlight_with_parameters,
)

from greenflux.analysis.greenlight_reports import (
    _append_dynamic_metrics_table,
    _append_humidity_control_inference_table,
    _append_regime_metrics_table,
    _append_residual_attribution_table,
    _metrics_payload,
    _write_comparison_plot,
    _write_humidity_control_inference_csv,
    _write_replay_calibration_report,
    _write_report,
    _write_residuals_csv,
    _write_samples_csv,
    write_greenlight_calibration_split_report,
    write_greenlight_replay_calibration_outputs,
    write_greenlight_validation_outputs,
)


__all__ = [
    "GREENLIGHT_CO2_CAPACITY_MG_M2_S",
    "GREENLIGHT_FLOOR_AREA_M2",
    "IVP_DRIFT_RMSE_REL_TOL",
    "GreenLightCalibrationParameters",
    "GreenLightCalibrationSplitResult",
    "GreenLightCalibrationObjective",
    "GreenLightIVPDriftCheck",
    "GreenLightReplayCalibrationResult",
    "GreenLightHumidityControlCommand",
    "GreenLightHumidityControlInferenceSample",
    "GreenLightResidualAttributionSample",
    "GreenLightResidualStats",
    "GreenLightResidualSummary",
    "GreenLightSimulationSample",
    "GreenLightValidationResult",
    "GreenLightFidelityTargets",
    "build_greenlight_project",
    "greenlight_ivp_drift_check",
    "calibrate_and_validate_greenlight",
    "calibrate_greenlight_environment",
    "calibrate_greenlight_parameters",
    "calibrate_greenlight_replay",
    "choose_climate_parameters",
    "choose_co2_injection_duty_factor",
    "choose_condensation_multiplier",
    "choose_effective_envelope_u",
    "choose_pipe_heat_transfer_multiplier",
    "filter_greenlight_replay_records",
    "greenlight_dynamic_metrics",
    "greenlight_regime_metrics",
    "greenlight_regime_sample_counts",
    "infer_greenlight_humidity_control_schedule",
    "load_greenlight_humidity_control_schedule",
    "greenlight_residual_attribution",
    "greenlight_residual_summary",
    "simulate_greenlight_open_loop",
    "split_calibration_records",
    "validate_greenlight_with_parameters",
    "write_greenlight_calibration_split_report",
    "write_greenlight_replay_calibration_outputs",
    "write_greenlight_validation_outputs",
]
