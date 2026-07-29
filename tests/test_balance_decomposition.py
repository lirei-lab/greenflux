"""Tests for per-term greenhouse-unit balance decomposition."""

import unittest

from greenflux.analysis.balance_decomposition import (
    aggregate_balance_decompositions,
    decompose_greenhouse_unit_balance,
)
from greenflux.constants import celsius_to_kelvin
from greenflux.equations.psychrometrics import water_vapour_pressure
from greenflux.systems.greenhouse_unit import (
    GreenhouseUnit,
    GreenhouseUnitInputs,
    GreenhouseUnitParameters,
    GreenhouseUnitState,
)
from greenflux.crop.model import StagedTomatoCropModel


def _initial_state(unit: GreenhouseUnit) -> GreenhouseUnitState:
    return GreenhouseUnitState(
        air_temperature_k=celsius_to_kelvin(22.0),
        vapour_pressure_pa=water_vapour_pressure(22.0, 80.0),
        co2_mg_m3=800.0,
        crop=unit.crop_model.initial_state(),
    )


class BalanceDecompositionTest(unittest.TestCase):
    def setUp(self) -> None:
        self.unit = GreenhouseUnit(
            GreenhouseUnitParameters(),
            crop_model=StagedTomatoCropModel(),
        )
        self.inputs = GreenhouseUnitInputs(
            outside_temperature_k=celsius_to_kelvin(8.0),
            outside_relative_humidity_percent=85.0,
            global_radiation_w_m2=120.0,
            wind_speed_m_s=3.0,
            roof_opening=0.1,
            heating_power_w_m2=40.0,
            lighting_power_w_m2=30.0,
            co2_injection_mg_m2_s=0.5,
        )

    def test_heat_terms_sum_to_net(self) -> None:
        state = _initial_state(self.unit)
        step = self.unit.step(state, self.inputs, dt_s=60.0)
        decomposition = decompose_greenhouse_unit_balance(step.fluxes, self.unit.parameters)
        self.assertAlmostEqual(
            sum(decomposition.heat_terms_w_m2.values()),
            decomposition.net_heat_w_m2,
            places=9,
        )
        self.assertAlmostEqual(
            sum(decomposition.vapour_terms_kg_m2_s.values()),
            decomposition.net_vapour_kg_m2_s,
            places=15,
        )
        self.assertAlmostEqual(
            sum(decomposition.co2_terms_mg_m2_s.values()),
            decomposition.net_co2_mg_m2_s,
            places=12,
        )

    def test_net_terms_reproduce_model_state_change(self) -> None:
        # The decomposition must close against the model: integrating the net
        # derivatives over one step reproduces the greenhouse unit's own update.
        state = _initial_state(self.unit)
        dt_s = 60.0
        step = self.unit.step(state, self.inputs, dt_s=dt_s)
        decomposition = decompose_greenhouse_unit_balance(step.fluxes, self.unit.parameters)

        self.assertAlmostEqual(
            state.air_temperature_k + dt_s * decomposition.air_temperature_k_s,
            step.state.air_temperature_k,
            places=6,
        )
        self.assertAlmostEqual(
            state.vapour_pressure_pa + dt_s * decomposition.vapour_pressure_pa_s,
            step.state.vapour_pressure_pa,
            places=4,
        )
        self.assertAlmostEqual(
            state.co2_mg_m3 + dt_s * decomposition.co2_mg_m3_s,
            step.state.co2_mg_m3,
            places=6,
        )

    def test_term_signs_match_physics(self) -> None:
        state = _initial_state(self.unit)
        step = self.unit.step(state, self.inputs, dt_s=60.0)
        decomposition = decompose_greenhouse_unit_balance(step.fluxes, self.unit.parameters)
        # Heating, lighting and solar add heat; envelope loss removes it on a
        # cold night with a warm interior.
        self.assertGreater(decomposition.heat_terms_w_m2["heating"], 0.0)
        self.assertGreater(decomposition.heat_terms_w_m2["lighting_heat"], 0.0)
        self.assertLess(decomposition.heat_terms_w_m2["envelope_loss"], 0.0)
        # Transpiration adds vapour; ventilation removes it against drier air.
        self.assertGreater(decomposition.vapour_terms_kg_m2_s["transpiration"], 0.0)
        self.assertLess(decomposition.vapour_terms_kg_m2_s["ventilation"], 0.0)
        # CO2 injection adds; crop uptake removes carbon under light.
        self.assertGreater(decomposition.co2_terms_mg_m2_s["injection"], 0.0)
        self.assertLess(decomposition.co2_terms_mg_m2_s["crop_exchange"], 0.0)

    def test_ranking_orders_by_magnitude(self) -> None:
        state = _initial_state(self.unit)
        step = self.unit.step(state, self.inputs, dt_s=60.0)
        decomposition = decompose_greenhouse_unit_balance(step.fluxes, self.unit.parameters)
        ranked = decomposition.ranked_heat_terms()
        magnitudes = [abs(value) for _name, value in ranked]
        self.assertEqual(magnitudes, sorted(magnitudes, reverse=True))

    def test_aggregate_averages_terms(self) -> None:
        state = _initial_state(self.unit)
        first = self.unit.step(state, self.inputs, dt_s=60.0)
        second = self.unit.step(first.state, self.inputs, dt_s=60.0)
        decompositions = [
            decompose_greenhouse_unit_balance(first.fluxes, self.unit.parameters),
            decompose_greenhouse_unit_balance(second.fluxes, self.unit.parameters),
        ]
        aggregated = aggregate_balance_decompositions(decompositions)
        self.assertEqual(aggregated.sample_count, 2)
        self.assertAlmostEqual(
            aggregated.mean_heat_terms_w_m2["heating"],
            (decompositions[0].heat_terms_w_m2["heating"] + decompositions[1].heat_terms_w_m2["heating"]) / 2,
            places=9,
        )
        name, value = aggregated.dominant_heat_term()
        self.assertEqual(abs(value), max(abs(v) for v in aggregated.mean_heat_terms_w_m2.values()))
        self.assertIn(name, aggregated.mean_heat_terms_w_m2)

    def test_candidate_terms_reported_but_not_summed(self) -> None:
        state = _initial_state(self.unit)
        step = self.unit.step(state, self.inputs, dt_s=60.0)
        decomposition = decompose_greenhouse_unit_balance(step.fluxes, self.unit.parameters)
        # Transpiration latent is reported as air cooling (negative) and canopy
        # radiation as heating, but neither enters the closed net heat balance.
        self.assertLess(decomposition.candidate_heat_terms_w_m2["transpiration_latent"], 0.0)
        self.assertAlmostEqual(
            decomposition.candidate_heat_terms_w_m2["transpiration_latent"],
            -step.fluxes.crop_transpiration_w_m2,
            places=9,
        )
        self.assertNotIn("transpiration_latent", decomposition.heat_terms_w_m2)
        # Net still closes against the model regardless of the candidate terms.
        self.assertAlmostEqual(
            sum(decomposition.heat_terms_w_m2.values()),
            decomposition.net_heat_w_m2,
            places=9,
        )

    def test_empty_aggregate_rejected(self) -> None:
        with self.assertRaises(ValueError):
            aggregate_balance_decompositions([])


