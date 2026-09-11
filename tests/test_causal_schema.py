"""The causal schema and the frame it exports.

The frame is built from a real ``GreenhouseUnit`` run rather than a stub, so a default-schema
variable that names a field the unit does not actually record fails here instead of in an
analysis that trusted the export.
"""

import importlib.util
import math
import sys
import unittest
from unittest import mock

from greenflux.analysis.causal_schema import (
    CAUSAL_ROLES,
    DEFAULT_CAUSAL_SCHEMA,
    PREVIOUS_PREFIX,
    CausalSchema,
    CausalVariable,
    causal_frame,
)
from greenflux.constants import celsius_to_kelvin
from greenflux.crop import StagedTomatoCropModel
from greenflux.simulators import simulate_fixed_step
from greenflux.systems.greenhouse_unit import (
    GreenhouseUnit,
    GreenhouseUnitInputs,
    GreenhouseUnitState,
)

HAS_PANDAS = importlib.util.find_spec("pandas") is not None


def _result(n_steps=3):
    unit = GreenhouseUnit()
    state = GreenhouseUnitState(
        air_temperature_k=celsius_to_kelvin(18.0),
        vapour_pressure_pa=1400.0,
        co2_mg_m3=750.0,
        crop=StagedTomatoCropModel().initial_state(),
    )
    return simulate_fixed_step(
        lambda state, inputs, dt_s, time_s: unit.step(state, inputs, dt_s=dt_s, time_s=time_s),
        initial_state=state,
        input_schedule=lambda _time_s, _state: GreenhouseUnitInputs(
            outside_temperature_k=celsius_to_kelvin(8.0),
            outside_relative_humidity_percent=75.0,
            global_radiation_w_m2=250.0,
            heating_power_w_m2=40.0,
            roof_opening=0.1,
        ),
        start_s=0.0,
        stop_s=n_steps * 300.0,
        dt_s=300.0,
    )


def _outcome(name="air_temperature_k"):
    return CausalVariable(name=name, source="state", field=name, role="outcome")


class CausalSchemaValidationTest(unittest.TestCase):
    def test_the_default_schema_is_valid(self):
        DEFAULT_CAUSAL_SCHEMA.validate()

    def test_the_default_schema_populates_every_role(self):
        by_role = DEFAULT_CAUSAL_SCHEMA.names_by_role()
        for role in CAUSAL_ROLES:
            self.assertTrue(by_role[role], msg=f"no '{role}' variable in the default schema")

    def test_a_hidden_variable_cannot_be_field_observable(self):
        with self.assertRaisesRegex(ValueError, "hidden"):
            CausalVariable(
                name="leak", source="fluxes", field="leak", role="hidden", observable_in_field=True
            ).validate()

    def test_an_unknown_role_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "role"):
            CausalVariable(name="x", source="state", field="x", role="instrument").validate()

    def test_an_unknown_source_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "source"):
            CausalVariable(name="x", source="weather", field="x", role="confounder").validate()

    def test_the_lag_prefix_is_reserved(self):
        with self.assertRaisesRegex(ValueError, "reserved"):
            CausalVariable(
                name=PREVIOUS_PREFIX + "x", source="state", field="x", role="confounder"
            ).validate()

    def test_the_clock_column_name_is_reserved(self):
        with self.assertRaisesRegex(ValueError, "clock"):
            CausalVariable(name="time_s", source="time", field="time_of_day_h", role="confounder").validate()

    def test_duplicate_names_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "duplicate"):
            CausalSchema(variables=(_outcome(), _outcome())).validate()

    def test_a_schema_without_an_outcome_is_rejected(self):
        schema = CausalSchema(
            variables=(
                CausalVariable(name="roof_opening", source="inputs", field="roof_opening", role="treatment"),
            )
        )
        with self.assertRaisesRegex(ValueError, "outcome"):
            schema.validate()

    def test_lags_are_confounders_and_inherit_observability(self):
        roles = DEFAULT_CAUSAL_SCHEMA.roles()
        observable = DEFAULT_CAUSAL_SCHEMA.observable_in_field()
        for name in DEFAULT_CAUSAL_SCHEMA.lagged_names():
            self.assertEqual(roles[name], "confounder")
            self.assertEqual(observable[name], observable[name[len(PREVIOUS_PREFIX):]])

    def test_lags_can_be_switched_off(self):
        schema = CausalSchema(variables=(_outcome(),), lagged_outcomes=False)
        self.assertEqual(schema.lagged_names(), ())
        self.assertEqual(schema.roles(), {"air_temperature_k": "outcome"})


