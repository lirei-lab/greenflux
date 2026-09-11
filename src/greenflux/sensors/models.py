"""Observation model for one measured climate channel."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from greenflux.sensors.effects import (
    availability_stage,
    calibration_stage,
    lag_stage,
    noise_stage,
    quantization_stage,
    range_stage,
)

#: The climate channels a sensor may measure, named for the state field each reads.
SENSOR_CHANNELS = ("air_temperature_k", "vapour_pressure_pa", "co2_mg_m3")

#: ``monitor`` records a measurement and leaves control on the true state; ``control`` feeds the
#: measurement back into the controller, so an error in it moves the plant.
SENSOR_ROLES = ("monitor", "control")


@dataclass(frozen=True)
class SensorState:
    """Carry-over for the stateful stages. Not part of the ODE state vector."""

    lagged_value: float | None = None
    last_valid_value: float | None = None


@dataclass(frozen=True)
class SensorReading:
    """One measurement, with the ground truth it was taken from and its error."""

    value: float
    state: SensorState
    valid: bool
    true_value: float
    error: float
    frozen: bool


@dataclass(frozen=True, kw_only=True)
class SensorModel:
    """Observation model for one measured channel; a default instance is the identity map.

    ``bias``, ``resolution`` and the range bounds are in the unit of ``channel`` -- K, Pa or
    mg/m3 -- which is why they carry no unit suffix: the alternative is three mutually exclusive
    field sets. ``validate`` is where the pairing is checked.
    """

    channel: str
    role: str = "monitor"
    time_constant_s: float = 0.0
    gain: float = 1.0
    bias: float = 0.0
    drift_per_hour: float = 0.0
    drift_onset_hour: float = 0.0
    noise_sigma: float = 0.0
    resolution: float = 0.0
    range_min: float | None = None
    range_max: float | None = None
    dropout_probability: float = 0.0
    freeze_onset_hour: float | None = None

    def validate(self) -> None:
        if self.channel not in SENSOR_CHANNELS:
            raise ValueError(f"sensor channel must be one of {SENSOR_CHANNELS}")
        if self.role not in SENSOR_ROLES:
            raise ValueError(f"sensor role must be one of {SENSOR_ROLES}")
        for name in ("time_constant_s", "gain", "bias", "drift_per_hour", "drift_onset_hour",
                     "noise_sigma", "resolution", "dropout_probability"):
            if not math.isfinite(getattr(self, name)):
                raise ValueError(f"{self.channel}: {name} must be finite")
        for name in ("time_constant_s", "noise_sigma", "resolution", "drift_onset_hour"):
            if getattr(self, name) < 0.0:
                raise ValueError(f"{self.channel}: {name} must be non-negative")
        if not 0.0 <= self.dropout_probability < 1.0:
            raise ValueError(f"{self.channel}: dropout_probability must be in [0, 1)")
        if self.freeze_onset_hour is not None and self.freeze_onset_hour < 0.0:
            raise ValueError(f"{self.channel}: freeze_onset_hour must be non-negative")
        if (
            self.range_min is not None
            and self.range_max is not None
            and self.range_min > self.range_max
        ):
            raise ValueError(f"{self.channel}: range_min must not exceed range_max")

    @property
    def has_stochastic_stage(self) -> bool:
        return self.noise_sigma > 0.0 or self.dropout_probability > 0.0

    def measure(
        self,
        true_value: float,
        *,
        state: SensorState,
        elapsed_s: float,
        dt_s: float,
        rng: np.random.Generator | None,
    ) -> SensorReading:
        """Apply the chain -- lag, calibration, noise, quantization, range, availability."""

        lagged = lag_stage(
            true_value,
            previous_lagged=state.lagged_value,
            time_constant_s=self.time_constant_s,
            dt_s=dt_s,
        )
        value = calibration_stage(
            lagged,
            gain=self.gain,
            bias=self.bias,
            drift_per_hour=self.drift_per_hour,
            drift_onset_hour=self.drift_onset_hour,
            elapsed_s=elapsed_s,
        )
        value = noise_stage(value, sigma=self.noise_sigma, rng=rng)
        value = quantization_stage(value, resolution=self.resolution)
        value = range_stage(value, range_min=self.range_min, range_max=self.range_max)
        value, valid, frozen, last_valid = availability_stage(
            value,
            last_valid=state.last_valid_value,
            dropout_probability=self.dropout_probability,
            freeze_onset_hour=self.freeze_onset_hour,
            elapsed_s=elapsed_s,
            rng=rng,
        )
        return SensorReading(
            value=value,
            state=SensorState(lagged_value=lagged, last_valid_value=last_valid),
            valid=valid,
            true_value=true_value,
            error=value - true_value,
            frozen=frozen,
        )