if __name__ == "__main__":
    unittest.main()


class ShippedProjectClosureTest(unittest.TestCase):
    """The decomposition must reproduce the tendencies of the SHIPPED projects exactly.

    The existing tests build a bespoke unit with the optional nodes off. Both shipped
    projects enable the thermal-mass and moisture-buffer nodes, and HPS also enables the
    canopy node -- three routed terms the decomposition originally omitted, which left it
    open and, on LED, reporting a temperature tendency of the opposite sign to the real one.
    A decomposition that does not close cannot be used to find missing physics, which is
    the only reason it exists.
    """

    def _step_shipped(self, project_id: str):
        from greenflux.projects.builder import build_greenhouse_unit
        from greenflux.projects.store import load_project
        from pathlib import Path

        project = load_project(Path(f"projects/{project_id}/project.json"))
        unit = build_greenhouse_unit(project)
        state = GreenhouseUnitState(
            air_temperature_k=celsius_to_kelvin(18.0),
            vapour_pressure_pa=1200.0,
            co2_mg_m3=700.0,
            crop=StagedTomatoCropModel().initial_state(),
        )
        inputs = GreenhouseUnitInputs(
            outside_temperature_k=celsius_to_kelvin(4.0),
            outside_relative_humidity_percent=85.0,
            outside_co2_mg_m3=776.0,
            wind_speed_m_s=3.0,
            global_radiation_w_m2=120.0,
            roof_opening=0.05,
            screen_closure=0.6,
            heating_power_w_m2=40.0,
            lighting_power_w_m2=80.0,
        )
        step = unit.step(state, inputs, dt_s=60.0, time_s=0.0)
        return unit, step, decompose_greenhouse_unit_balance(
            parameters=unit.parameters, fluxes=step.fluxes
        )

    def test_every_balance_closes_on_both_shipped_projects(self):
        for project_id in ("greenlight_led_bleiswijk", "greenlight_hps_bleiswijk"):
            with self.subTest(project=project_id):
                unit, step, decomposition = self._step_shipped(project_id)

                self.assertAlmostEqual(
                    decomposition.air_temperature_k_s,
                    step.fluxes.air_temperature_tendency_k_s,
                    places=12,
                )
                self.assertAlmostEqual(
                    decomposition.vapour_pressure_pa_s,
                    step.fluxes.vapour_pressure_tendency_pa_s,
                    places=9,
                )
                self.assertAlmostEqual(
                    decomposition.net_co2_mg_m2_s / unit.parameters.co2_capacity_m,
                    step.fluxes.co2_tendency_mg_m3_s,
                    places=12,
                )