@unittest.skipUnless(HAS_PANDAS, "pandas (greenflux[data]) is not installed")
class CausalFrameTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = _result()
        cls.frame = causal_frame(cls.result)

    def test_one_row_per_record(self):
        self.assertEqual(len(self.frame), len(self.result.records))

    def test_columns_are_the_clock_then_the_schema_then_the_lags(self):
        expected = [
            "time_s",
            *(variable.name for variable in DEFAULT_CAUSAL_SCHEMA.variables),
            *DEFAULT_CAUSAL_SCHEMA.lagged_names(),
        ]
        self.assertEqual(list(self.frame.columns), expected)

    def test_every_column_but_the_clock_carries_a_role(self):
        roles = self.frame.attrs["causal_roles"]
        self.assertEqual(set(roles), set(self.frame.columns) - {"time_s"})
        self.assertLessEqual(set(roles.values()), set(CAUSAL_ROLES))
        self.assertEqual(roles["heating_power_w_m2"], "treatment")
        self.assertEqual(roles["air_temperature_k"], "outcome")
        self.assertEqual(roles["previous_air_temperature_k"], "confounder")

    def test_outcomes_are_the_recorded_state(self):
        for index, record in enumerate(self.result.records):
            self.assertEqual(self.frame["co2_mg_m3"].iloc[index], record.state.co2_mg_m3)
            self.assertEqual(
                self.frame["air_temperature_k"].iloc[index], record.state.air_temperature_k
            )

    def test_treatments_are_the_recorded_inputs(self):
        for index, record in enumerate(self.result.records):
            self.assertEqual(self.frame["roof_opening"].iloc[index], record.inputs.roof_opening)

    def test_mediators_are_missing_where_no_step_produced_fluxes(self):
        column = self.frame["ventilation_exchange_m3_m2_s"]
        self.assertIsNone(self.result.records[0].step)
        self.assertTrue(math.isnan(column.iloc[0]))
        self.assertTrue(all(math.isfinite(value) for value in column.iloc[1:]))

    def test_a_previous_outcome_is_the_prior_row(self):
        current = self.frame["air_temperature_k"]
        previous = self.frame["previous_air_temperature_k"]
        self.assertTrue(math.isnan(previous.iloc[0]))
        for index in range(1, len(self.frame)):
            self.assertEqual(previous.iloc[index], current.iloc[index - 1])

    def test_hidden_variables_are_never_marked_field_observable(self):
        observable = self.frame.attrs["observable_in_field"]
        for name in DEFAULT_CAUSAL_SCHEMA.names_by_role()["hidden"]:
            self.assertFalse(observable[name], msg=name)

    def test_time_of_day_wraps_at_midnight(self):
        hours = self.frame["time_of_day_h"]
        for index, record in enumerate(self.result.records):
            self.assertAlmostEqual(hours.iloc[index], (record.time_s % 86_400.0) / 3_600.0)

    def test_a_schema_naming_a_field_the_record_lacks_is_rejected(self):
        schema = CausalSchema(
            variables=(
                _outcome(),
                CausalVariable(name="not_a_field", source="inputs", field="not_a_field", role="treatment"),
            )
        )
        with self.assertRaisesRegex(ValueError, "not_a_field"):
            causal_frame(self.result, schema=schema)

    def test_a_non_scalar_field_is_rejected_rather_than_flattened(self):
        schema = CausalSchema(
            variables=(_outcome(), CausalVariable(name="crop", source="state", field="crop", role="confounder"))
        )
        with self.assertRaisesRegex(ValueError, "not a real scalar"):
            causal_frame(self.result, schema=schema)


class MissingPandasTest(unittest.TestCase):
    def test_the_install_hint_names_the_extra(self):
        result = _result(n_steps=1)
        with mock.patch.dict(sys.modules, {"pandas": None}):
            with self.assertRaisesRegex(ImportError, r"greenflux\[data\]"):
                causal_frame(result)


if __name__ == "__main__":
    unittest.main()
