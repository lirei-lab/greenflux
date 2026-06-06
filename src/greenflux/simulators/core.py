"""Generic fixed-step simulation utilities."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Generic, Protocol, TypeVar


StateT = TypeVar("StateT")
InputsT = TypeVar("InputsT")
StepT = TypeVar("StepT")

InputSchedule = Callable[[float, StateT], InputsT]


class ModelProtocol(Protocol[StateT, InputsT, StepT]):
    """Protocol for explicit models that expose a ``step`` method."""

    def step(self, state: StateT, inputs: InputsT, *, dt_s: float, time_s: float = 0.0) -> StepT:
        ...


Stepper = Callable[[StateT, InputsT, float, float], StepT]


@dataclass(frozen=True)
class SimulationRecord(Generic[StateT, InputsT, StepT]):
    time_s: float
    state: StateT
    inputs: InputsT
    step: StepT | None = None


@dataclass(frozen=True)
class SimulationResult(Generic[StateT, InputsT, StepT]):
    records: tuple[SimulationRecord[StateT, InputsT, StepT], ...]
    diagnostics: dict[str, object] = field(default_factory=dict)

    @property
    def initial_state(self) -> StateT:
        return self.records[0].state

    @property
    def final_state(self) -> StateT:
        return self.records[-1].state

    @property
    def times_s(self) -> tuple[float, ...]:
        return tuple(record.time_s for record in self.records)

    def states(self) -> tuple[StateT, ...]:
        return tuple(record.state for record in self.records)

    def steps(self) -> tuple[StepT, ...]:
        return tuple(record.step for record in self.records[1:] if record.step is not None)


def _model_stepper(model: ModelProtocol[StateT, InputsT, StepT]) -> Stepper[StateT, InputsT, StepT]:
    return lambda state, inputs, dt_s, time_s: model.step(state, inputs, dt_s=dt_s, time_s=time_s)


def _extract_state(step: StepT) -> StateT:
    if not hasattr(step, "state"):
        raise TypeError("step result must expose a 'state' attribute")
    return getattr(step, "state")


def simulate_fixed_step(
    model_or_stepper: ModelProtocol[StateT, InputsT, StepT] | Stepper[StateT, InputsT, StepT],
    *,
    initial_state: StateT,
    input_schedule: InputSchedule[StateT, InputsT],
    start_s: float,
    stop_s: float,
    dt_s: float,
) -> SimulationResult[StateT, InputsT, StepT]:
    """Run a deterministic explicit fixed-step simulation.

    The model may be an object with ``step(state, inputs, dt_s=..., time_s=...)``
    or a callable ``stepper(state, inputs, dt_s, time_s)``. Step results are
    expected to expose a ``state`` attribute, matching the package-wide
    ``Parameters/State/Inputs/Fluxes/StepResult`` convention.
    """

    if dt_s <= 0:
        raise ValueError("dt_s must be positive")
    if stop_s < start_s:
        raise ValueError("stop_s must be greater than or equal to start_s")

    if callable(model_or_stepper) and not hasattr(model_or_stepper, "step"):
        stepper = model_or_stepper
    else:
        stepper = _model_stepper(model_or_stepper)  # type: ignore[arg-type]

    time_s = start_s
    state = initial_state
    records: list[SimulationRecord[StateT, InputsT, StepT]] = [
        SimulationRecord(time_s=time_s, state=state, inputs=input_schedule(time_s, state), step=None)
    ]
    while time_s < stop_s:
        step_dt = min(dt_s, stop_s - time_s)
        inputs = input_schedule(time_s, state)
        step = stepper(state, inputs, step_dt, time_s)
        state = _extract_state(step)
        time_s += step_dt
        records.append(SimulationRecord(time_s=time_s, state=state, inputs=inputs, step=step))

    return SimulationResult(records=tuple(records))
