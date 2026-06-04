"""Calibration data sources and coefficient-audit metadata."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class CalibrationDataSource:
    name: str
    url: str
    source_type: str
    crop: str
    system_scope: str
    variables: tuple[str, ...]
    recommended_use: str
    doi: str | None = None
    notes: str = ""


@dataclass(frozen=True)
class HardcodedCoefficientFinding:
    path: str
    location: str
    category: str
    status: str
    recommendation: str


KNOWN_CALIBRATION_DATA_SOURCES: tuple[CalibrationDataSource, ...] = (
    CalibrationDataSource(
        name="Autonomous Greenhouse Challenge, Second Edition (2019)",
        url="https://research.wur.nl/en/datasets/autonomous-greenhouse-challenge-second-edition-2019/",
        doi="10.4121/uuid:88d22c60-21b3-4ea8-90db-20249a5be2a7",
        source_type="greenhouse experiment",
        crop="cherry tomato",
        system_scope="climate, irrigation, actuators, setpoints, resources, crop, quality, root zone",
        variables=(
            "outdoor climate",
            "indoor climate",
            "irrigation",
            "actuator status",
            "setpoints",
            "energy",
            "electricity",
            "co2",
            "harvest",
            "crop measurements",
            "root-zone slab",
        ),
        recommended_use="Primary greenhouse calibration target for climate, crop, resource use, and controller behavior.",
        notes="Six-month high-tech glasshouse cherry tomato production in WUR Bleiswijk compartments.",
    ),
    CalibrationDataSource(
        name="GreenLight LED/HPS evaluation data",
        url="https://research.wur.nl/en/datasets/data-from-greenlight-an-open-source-model-for-greenhouses-with-su/",
        doi="10.4121/78968e1b-eaea-4f37-89f9-2b98ba3ed865",
        source_type="greenhouse model validation data",
        crop="tomato",
        system_scope="outdoor weather, indoor climate, lighting/control actions",
        variables=("weather", "indoor climate", "HPS controls", "LED controls", "energy simulations"),
        recommended_use="Benchmark for supplemental lighting, indoor climate, and heat-demand validation.",
        notes="Includes data used by Katzin et al. for HPS and LED toplight installations.",
    ),
    CalibrationDataSource(
        name="GreenLight model repository",
        url="https://github.com/davkat1/GreenLight",
        source_type="reference model",
        crop="tomato",
        system_scope="greenhouse climate, crop, lighting, energy",
        variables=("model structure", "state definitions", "parameters", "example simulations"),
        recommended_use="Reference equations and model-structure comparison against a mature open greenhouse model.",
        notes="Use as architectural/model reference, not as a replacement for measured data.",
    ),
    CalibrationDataSource(
        name="PCSE/WOFOST",
        url="https://pcse.readthedocs.io/en/stable/",
        source_type="crop model framework",
        crop="multi-crop",
        system_scope="crop, soil, weather, agromanagement",
        variables=("weather", "soil", "agromanagement", "phenology", "respiration", "evapotranspiration"),
        recommended_use="Crop-process validation and comparison for phenology, biomass partitioning, and ET components.",
        notes="Useful for crop-side tests; it is not greenhouse climate data.",
    ),
    CalibrationDataSource(
        name="AquaCrop-OSPy",
        url="https://github.com/aquacropos/aquacrop",
        source_type="crop-water model",
        crop="multi-crop",
        system_scope="crop water productivity, soil water balance",
        variables=("weather", "crop", "soil", "initial water content", "water productivity"),
        recommended_use="Root-zone water balance and water-stress cross-checks.",
        notes="Open Python implementation that mirrors most AquaCrop-OS v7.1 features.",
    ),
    CalibrationDataSource(
        name="DSSAT",
        url="https://dssat.net/",
        source_type="crop modeling ecosystem",
        crop="multi-crop",
        system_scope="crop modules, management, calibration/evaluation data",
        variables=("crop parameters", "experiments", "management", "weather", "soil"),
        recommended_use="External crop-model comparison for parameter estimation and multi-crop extension planning.",
        notes="Good reference for crop-model calibration workflow and minimum data requirements.",
    ),
    CalibrationDataSource(
        name="NASA POWER",
        url="https://power.larc.nasa.gov/docs/services/api/temporal/daily/",
        source_type="weather forcing",
        crop="any",
        system_scope="solar and meteorological time series",
        variables=("solar radiation", "temperature", "pressure", "humidity", "wind"),
        recommended_use="Weather forcing where site weather stations are unavailable; not enough by itself for greenhouse calibration.",
        notes="Daily API supports JSON, CSV, NetCDF, ASCII, and ICASA formats.",
    ),
    CalibrationDataSource(
        name="Climate.OneBuilding EPW weather files",
        url="https://climate.onebuilding.org/",
        source_type="weather forcing",
        crop="any",
        system_scope="typical meteorological year and building-simulation weather files",
        variables=("EPW", "design conditions", "radiation", "temperature", "humidity", "wind"),
        recommended_use="Scenario forcing and design-weather studies, especially when comparing against EnergyPlus-style workflows.",
        notes="Typical-year files are useful for scenarios but are not measured greenhouse calibration traces.",
    ),
)


HARDCODED_COEFFICIENT_AUDIT: tuple[HardcodedCoefficientFinding, ...] = (
    HardcodedCoefficientFinding(
        path="src/greenflux/systems/greenhouse_1.py",
        location="Greenhouse1EmpiricalCoefficients",
        category="calibratable greenhouse heuristic",
        status="parameterized",
        recommendation="Fit these values against greenhouse climate/resource data before claiming fidelity.",
    ),
    HardcodedCoefficientFinding(
        path="src/greenflux/scenarios/tomato.py",
        location="_par_from_inputs",
        category="calibratable crop-radiation conversion",
        status="open",
        recommendation="Move PAR conversion, lamp PAR, and canopy extinction into a scenario/crop radiation config.",
    ),
    HardcodedCoefficientFinding(
        path="src/greenflux/systems/examples.py",
        location="GreenhouseExampleConfig and aggregate step equations",
        category="scenario preset and aggregate heuristic",
        status="open",
        recommendation="Split scenario defaults from empirical coefficients and expose them in typed config presets.",
    ),
    HardcodedCoefficientFinding(
        path="src/greenflux/flows/*.py and src/greenflux/equations/*.py",
        location="module constants and correlation defaults",
        category="physical/correlation constant",
        status="acceptable",
        recommendation="Keep physical constants local, but document correlation domains and expose uncertain coefficients as parameters.",
    ),
)


def data_sources_for_crop(crop: str) -> tuple[CalibrationDataSource, ...]:
    crop_key = crop.strip().lower()
    return tuple(source for source in KNOWN_CALIBRATION_DATA_SOURCES if source.crop.lower() in {crop_key, "any", "multi-crop"})


def data_sources_by_type(source_type: str) -> tuple[CalibrationDataSource, ...]:
    type_key = source_type.strip().lower()
    return tuple(source for source in KNOWN_CALIBRATION_DATA_SOURCES if source.source_type.lower() == type_key)


__all__ = [
    "CalibrationDataSource",
    "HARDCODED_COEFFICIENT_AUDIT",
    "HardcodedCoefficientFinding",
    "KNOWN_CALIBRATION_DATA_SOURCES",
    "data_sources_by_type",
    "data_sources_for_crop",
]
