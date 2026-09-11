"""Project-level causal schema: which recorded variable plays which causal role.

A simulation record is a set of physically coupled series, and a correlation between two of them
says nothing about intervention until the roles are written down: what an operator sets
(treatment), what the greenhouse does in response (outcome), what drives both without being set
(confounder), the physical path an intervention travels along (mediator), and what a real
greenhouse never lets anyone measure (hidden). This module writes those roles down once, as data,
so any causal analysis over GreenFlux output starts from the same declared roles rather than from
a column list chosen by hand.

It is the prerequisite for graph-based effect estimation, and it deliberately stops short of
declaring variable-level edges: those belong with the estimator that has to defend them.

Two things the roles carry that a flat export does not:

* ``observable_in_field`` separates what a simulation knows from what a greenhouse reports.
  Leakage, local CO2 mixing and unmeasured dehumidification are exact in a simulation and
  invisible in the field; an analysis that conditions on them has quietly stopped being about
  real data.
* lagged outcomes are confounders. The previous state drives both the controller's next command
  and the next state, so an effect estimated without it absorbs the controller's own feedback.

pandas is imported only when a frame is built (extra: ``greenflux[data]``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from numbers import Real
from typing import Any

from greenflux.analysis._optional import require_pandas

#: The roles a variable may play, in the order :meth:`CausalSchema.names_by_role` reports them.
CAUSAL_ROLES = ("treatment", "outcome", "confounder", "mediator", "hidden")

#: Where a variable is read from on a record. ``time`` supplies derived clock quantities.
CAUSAL_SOURCES = ("state", "inputs", "fluxes", "time")

#: Prefix of the lagged-outcome columns, which are confounders. Reserved for them.
PREVIOUS_PREFIX = "previous_"

#: The frame's clock column. Carries no role, so no variable may take its name.
TIME_COLUMN = "time_s"

_SECONDS_PER_DAY = 86_400.0
_SECONDS_PER_HOUR = 3_600.0


@dataclass(frozen=True, kw_only=True)
class CausalVariable:
    """One column of a causal frame: where it is read, and the causal role it plays."""

    name: str
    source: str
    field: str
    role: str
    observable_in_field: bool = True
    description: str = ""

    def validate(self) -> None:
        if not self.name:
            raise ValueError("causal variable name must be non-empty")
        if self.name == TIME_COLUMN:
            raise ValueError(f"'{TIME_COLUMN}' is the frame's clock column and carries no role")
        if self.name.startswith(PREVIOUS_PREFIX):
            raise ValueError(
                f"'{self.name}': the '{PREVIOUS_PREFIX}' prefix is reserved for lagged outcomes"
            )
        if self.source not in CAUSAL_SOURCES:
            raise ValueError(f"'{self.name}': source must be one of {CAUSAL_SOURCES}")
        if self.role not in CAUSAL_ROLES:
            raise ValueError(f"'{self.name}': role must be one of {CAUSAL_ROLES}")
        if self.role == "hidden" and self.observable_in_field:
            raise ValueError(
                f"'{self.name}': a hidden variable is by definition not observable in the field"
            )
        if self.source == "time" and self.field != "time_of_day_h":
            raise ValueError(f"'{self.name}': the only time-derived field is 'time_of_day_h'")


@dataclass(frozen=True, kw_only=True)
class CausalSchema:
    """The declared causal role of every exported variable."""

    variables: tuple[CausalVariable, ...]
    lagged_outcomes: bool = True

    def validate(self) -> None:
        if not self.variables:
            raise ValueError("a causal schema needs at least one variable")
        seen: set[str] = set()
        for variable in self.variables:
            variable.validate()
            if variable.name in seen:
                raise ValueError(f"duplicate causal variable '{variable.name}'")
            seen.add(variable.name)
        if not any(variable.role == "outcome" for variable in self.variables):
            raise ValueError("a causal schema needs at least one outcome")

    def lagged_names(self) -> tuple[str, ...]:
        """The ``previous_<outcome>`` columns the frame carries, in outcome order."""

        if not self.lagged_outcomes:
            return ()
        return tuple(PREVIOUS_PREFIX + v.name for v in self.variables if v.role == "outcome")

    def roles(self) -> dict[str, str]:
        """Role of every column the frame carries except the clock, lagged outcomes included."""

        roles = {variable.name: variable.role for variable in self.variables}
        roles.update({name: "confounder" for name in self.lagged_names()})
        return roles

    def observable_in_field(self) -> dict[str, bool]:
        """Field observability of every role-bearing column. A lag inherits its outcome's."""

        observable = {variable.name: variable.observable_in_field for variable in self.variables}
        for name in self.lagged_names():
            observable[name] = observable[name[len(PREVIOUS_PREFIX):]]
        return observable

    def names_by_role(self) -> dict[str, tuple[str, ...]]:
        roles = self.roles()
        return {role: tuple(n for n, r in roles.items() if r == role) for role in CAUSAL_ROLES}


def _variable(
    name: str, source: str, role: str, *, observable: bool = True, description: str = ""
) -> CausalVariable:
    return CausalVariable(
        name=name,
        source=source,
        field=name,
        role=role,
        observable_in_field=observable,
        description=description,
    )


