"""Every computed flux must be routed into a tendency or declared a diagnostic.

Nine physics defects were fixed in July 2026 and all of them had the same shape: a quantity
was computed correctly and never reached a state tendency. None was a coding error, and all
of them passed the ~700-test suite, because that suite verifies the code RUNS rather than
that the physics ARRIVES. Two examples: the dehumidifier's latent power was computed,
surfaced as a flux field and read by nothing; the moisture-buffer flux was routed into the
vapour balance but was not a flux field at all, so no diagnostic could see it.

This test is the standing guard against that class. Every field of ``GreenhouseUnitFluxes``
must appear in exactly one of the sets below. A new field fails until someone classifies it,
which forces the question "does this reach a tendency?" to be answered in writing at the
moment the field is added rather than during an audit years later.

Adding a name to DIAGNOSTIC_ONLY is a deliberate statement that the quantity is reported and
intentionally does not drive the model. If that is wrong, this file is where the lie lives.
"""

from __future__ import annotations

import unittest
from dataclasses import fields

from greenflux.systems.greenhouse_unit import GreenhouseUnitFluxes

#: Terms summed into the air sensible-heat, vapour or CO2 balance in ``GreenhouseUnit.step``.
ROUTED_INTO_A_TENDENCY = frozenset({
    # sensible heat
    "solar_air_w_m2",
    "heating_w_m2",
    "lighting_heat_w_m2",
    "ventilation_heat_w_m2",
    "envelope_loss_w_m2",
    "canopy_air_heat_w_m2",
    "thermal_mass_air_heat_w_m2",
    "dehumidifier_sensible_heat_w_m2",
    "fogging_latent_power_w_m2",
    # vapour
    "vapour_source_kg_m2_s",
    "crop_transpiration_kg_m2_s",
    "vapour_sink_kg_m2_s",
    "total_vapour_sink_kg_m2_s",
    "dehumidifier_vapour_removed_kg_m2_s",
    "fogging_vapour_added_kg_m2_s",
    "cover_condensation_kg_m2_s",
    "screen_condensation_kg_m2_s",
    "floor_condensation_kg_m2_s",
    "vapour_ventilation_kg_s",
    "moisture_buffer_air_flux_kg_m2_s",
    # CO2
    "co2_injection_mg_m2_s",
    "co2_ventilation_mg_m2_s",
    "crop_co2_exchange_mg_m2_s",
})

#: The tendencies themselves, the integrated node temperatures, and the conservation clips.
STATE_AND_CONSERVATION = frozenset({
    "air_temperature_tendency_k_s",
    "vapour_pressure_tendency_pa_s",
    "co2_tendency_mg_m3_s",
    "cover_temperature_k",
    "screen_temperature_k",
    "floor_temperature_k",
    "canopy_temperature_k",
    "thermal_mass_temperature_k",
    "local_co2_mg_m3",
    "vapour_pressure_clipping_pa",
    "vapour_pressure_supersaturation_clipping_pa",
    "co2_clipping_mg_m3",
})

#: Reported but deliberately not driving the model. The comment on each is the justification;
#: an entry with no defensible reason is a defect wearing a label.
DIAGNOSTIC_ONLY = frozenset({
    # Shortwave reaching canopy and floor. The floor share drives the thermal-mass node via
    # `solar.floor_global_w_m2` directly, not through this field; the canopy share drives
    # transpiration. Both are reported for balance decomposition.
    "solar_canopy_w_m2",
    "solar_floor_w_m2",
    # Electrical inputs, for the consumption ledger. Their thermal effect enters through the
    # corresponding *_heat / *_sensible fields.
    "lighting_electric_power_w_m2",
    "dehumidifier_electric_power_w_m2",
    "fogging_electric_power_w_m2",
    # The dehumidifier's latent heat now reaches the air inside `Dehumidifier.output`, which
    # folds it into `sensible_heat_w_m2`. This field remains the reportable split.
    "dehumidifier_latent_power_w_m2",
    # Transpiration's latent power. It reaches the air only when the canopy node is enabled,
    # via `canopy_air_heat_w_m2`; the lumped branch applies
    # `-transpiration_sensible_fraction * this`, which is also carried by canopy_air_heat_w_m2.
    "crop_transpiration_w_m2",
    # Exchange rates and the flow-reduction factor. The heat and mass they carry are the
    # ventilation_heat / vapour_ventilation / co2_ventilation fields.
    "ventilation_exchange_m3_m2_s",
    "ventilation_natural_exchange_m3_m2_s",
    "ventilation_leakage_exchange_m3_m2_s",
    "ventilation_flow_reduction_factor",
    "co2_ventilation_exchange_m3_m2_s",
    # Condensation-surface internals. The vapour they remove is the *_condensation_kg_m2_s
    # fields. NOTE: the latent heat of that condensation is genuinely unrouted -- tested in
    # July 2026 and measured as a marginal, self-limiting lever, so it is a known open gap
    # rather than an oversight. See docs/physics_audit_2026_07.md.
    "cover_surface_vapour_pressure_pa",
    "cover_condensation_heat_exchange_w_m2_k",
    "screen_surface_vapour_pressure_pa",
    "screen_condensation_heat_exchange_w_m2_k",
    "floor_surface_vapour_pressure_pa",
    "floor_condensation_heat_exchange_w_m2_k",
    # CO2 sensor model: what a sensor would read, and the local-mixing internals.
    "sensor_co2_mg_m3",
    "local_co2_injection_gain_mg_m3_s",
    "local_co2_exchange_mg_m3_s",
    # Per-boundary breakdown of the envelope loss; the total is envelope_loss_w_m2.
    "envelope_boundary_losses",
})


class FluxRoutingInvariantTest(unittest.TestCase):
    def test_every_flux_field_is_classified_exactly_once(self):
        declared = ROUTED_INTO_A_TENDENCY | STATE_AND_CONSERVATION | DIAGNOSTIC_ONLY
        actual = {f.name for f in fields(GreenhouseUnitFluxes)}

        unclassified = sorted(actual - declared)
        self.assertEqual(
            unclassified,
            [],
            "New flux field(s) with no routing classification. Decide whether each reaches a "
            "state tendency and add it to the matching set in this file, with a reason. This "
            "is the check that would have caught the July 2026 defects.",
        )

        stale = sorted(declared - actual)
        self.assertEqual(stale, [], "Classified name(s) that no longer exist on the dataclass.")

    def test_the_three_sets_do_not_overlap(self):
        for left, right, label in (
            (ROUTED_INTO_A_TENDENCY, STATE_AND_CONSERVATION, "routed/state"),
            (ROUTED_INTO_A_TENDENCY, DIAGNOSTIC_ONLY, "routed/diagnostic"),
            (STATE_AND_CONSERVATION, DIAGNOSTIC_ONLY, "state/diagnostic"),
        ):
            with self.subTest(pair=label):
                self.assertEqual(sorted(left & right), [])


if __name__ == "__main__":
    unittest.main()
