"""Project definitions and simulation-management helpers."""

from importlib import import_module

from greenflux.projects.builder import (
    GreenhouseUnitWeatherControls,
    ProjectModelBundle,
    build_greenhouse_unit,
    build_project_model_bundle,
    greenhouse_unit_weather_input_schedule,
    initial_greenhouse_unit_state,
    resolve_project_weather,
    simulate_project_greenhouse_unit,
)
from greenflux.projects.runs import (
    ProjectRunPaths,
    ProjectRunResult,
    ProjectWorkspace,
    default_project_case,
    project_results_dir,
    run_project_greenhouse_unit_case,
    timestamp_run_id,
    write_project_greenhouse_unit_outputs,
)
from greenflux.projects.schema import (
    CO2SourceDefinition,
    CropDefinition,
    EnvelopeBoundaryDefinition,
    EnvelopeDefinition,
    EquipmentDefinition,
    EquipmentInventory,
    GreenhouseCalibrationProfile,
    GreenhouseGeometryDefinition,
    GreenhouseProject,
    HumidityControlDefinition,
    IrrigationDefinition,
    LightingDefinition,
    ScreenDefinition,
    SimulationCaseDefinition,
    SiteDefinition,
    VentilationDefinition,
    WeatherFileDefinition,
)
from greenflux.projects.store import ProjectStore, load_project, save_project


_CALIBRATION_EXPORTS = {
    "ProjectGreenLightCalibrationPaths",
    "ProjectGreenLightCalibrationRun",
    "ProjectGreenLightValidationPaths",
    "ProjectGreenLightValidationRun",
    "calibrate_greenlight_project",
    "project_calibration_dir",
    "project_validation_dir",
    "validate_greenlight_project",
}


def __getattr__(name: str):
    if name in _CALIBRATION_EXPORTS:
        calibration = import_module("greenflux.projects.calibration")
        return getattr(calibration, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

__all__ = [
    "CO2SourceDefinition",
    "CropDefinition",
    "EnvelopeBoundaryDefinition",
    "EnvelopeDefinition",
    "EquipmentDefinition",
    "EquipmentInventory",
    "GreenhouseCalibrationProfile",
    "GreenhouseGeometryDefinition",
    "GreenhouseProject",
    "GreenhouseUnitWeatherControls",
    "HumidityControlDefinition",
    "IrrigationDefinition",
    "LightingDefinition",
    "ProjectGreenLightCalibrationPaths",
    "ProjectGreenLightCalibrationRun",
    "ProjectGreenLightValidationPaths",
    "ProjectGreenLightValidationRun",
    "ProjectModelBundle",
    "ProjectRunPaths",
    "ProjectRunResult",
    "ProjectStore",
    "ProjectWorkspace",
    "ScreenDefinition",
    "SimulationCaseDefinition",
    "SiteDefinition",
    "VentilationDefinition",
    "WeatherFileDefinition",
    "build_greenhouse_unit",
    "build_project_model_bundle",
    "calibrate_greenlight_project",
    "default_project_case",
    "greenhouse_unit_weather_input_schedule",
    "initial_greenhouse_unit_state",
    "load_project",
    "project_calibration_dir",
    "project_results_dir",
    "project_validation_dir",
    "resolve_project_weather",
    "run_project_greenhouse_unit_case",
    "save_project",
    "simulate_project_greenhouse_unit",
    "timestamp_run_id",
    "validate_greenlight_project",
    "write_project_greenhouse_unit_outputs",
]
