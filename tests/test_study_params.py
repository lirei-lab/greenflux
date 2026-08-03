import unittest

from greenflux.studies.params import AnomalyStudyParams, PlanningStudyParams


def _planning_params(**over):
    base = dict(
        horizon_days=84, regime_length_days=7, calibration_window_days=7.0,
        base_temperature_c=10.0, boiler_efficiency=0.9,
        rated_heat_w_m2=300.0, calibration_dt_s=900.0,
        calibration_setpoints_c=[16.0, 18.0, 20.0, 22.0],
        calibration_light_w_m2=[0.0, 0.0, 60.0, 120.0],
        min_temperature_c=16.0, max_temperature_c=24.0, max_light_w_m2=120.0,
        light_w_to_mol_m2_day=0.05, max_co2_ppm=400.0,
        electricity_price_per_kwh=0.20, co2_price_per_kg=0.10, spot_price_per_kg=1.0,
        light_kwh_per_w=0.024, co2_kg_per_ppm=1e-4, cdd_required=400.0,
        n_scenarios=24, temperature_season_sigma_c=2.0, temperature_ar1_rho=0.7,
        solar_season_sigma=0.25, gas_price_mean=0.06, gas_price_sigma_log=0.3, seed=7,
        contracts=[{"quantity_kg_m2": 1.5, "due_day": 84, "price_per_kg": 3.0,
                    "shortfall_penalty_per_kg": 6.0}],
    )
    base.update(over)
    return base


def _anomaly_params(**over):
    base = dict(
        window_start_day=80, window_days=3.0, dt_s=900.0, rated_heat_w_m2=250.0,
        setpoint_c=19.0, cusum_slack=0.2, cusum_threshold=2.0,
        faults=[
            {"type": "sensor_drift", "channel": "air_temperature_k",
             "rate_per_hour": 0.5, "start_hour": 12.0},
            {"type": "equipment_degradation", "capacity_fraction": 0.35},
            {"type": "ventilation_overexchange", "day_opening": 0.9},
        ],
    )
    base.update(over)
    return base


class PlanningParamsTest(unittest.TestCase):
    def test_parses_valid(self):
        p = PlanningStudyParams.from_mapping(_planning_params())
        self.assertEqual(p.horizon_days, 84)
        self.assertEqual(p.regime_length_days, 7)
        self.assertEqual(p.n_scenarios, 24)
        self.assertEqual(p.temperature_ar1_rho, 0.7)
        self.assertEqual(len(p.contracts), 1)
        self.assertEqual(p.contracts[0].quantity_kg_m2, 1.5)
        self.assertEqual(p.contracts[0].due_period, 84)  # due_day mapped to the day index

    def test_nonpositive_scenarios_rejected(self):
        with self.assertRaises(ValueError):
            PlanningStudyParams.from_mapping(_planning_params(n_scenarios=0))

    def test_cross_season_fields(self):
        p = PlanningStudyParams.from_mapping(_planning_params())
        self.assertEqual(p.start_day_offset, 0)
        self.assertIsNone(p.evaluation_forcing_source)
        self.assertEqual(p.evaluation_start_day_offset, 0)
        p2 = PlanningStudyParams.from_mapping(_planning_params(
            start_day_offset=58, evaluation_forcing_source="agc:Reference",
            evaluation_start_day_offset=0))
        self.assertEqual(p2.start_day_offset, 58)
        self.assertEqual(p2.evaluation_forcing_source, "agc:Reference")
        with self.assertRaises(ValueError):
            PlanningStudyParams.from_mapping(_planning_params(start_day_offset=-1))

    def test_n_physics_paths_default_and_bounds(self):
        p = PlanningStudyParams.from_mapping(_planning_params())
        self.assertEqual(p.n_physics_paths, 0)
        p2 = PlanningStudyParams.from_mapping(
            _planning_params(n_realized_paths=40, n_physics_paths=16)
        )
        self.assertEqual(p2.n_physics_paths, 16)
        with self.assertRaises(ValueError):  # cannot exceed the realized-path draw
            PlanningStudyParams.from_mapping(
                _planning_params(n_realized_paths=4, n_physics_paths=8)
            )

    def test_n_realized_paths_default_and_reject(self):
        p = PlanningStudyParams.from_mapping(_planning_params())
        self.assertEqual(p.n_realized_paths, 1)
        p2 = PlanningStudyParams.from_mapping(_planning_params(n_realized_paths=40))
        self.assertEqual(p2.n_realized_paths, 40)
        with self.assertRaises(ValueError):
            PlanningStudyParams.from_mapping(_planning_params(n_realized_paths=0))

    def test_mismatched_calibration_lists_rejected(self):
        with self.assertRaises(ValueError):
            PlanningStudyParams.from_mapping(_planning_params(calibration_light_w_m2=[0.0]))

    def test_unordered_bounds_rejected(self):
        with self.assertRaises(ValueError):
            PlanningStudyParams.from_mapping(
                _planning_params(min_temperature_c=25.0, max_temperature_c=24.0)
            )

    def test_contract_due_day_beyond_horizon_rejected(self):
        with self.assertRaises(ValueError):
            PlanningStudyParams.from_mapping(
                _planning_params(contracts=[{"quantity_kg_m2": 1.0, "due_day": 999,
                                             "price_per_kg": 1.0, "shortfall_penalty_per_kg": 1.0}])
            )


