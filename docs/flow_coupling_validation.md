# Flow Coupling Validation

Audit date: 2026-06-04

This note documents how GreenFlux validates the exchange of heat, vapour and
CO2 between the greenhouse air, crop, ventilation and actuator inputs. The goal
is to keep module boundaries reusable while making the sign conventions and
state balances explicit.

## Coupling Contract

`greenflux.systems.GreenhouseUnit` is the integration boundary for the current
single-zone greenhouse model. It receives weather and actuator inputs, calls the
crop, solar, ventilation and transpiration modules, and returns both the next
state and the published fluxes used to compute that state.

Positive flux conventions:

| Flux | Unit | Positive means |
| --- | ---: | --- |
| `crop_transpiration_kg_m2_s` | kg m-2 s-1 | Canopy adds water vapour to greenhouse air. |
| `cover_condensation_kg_m2_s` | kg m-2 s-1 | Dynamic cover condensation removes water vapour from greenhouse air. |
| `screen_condensation_kg_m2_s` | kg m-2 s-1 | Dynamic screen condensation removes water vapour when the screen surface is active/cold. |
| `floor_condensation_kg_m2_s` | kg m-2 s-1 | Dynamic floor/surface condensation removes water vapour through a slower surface state. |
| `dehumidifier_vapour_removed_kg_m2_s` | kg m-2 s-1 | Active dehumidification removes water vapour according to project equipment and control. |
| `fogging_vapour_added_kg_m2_s` | kg m-2 s-1 | Fogging/misting equipment adds water vapour according to project equipment and control. |
| `total_vapour_sink_kg_m2_s` | kg m-2 s-1 | Sum of explicit replay sink, dehumidifier and all active condensation surfaces. |
| `cover_temperature_k` | K | Diagnostic dynamic cover-surface temperature used by condensation. |
| `cover_surface_vapour_pressure_pa` | Pa | Saturated vapour pressure at the diagnostic cover surface. |
| `cover_condensation_heat_exchange_w_m2_k` | W m-2 K-1 | Air-to-cover transfer coefficient used by condensation. |
| `vapour_ventilation_kg_s` | kg s-1 | Ventilation removes vapour from the inside air when inside vapour pressure is higher. |
| `co2_injection_mg_m2_s` | mg m-2 s-1 | CO2 equipment adds CO2 to greenhouse air. |
| `co2_ventilation_mg_m2_s` | mg m-2 s-1 | Ventilation removes CO2 from the inside air when inside concentration is higher. |
| `crop_co2_exchange_mg_m2_s` | mg m-2 s-1 | Net crop photosynthesis consumes CO2 from greenhouse air. |
| `sensor_co2_mg_m3` | mg m-3 | Diagnostic sensor-local concentration. It does not replace the conservative global CO2 state. |

## Balance Checks

The unit tests reconstruct the air-vapour and CO2 states from the published
fluxes. This guards against hidden sign changes and unit mismatches between
modules.

Vapour pressure:

```text
vapour_net_kg_s =
    floor_area * (
        vapour_source
        + fogging
        + crop_transpiration
        - total_vapour_sink
    )
    - vapour_ventilation

vapour_pressure_next =
    max(0, vapour_pressure + dt * vapour_net_kg_s * vapour_capacity / floor_area)
```

CO2 concentration:

```text
co2_net_mg_m2_s =
    co2_injection - co2_ventilation - crop_co2_exchange

co2_next =
    max(0, co2 + dt * co2_net_mg_m2_s / co2_capacity)
```

The optional local CO2 mixing layer is intentionally outside this global
balance. It reports a sensor/local concentration around a dosing volume while
the whole-compartment state remains reconstructed from injection, ventilation
and crop uptake.

At project level this layer is configured through `equipment.co2_mixing`. The
default setting has zero local capture and full global sensor weighting, so
projects that do not opt into local mixing retain the same global CO2
interpretation.

Dynamic cover, screen and floor condensation are configured at project level
through `envelope.cover_condensation_*`, `envelope.screen_condensation_*` and
`envelope.floor_condensation_*`. They are part of the conservative vapour
balance, unlike residual diagnostics. Active dehumidification and fogging are
configured through `equipment.humidity` and controlled through
`GreenhouseUnitInputs`. The measured-replay calibration still supports the
older `condensation_multiplier` sink for direct GreenLight replay comparisons;
reports publish the complete sink so hidden vapour balance checks see every
known removal path.

## Component Residual Checks

The lower-level heat-and-vapour tests also verify residual equations before
they are assembled into the greenhouse unit:

- `air_through_screen` reports heat and vapour coefficients that reconstruct
  the returned heat and vapour flows from the same air-exchange rate.
- `convection_condensation` uses the expected cover, floor, air-side,
  top-air-side and screen-side heat-exchange branches.
- Condensation is non-negative: humid air condenses onto a lower vapour-pressure
  surface, while the reversed vapour gradient produces zero condensation.
- `convection_evaporation` is bounded by both the convective transfer
  coefficient and the upstream screen vapour supply.
- Zero screen closure blocks the evaporation-side screen exchange.
- `ventilation_heat_and_vapour` reports natural, forced, leakage and resistance
  terms separately, and its heat/vapour signs reverse when the inside/outside
  thermal and vapour gradients reverse.

## Sensitivity Checks

The following physical responses are covered by unit tests:

- Heating increases air temperature and reports the applied heat flux.
- Envelope assemblies expose per-boundary heat losses and sum to the reported
  envelope loss.
- Enabling the cover-condensation surface removes vapour only when the cover
  surface vapour pressure is below the air vapour pressure, and reports the
  cover state used in the calculation.
- Screen/floor condensation and active humidity equipment have separate tests
  and are included in `total_vapour_sink_kg_m2_s`.
- Natural ventilation increases with vent opening and wind speed.
- Thermal-screen closure reduces canopy radiation, ventilation exchange and
  crop transpiration.
- Crop transpiration adds vapour under light.
- Ventilation removes vapour when the inside air is more humid than outside
  air.
- Crop CO2 uptake reduces air CO2 when ventilation is isolated.
- CO2 injection increases air CO2 and is exposed as a flux.
- The default CO2 sensor diagnostic follows the global conservative state.
- A configured local CO2 mixing layer can report sensor enrichment during
  dosing without changing the global CO2 balance.
- Lighting increases PAR-driven crop CO2 uptake, crop buffer accumulation and
  transpiration.
- The CO2 ventilation multiplier only changes CO2 exchange, not the physical
  ventilation air exchange.

## Current Scope

These tests validate the implemented one-zone coupling, sign conventions and
core component residuals. They do not claim full equation-by-equation
equivalence with any external Modelica source. Deeper parity work should add
multi-zone air/top-air state balances and cover/screen thermal state dynamics
before changing these public flux contracts.