DEFAULT_CAUSAL_SCHEMA = CausalSchema(
    variables=(
        # treatments -- what an operator or a controller sets
        _variable("heating_power_w_m2", "inputs", "treatment", description="heating delivered"),
        _variable("roof_opening", "inputs", "treatment", description="roof vent opening fraction"),
        _variable("screen_closure", "inputs", "treatment", description="screen closure fraction"),
        _variable("lighting_power_w_m2", "inputs", "treatment", description="lamp power"),
        _variable("co2_injection_mg_m2_s", "inputs", "treatment", description="CO2 dosing"),
        _variable("dehumidifier_control", "inputs", "treatment", description="dehumidifier command"),
        _variable("fogging_control", "inputs", "treatment", description="fogging command"),
        _variable(
            "forced_ventilation_control", "inputs", "treatment", description="fan command"
        ),
        # outcomes -- the climate the greenhouse produces
        _variable("air_temperature_k", "state", "outcome"),
        _variable("vapour_pressure_pa", "state", "outcome"),
        _variable("co2_mg_m3", "state", "outcome"),
        # confounders -- drive both treatment and outcome without being set
        _variable("outside_temperature_k", "inputs", "confounder"),
        _variable("outside_relative_humidity_percent", "inputs", "confounder"),
        _variable("outside_co2_mg_m3", "inputs", "confounder"),
        _variable("wind_speed_m_s", "inputs", "confounder"),
        _variable("global_radiation_w_m2", "inputs", "confounder"),
        _variable(
            "sky_temperature_k",
            "inputs",
            "confounder",
            observable=False,
            description="normally derived from air temperature and cloudiness, rarely measured",
        ),
        _variable(
            "time_of_day_h",
            "time",
            "confounder",
            description="hour of day from time_s modulo one day; assumes time_s starts at midnight",
        ),
        # mediators -- the physical path from an intervention to the climate
        _variable("heating_w_m2", "fluxes", "mediator", observable=False),
        _variable("lighting_heat_w_m2", "fluxes", "mediator", observable=False),
        _variable("ventilation_exchange_m3_m2_s", "fluxes", "mediator", observable=False),
        _variable("crop_transpiration_kg_m2_s", "fluxes", "mediator", observable=False),
        _variable("crop_co2_exchange_mg_m2_s", "fluxes", "mediator", observable=False),
        _variable("envelope_loss_w_m2", "fluxes", "mediator", observable=False),
        # hidden -- exact in simulation, unmeasurable in a real greenhouse
        _variable(
            "ventilation_leakage_exchange_m3_m2_s",
            "fluxes",
            "hidden",
            observable=False,
            description="infiltration through the envelope",
        ),
        _variable(
            "local_co2_mg_m3",
            "state",
            "hidden",
            observable=False,
            description="CO2 at the dosing point, before mixing into the air node",
        ),
        _variable(
            "dehumidifier_vapour_removed_kg_m2_s",
            "fluxes",
            "hidden",
            observable=False,
            description="water actually removed, as opposed to the command",
        ),
    )
)


def _record_value(variable: CausalVariable, record: Any) -> float:
    if variable.source == "time":
        return (float(record.time_s) % _SECONDS_PER_DAY) / _SECONDS_PER_HOUR
    if variable.source == "fluxes":
        step = getattr(record, "step", None)
        owner = None if step is None else getattr(step, "fluxes", None)
    else:
        owner = getattr(record, variable.source, None)
    if owner is None:
        # a run's first record carries no step, and a forward record carries no fluxes at all: the
        # quantity was never produced, which is missing data rather than zero
        return math.nan
    if not hasattr(owner, variable.field):
        raise ValueError(
            f"'{variable.name}': {type(owner).__name__} has no field '{variable.field}'"
        )
    value = getattr(owner, variable.field)
    if value is None:
        return math.nan
    if not isinstance(value, Real):
        raise ValueError(
            f"'{variable.name}': '{variable.field}' is not a real scalar "
            f"({type(value).__name__})"
        )
    return float(value)


def causal_frame(result: Any, *, schema: CausalSchema | None = None):
    """Export a simulation result as a ``pandas.DataFrame`` with declared causal roles.

    ``result`` is anything exposing ``records`` whose items carry ``time_s``, ``state``,
    ``inputs`` and optionally ``step.fluxes`` -- a ``SimulationResult`` or a ``ForwardResult``. A
    forward result records no fluxes, so its mediator columns are missing throughout.

    One row per record: a ``time_s`` column, one column per schema variable in schema order, then
    one ``previous_<outcome>`` column per outcome when the schema lags them. Roles travel in
    ``frame.attrs["causal_roles"]`` and field observability in
    ``frame.attrs["observable_in_field"]``, so the frame stays self-describing when it is handed
    on. pandas does not promise ``attrs`` survive every transformation; read them first.
    """

    pd = require_pandas()
    schema = DEFAULT_CAUSAL_SCHEMA if schema is None else schema
    schema.validate()
    records = tuple(result.records)
    if not records:
        raise ValueError("cannot build a causal frame from a result with no records")

    columns: dict[str, list[float]] = {TIME_COLUMN: [float(r.time_s) for r in records]}
    for variable in schema.variables:
        columns[variable.name] = [_record_value(variable, record) for record in records]
    frame = pd.DataFrame(columns)
    for name in schema.lagged_names():
        frame[name] = frame[name[len(PREVIOUS_PREFIX):]].shift(1)
    frame.attrs["causal_roles"] = schema.roles()
    frame.attrs["observable_in_field"] = schema.observable_in_field()
    return frame