def _offtake_params(**over):
    block = dict(
        first_delivery_day=56, interval_days=7, n_deliveries=9, quantity_kg_m2=0.02,
        price_per_kg=10.0, shortfall_penalty_per_kg=10.0, surplus_penalty_per_kg=2.0,
        tolerance_fraction=0.05,
    )
    block.update(over.pop("offtake", {}))
    params = _planning_params(horizon_days=112, **over)
    params.pop("contracts")
    params["offtake"] = block
    return params


class OfftakeParamsTest(unittest.TestCase):
    """A study declares the agreement, not one contract entry per delivery date."""

    def test_offtake_block_expands_to_cumulative_targets(self):
        p = PlanningStudyParams.from_mapping(_offtake_params())
        self.assertEqual(p.settlement, "cumulative_offtake")
        self.assertEqual(len(p.contracts), 9)
        self.assertEqual([c.due_period for c in p.contracts][:3], [56, 63, 70])
        self.assertAlmostEqual(p.contracts[0].quantity_kg_m2, 0.02)
        self.assertAlmostEqual(p.contracts[-1].quantity_kg_m2, 0.18)
        self.assertAlmostEqual(p.contracts[0].tolerance_fraction, 0.05)
        self.assertAlmostEqual(p.contracts[0].surplus_penalty_per_kg, 2.0)

    def test_plain_contracts_still_mean_incremental_settlement(self):
        self.assertEqual(PlanningStudyParams.from_mapping(_planning_params()).settlement,
                         "incremental")

    def test_supplying_both_forms_rejected(self):
        params = _offtake_params()
        params["contracts"] = [{"quantity_kg_m2": 1.0, "due_day": 84, "price_per_kg": 1.0,
                                "shortfall_penalty_per_kg": 1.0}]
        with self.assertRaises(ValueError):
            PlanningStudyParams.from_mapping(params)

    def test_supplying_neither_form_rejected(self):
        params = _planning_params()
        params.pop("contracts")
        with self.assertRaises(ValueError):
            PlanningStudyParams.from_mapping(params)

    def test_delivery_off_the_regime_grid_rejected(self):
        with self.assertRaises(ValueError):
            PlanningStudyParams.from_mapping(_offtake_params(offtake={"first_delivery_day": 55}))

    def test_delivery_beyond_the_horizon_rejected(self):
        with self.assertRaises(ValueError):
            PlanningStudyParams.from_mapping(_offtake_params(offtake={"n_deliveries": 20}))

    def test_nonpositive_schedule_rejected(self):
        for bad in ({"n_deliveries": 0}, {"interval_days": 0}):
            with self.assertRaises(ValueError):
                PlanningStudyParams.from_mapping(_offtake_params(offtake=bad))


class ForcingSourceOverrideTest(unittest.TestCase):
    """Which season a study asks about belongs to the question, not to the project."""

    def test_defaults_to_none_so_the_project_decides(self):
        self.assertIsNone(PlanningStudyParams.from_mapping(_planning_params()).forcing_source)

    def test_override_is_carried(self):
        p = PlanningStudyParams.from_mapping(_planning_params(forcing_source="agc:Reference"))
        self.assertEqual(p.forcing_source, "agc:Reference")

    def test_it_is_independent_of_the_evaluation_override(self):
        p = PlanningStudyParams.from_mapping(
            _planning_params(forcing_source="agc:Reference",
                             evaluation_forcing_source="greenlight:LED")
        )
        self.assertEqual(p.forcing_source, "agc:Reference")
        self.assertEqual(p.evaluation_forcing_source, "greenlight:LED")


class AnomalyParamsTest(unittest.TestCase):
    def test_parses_valid(self):
        p = AnomalyStudyParams.from_mapping(_anomaly_params())
        self.assertEqual(len(p.faults), 3)
        self.assertEqual(p.window_days, 3.0)

    def test_unknown_fault_type_rejected(self):
        with self.assertRaises(ValueError):
            AnomalyStudyParams.from_mapping(_anomaly_params(faults=[{"type": "meteor"}]))

    def test_nonpositive_window_rejected(self):
        with self.assertRaises(ValueError):
            AnomalyStudyParams.from_mapping(_anomaly_params(window_days=0.0))


if __name__ == "__main__":
    unittest.main()
