"""Validated user-facing configuration models."""

from __future__ import annotations

from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from greenflux.crop.fruit_development import FruitDevelopmentParameters
from greenflux.crop.parameters import TomatoCropParameters
from greenflux.systems.greenhouse_unit import GreenhouseUnitParameters


try:
    from pydantic import BaseModel, Field, model_validator

    PYDANTIC_AVAILABLE = True
except (ImportError, ModuleNotFoundError):
    BaseModel = object  # type: ignore[assignment]
    Field = None  # type: ignore[assignment]
    PYDANTIC_AVAILABLE = False


@dataclass(frozen=True)
class SimulationConfig:
    start_s: float = 0.0
    stop_s: float = 86400.0
    dt_s: float = 300.0

    def validate(self) -> None:
        if self.stop_s < self.start_s:
            raise ValueError("stop_s must be greater than or equal to start_s")
        if self.dt_s <= 0:
            raise ValueError("dt_s must be positive")


@dataclass(frozen=True)
class GreenhouseUnitConfig:
    floor_area_m2: float = 1.4e4
    height_m: float = 4.0
    envelope_u_w_m2_k: float = 5.5

    def validate(self) -> None:
        if self.floor_area_m2 <= 0:
            raise ValueError("floor_area_m2 must be positive")
        if self.height_m <= 0:
            raise ValueError("height_m must be positive")
        if self.envelope_u_w_m2_k < 0:
            raise ValueError("envelope_u_w_m2_k must be non-negative")

    def to_parameters(self) -> GreenhouseUnitParameters:
        self.validate()
        return GreenhouseUnitParameters(
            floor_area_m2=self.floor_area_m2,
            height_m=self.height_m,
            envelope_u_w_m2_k=self.envelope_u_w_m2_k,
        )


@dataclass(frozen=True)
class TomatoCropConfig:
    parameters: TomatoCropParameters = field(default_factory=TomatoCropParameters)
    fruit_development: FruitDevelopmentParameters = field(default_factory=FruitDevelopmentParameters)

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "TomatoCropConfig":
        crop_mapping = dict(mapping)
        fruit_mapping = dict(crop_mapping.pop("fruit_development", {}))
        return cls(
            parameters=_dataclass_from_mapping(TomatoCropParameters, crop_mapping),
            fruit_development=_dataclass_from_mapping(FruitDevelopmentParameters, fruit_mapping),
        )

    def validate(self) -> None:
        if self.parameters.lai_max <= 0:
            raise ValueError("crop.parameters.lai_max must be positive")
        if self.parameters.specific_leaf_area_m2_mg <= 0:
            raise ValueError("crop.parameters.specific_leaf_area_m2_mg must be positive")
        if self.fruit_development.n_dev <= 0:
            raise ValueError("crop.fruit_development.n_dev must be positive")


@dataclass(frozen=True)
class GreenhouseScenarioConfig:
    simulation: SimulationConfig = field(default_factory=SimulationConfig)
    greenhouse_unit: GreenhouseUnitConfig = field(default_factory=GreenhouseUnitConfig)
    crop: TomatoCropConfig = field(default_factory=TomatoCropConfig)

    @classmethod
    def from_mapping(cls, mapping: dict[str, Any]) -> "GreenhouseScenarioConfig":
        return cls(
            simulation=_dataclass_from_mapping(SimulationConfig, dict(mapping.get("simulation", {}))),
            greenhouse_unit=_dataclass_from_mapping(GreenhouseUnitConfig, dict(mapping.get("greenhouse_unit", {}))),
            crop=TomatoCropConfig.from_mapping(dict(mapping.get("crop", {}))),
        )

    def validate(self) -> None:
        self.simulation.validate()
        self.greenhouse_unit.validate()
        self.crop.validate()


def _dataclass_from_mapping(model_type, mapping: dict[str, Any]):
    allowed = {field.name for field in fields(model_type)}
    unknown = set(mapping) - allowed
    if unknown:
        joined = ", ".join(sorted(unknown))
        raise ValueError(f"Unknown fields for {model_type.__name__}: {joined}")
    return model_type(**mapping)


def _load_toml(path: Path) -> dict[str, Any]:
    try:
        import tomllib
    except ModuleNotFoundError:
        try:
            import tomli as tomllib
        except ModuleNotFoundError as exc:
            raise ModuleNotFoundError("Install tomli on Python 3.10 to load TOML scenario files") from exc
    with path.open("rb") as handle:
        return tomllib.load(handle)


def _load_yaml(path: Path) -> dict[str, Any]:
    try:
        import yaml
    except ModuleNotFoundError as exc:
        raise ModuleNotFoundError("Install greenflux[scenarios] to load YAML scenario files") from exc
    with path.open("r", encoding="utf-8") as handle:
        data = yaml.safe_load(handle)
    return {} if data is None else data


def load_scenario_config(path: str | Path) -> GreenhouseScenarioConfig:
    """Load a greenhouse scenario configuration from TOML or YAML."""

    config_path = Path(path)
    suffix = config_path.suffix.lower()
    if suffix == ".toml":
        data = _load_toml(config_path)
    elif suffix in {".yaml", ".yml"}:
        data = _load_yaml(config_path)
    else:
        raise ValueError("Scenario files must use .toml, .yaml or .yml")
    config = GreenhouseScenarioConfig.from_mapping(data)
    config.validate()
    return config


if PYDANTIC_AVAILABLE:

    class SimulationSettings(BaseModel):
        start_s: float = 0.0
        stop_s: float = 86400.0
        dt_s: float = Field(default=300.0, gt=0)

        @model_validator(mode="after")
        def validate_window(self) -> "SimulationSettings":
            if self.stop_s < self.start_s:
                raise ValueError("stop_s must be greater than or equal to start_s")
            return self

        def to_config(self) -> SimulationConfig:
            return SimulationConfig(start_s=self.start_s, stop_s=self.stop_s, dt_s=self.dt_s)

    class GreenhouseUnitSettings(BaseModel):
        floor_area_m2: float = Field(default=1.4e4, gt=0)
        height_m: float = Field(default=4.0, gt=0)
        envelope_u_w_m2_k: float = Field(default=5.5, ge=0)

        def to_config(self) -> GreenhouseUnitConfig:
            return GreenhouseUnitConfig(
                floor_area_m2=self.floor_area_m2,
                height_m=self.height_m,
                envelope_u_w_m2_k=self.envelope_u_w_m2_k,
            )

else:
    SimulationSettings = None
    GreenhouseUnitSettings = None


__all__ = [
    "GreenhouseScenarioConfig",
    "GreenhouseUnitConfig",
    "GreenhouseUnitSettings",
    "PYDANTIC_AVAILABLE",
    "SimulationConfig",
    "SimulationSettings",
    "TomatoCropConfig",
    "load_scenario_config",
]
