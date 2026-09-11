"""The set of sensors a forward run measures through, and what each reading feeds."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from greenflux.sensors.models import SensorModel, SensorReading, SensorState
from greenflux.sensors.seeding import SensorRNGBundle

# slot name -> the channel a sensor in that slot must measure, in the fixed measuring order
_SLOTS = (
    ("air_temperature", "air_temperature_k"),
    ("vapour_pressure", "vapour_pressure_pa"),
    ("co2", "co2_mg_m3"),
)


@dataclass(frozen=True)
class SensorSuiteState:
    """Carry-over for every declared sensor."""

    air_temperature: SensorState | None = None
    vapour_pressure: SensorState | None = None
    co2: SensorState | None = None


@dataclass(frozen=True)
class SensorSample:
    """The readings taken at one control interval; ``None`` where no sensor is declared."""

    air_temperature: SensorReading | None = None
    vapour_pressure: SensorReading | None = None
    co2: SensorReading | None = None

    def sensor_state(self) -> SensorSuiteState:
        return SensorSuiteState(
            **{slot: (None if getattr(self, slot) is None else getattr(self, slot).state)
               for slot, _channel in _SLOTS}
        )


@dataclass(frozen=True, kw_only=True)
class SensorSuite:
    """The sensors a forward run measures through. An empty suite measures nothing."""

    air_temperature: SensorModel | None = None
    vapour_pressure: SensorModel | None = None
    co2: SensorModel | None = None

    def validate(self) -> None:
        for slot, channel in _SLOTS:
            sensor = getattr(self, slot)
            if sensor is None:
                continue
            sensor.validate()
            if sensor.channel != channel:
                raise ValueError(
                    f"the {slot} sensor must measure '{channel}', not '{sensor.channel}'"
                )

    def channels(self) -> tuple[str, ...]:
        return tuple(channel for slot, channel in _SLOTS if getattr(self, slot) is not None)

    @property
    def has_stochastic_stage(self) -> bool:
        return any(
            getattr(self, slot).has_stochastic_stage
            for slot, _channel in _SLOTS
            if getattr(self, slot) is not None
        )

    def initial_state(self) -> SensorSuiteState:
        return SensorSuiteState(
            **{slot: (None if getattr(self, slot) is None else SensorState()) for slot, _ in _SLOTS}
        )

    def measure(
        self,
        state: Any,
        *,
        sensor_state: SensorSuiteState,
        elapsed_s: float,
        dt_s: float,
        rng_bundle: SensorRNGBundle | None,
    ) -> SensorSample:
        """Read every declared sensor once, in a fixed channel order.

        ``state`` is read by channel name -- ``state.air_temperature_k`` and so on -- so this
        package needs no import from ``systems`` and stays below it in the layering.
        """

        readings = {}
        for slot, channel in _SLOTS:
            sensor = getattr(self, slot)
            if sensor is None:
                readings[slot] = None
                continue
            readings[slot] = sensor.measure(
                float(getattr(state, channel)),
                state=getattr(sensor_state, slot) or SensorState(),
                elapsed_s=elapsed_s,
                dt_s=dt_s,
                rng=None if rng_bundle is None else rng_bundle.for_channel(channel),
            )
        return SensorSample(**readings)

    def value_for_control(self, sample: SensorSample, channel: str, true_value: float) -> float:
        """What a controller reads for ``channel``: the measurement if that sensor has the
        ``control`` role, the true state otherwise. A monitor sensor never touches the plant."""

        for slot, slot_channel in _SLOTS:
            if slot_channel != channel:
                continue
            sensor = getattr(self, slot)
            reading = getattr(sample, slot)
            if sensor is not None and sensor.role == "control" and reading is not None:
                return reading.value
            return true_value
        raise ValueError(f"unknown sensor channel '{channel}'")
