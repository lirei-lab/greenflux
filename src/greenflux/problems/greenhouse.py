"""Sequential greenhouse problems built from project definitions."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from statistics import mean

from greenflux.equations.psychrometrics import relative_humidity_from_vapour_pressure
from greenflux.projects import GreenhouseProject, resolve_project_weather
from greenflux.projects.builder import build_greenhouse_unit, initial_greenhouse_unit_state
from greenflux.simulators import SimulationResult, simulate_fixed_step
from greenflux.systems.greenhouse_unit import GreenhouseUnitInputs, GreenhouseUnitState, GreenhouseUnitStep
from greenflux.weather import WeatherDataset


@dataclass(frozen=True)
class GreenhouseAction:
    """Controllable greenhouse inputs for one decision step."""

    roof_opening: float = 0.0
    screen_closure: float = 0.0
    heating_power_w_m2: float = 0.0
    lighting_power_w_m2: float = 0.0
    co2_injection_mg_m2_s: float = 0.0
    vapour_source_kg_m2_s: float = 0.0
    vapour_sink_kg_m2_s: float = 0.0

    def validate(self) -> None:
        if not 0.0 <= self.roof_opening <= 1.0:
            raise ValueError("action.roof_opening must be in [0, 1]")
        if not 0.0 <= self.screen_closure <= 1.0:
            raise ValueError("action.screen_closure must be in [0, 1]")
        for name, value in (
            ("action.heating_power_w_m2", self.heating_power_w_m2),
            ("action.lighting_power_w_m2", self.lighting_power_w_m2),
            ("action.co2_injection_mg_m2_s", self.co2_injection_mg_m2_s),
            ("action.vapour_source_kg_m2_s", self.vapour_source_kg_m2_s),
            ("action.vapour_sink_kg_m2_s", self.vapour_sink_kg_m2_s),
        ):
            if value < 0.0:
                raise ValueError(f"{name} must be non-negative")


ActionSchedule = Callable[[float, GreenhouseUnitState], GreenhouseAction]


@dataclass(frozen=True)
class GreenhouseObservation:
    """Small, stable observation record for objective and benchmark layers."""

    time_s: float
    air_temperature_c: float
    relative_humidity_percent: float
    vapour_pressure_pa: float
    co2_ppm: float
    harvested_dry_kg_m2: float


@dataclass(frozen=True)
class ObjectiveEvaluation:
    name: str
    score: float
    metrics: dict[str, float]


@dataclass(frozen=True)
class GreenhouseObjective:
    """Weighted objective for greenhouse climate and resource use."""

    name: str = "climate_stability"
    target_temperature_c: float | None = 21.0
    target_relative_humidity_percent: float | None = 75.0
    target_co2_ppm: float | None = None
    temperature_scale_c: float = 5.0
    relative_humidity_scale_percent: float = 20.0
    co2_scale_ppm: float = 350.0
    temperature_weight: float = 1.0
    relative_humidity_weight: float = 1.0
    co2_weight: float = 0.0
    heating_energy_weight: float = 0.0
    lighting_energy_weight: float = 0.0

    def validate(self) -> None:
        if not self.name:
            raise ValueError("objective.name must not be empty")
        for name, value in (
            ("temperature_scale_c", self.temperature_scale_c),
            ("relative_humidity_scale_percent", self.relative_humidity_scale_percent),
            ("co2_scale_ppm", self.co2_scale_ppm),
        ):
            if value <= 0.0:
                raise ValueError(f"objective.{name} must be positive")
        for name, value in (
            ("temperature_weight", self.temperature_weight),
            ("relative_humidity_weight", self.relative_humidity_weight),
            ("co2_weight", self.co2_weight),
            ("heating_energy_weight", self.heating_energy_weight),
            ("lighting_energy_weight", self.lighting_energy_weight),
        ):
            if value < 0.0:
                raise ValueError(f"objective.{name} must be non-negative")

    def evaluate(self, result: "GreenhouseProblemResult") -> ObjectiveEvaluation:
        self.validate()
        observations = result.observations
        if not observations:
            raise ValueError("cannot evaluate an empty problem result")
        metrics: dict[str, float] = {}
        terms: list[float] = []
        if self.target_temperature_c is not None and self.temperature_weight:
            value = _mean_squared_scaled_error(
                (obs.air_temperature_c for obs in observations),
                target=self.target_temperature_c,
                scale=self.temperature_scale_c,
            )
            metrics["temperature_mse_scaled"] = value
            terms.append(self.temperature_weight * value)
        if self.target_relative_humidity_percent is not None and self.relative_humidity_weight:
            value = _mean_squared_scaled_error(
                (obs.relative_humidity_percent for obs in observations),
                target=self.target_relative_humidity_percent,
                scale=self.relative_humidity_scale_percent,
            )
            metrics["relative_humidity_mse_scaled"] = value
            terms.append(self.relative_humidity_weight * value)
        if self.target_co2_ppm is not None and self.co2_weight:
            value = _mean_squared_scaled_error(
                (obs.co2_ppm for obs in observations),
                target=self.target_co2_ppm,
                scale=self.co2_scale_ppm,
            )
            metrics["co2_mse_scaled"] = value
            terms.append(self.co2_weight * value)
        heating_kwh_m2 = result.energy_metric("heating_w_m2")
        lighting_kwh_m2 = result.energy_metric("lighting_heat_w_m2")
        metrics["heating_kwh_m2"] = heating_kwh_m2
        metrics["lighting_heat_kwh_m2"] = lighting_kwh_m2
        terms.append(self.heating_energy_weight * heating_kwh_m2)
        terms.append(self.lighting_energy_weight * lighting_kwh_m2)
        score = sum(terms) if terms else 0.0
        return ObjectiveEvaluation(name=self.name, score=score, metrics=metrics)


@dataclass(frozen=True)
class GreenhouseProblem:
    """A reproducible greenhouse question: project, case, objective and inputs."""

    problem_id: str
    project: GreenhouseProject
    case_name: str
    objective: GreenhouseObjective = GreenhouseObjective()
    default_action: GreenhouseAction = GreenhouseAction()
    outside_co2_mg_m3: float = 700.0
    initial_air_temperature_c: float = 20.0
    initial_relative_humidity_percent: float = 70.0
    initial_co2_ppm: float = 400.0
    description: str = ""
    tags: tuple[str, ...] = ()

    def validate(self) -> None:
        if not self.problem_id:
            raise ValueError("problem_id must not be empty")
        self.project.validate()
        self.project.simulation_case(self.case_name).validate()
        self.objective.validate()
        self.default_action.validate()
        if self.outside_co2_mg_m3 < 0.0:
            raise ValueError("outside_co2_mg_m3 must be non-negative")
        if not 0.0 <= self.initial_relative_humidity_percent <= 100.0:
            raise ValueError("initial_relative_humidity_percent must be in [0, 100]")
        if self.initial_co2_ppm < 0.0:
            raise ValueError("initial_co2_ppm must be non-negative")

    def environment(
        self,
        *,
        weather: WeatherDataset | None = None,
        data_root: str = "data/raw",
        project_root: str = ".",
    ) -> "GreenhouseEnvironment":
        self.validate()
        resolved_weather = weather or resolve_project_weather(
            self.project,
            case_name=self.case_name,
            data_root=data_root,
            project_root=project_root,
        )
        return GreenhouseEnvironment(problem=self, weather=resolved_weather)


@dataclass(frozen=True)
class GreenhouseEnvironment:
    """Deterministic environment for a greenhouse problem."""

    problem: GreenhouseProblem
    weather: WeatherDataset

    def initial_state(self) -> GreenhouseUnitState:
        return initial_greenhouse_unit_state(
            self.problem.project,
            air_temperature_c=self.problem.initial_air_temperature_c,
            relative_humidity_percent=self.problem.initial_relative_humidity_percent,
            co2_ppm=self.problem.initial_co2_ppm,
        )

    def inputs_at(self, time_s: float, state: GreenhouseUnitState, action: GreenhouseAction | None = None) -> GreenhouseUnitInputs:
        selected_action = action or self.problem.default_action
        selected_action.validate()
        record = self.weather.record_at(time_s)
        base = record.to_greenhouse_unit_inputs(
            outside_co2_mg_m3=self.problem.outside_co2_mg_m3,
            roof_opening=selected_action.roof_opening,
            screen_closure=selected_action.screen_closure,
            heating_power_w_m2=selected_action.heating_power_w_m2,
            lighting_power_w_m2=selected_action.lighting_power_w_m2,
        )
        return replace(
            base,
            co2_injection_mg_m2_s=selected_action.co2_injection_mg_m2_s,
            vapour_source_kg_m2_s=selected_action.vapour_source_kg_m2_s,
            vapour_sink_kg_m2_s=selected_action.vapour_sink_kg_m2_s,
        )

    def run(
        self,
        *,
        action_schedule: ActionSchedule | None = None,
        initial_state: GreenhouseUnitState | None = None,
    ) -> "GreenhouseProblemResult":
        case = self.problem.project.simulation_case(self.problem.case_name)
        state0 = initial_state or self.initial_state()
        unit = build_greenhouse_unit(self.problem.project)

        def input_schedule(time_s: float, state: GreenhouseUnitState) -> GreenhouseUnitInputs:
            action = action_schedule(time_s, state) if action_schedule is not None else self.problem.default_action
            return self.inputs_at(time_s, state, action)

        simulation = simulate_fixed_step(
            unit,
            initial_state=state0,
            input_schedule=input_schedule,
            start_s=case.start_s,
            stop_s=case.stop_s,
            dt_s=case.dt_s,
        )
        result = GreenhouseProblemResult(problem=self.problem, simulation=simulation)
        return replace(result, objective=self.problem.objective.evaluate(result))


@dataclass(frozen=True)
class GreenhouseProblemResult:
    problem: GreenhouseProblem
    simulation: SimulationResult[GreenhouseUnitState, GreenhouseUnitInputs, GreenhouseUnitStep]
    objective: ObjectiveEvaluation | None = None

    @property
    def observations(self) -> tuple[GreenhouseObservation, ...]:
        return tuple(_observation_from_state(record.time_s, record.state) for record in self.simulation.records)

    @property
    def final_observation(self) -> GreenhouseObservation:
        return self.observations[-1]

    def energy_metric(self, flux_name: str) -> float:
        total_j_m2 = 0.0
        records = self.simulation.records
        for previous, current in zip(records, records[1:]):
            if current.step is None:
                continue
            dt_s = current.time_s - previous.time_s
            flux = getattr(current.step.fluxes, flux_name)
            total_j_m2 += max(0.0, float(flux)) * dt_s
        return total_j_m2 / 3.6e6


def _observation_from_state(time_s: float, state: GreenhouseUnitState) -> GreenhouseObservation:
    temperature_c = state.air_temperature_k - 273.15
    return GreenhouseObservation(
        time_s=time_s,
        air_temperature_c=temperature_c,
        relative_humidity_percent=relative_humidity_from_vapour_pressure(temperature_c, state.vapour_pressure_pa),
        vapour_pressure_pa=state.vapour_pressure_pa,
        co2_ppm=state.co2_mg_m3 / 1.94,
        harvested_dry_kg_m2=state.crop.harvested_mg_m2 / 1.0e6,
    )


def _mean_squared_scaled_error(values, *, target: float, scale: float) -> float:
    errors = tuple(((float(value) - target) / scale) ** 2 for value in values)
    if not errors:
        raise ValueError("cannot score an empty value series")
    return mean(errors)
