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
| `vapour_ventilation_kg_s` | kg s-1 | Ventilation removes vapour from the inside air when inside vapour pressure is higher. |
| `co2_injection_mg_m2_s` | mg m-2 s-1 | CO2 equipment adds CO2 to greenhouse air. |
| `co2_ventilation_mg_m2_s` | mg m-2 s-1 | Ventilation removes CO2 from the inside air when inside concentration is higher. |
| `crop_co2_exchange_mg_m2_s` | mg m-2 s-1 | Net crop photosynthesis consumes CO2 from greenhouse air. |

## Balance Checks

The unit tests reconstruct the air-vapour and CO2 states from the published
fluxes. This guards against hidden sign changes and unit mismatches between
modules.

Vapour pressure:

```text
vapour_net_kg_s =
    floor_area * (vapour_source + crop_transpiration - vapour_sink)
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
- Natural ventilation increases with vent opening and wind speed.
- Thermal-screen closure reduces canopy radiation, ventilation exchange and
  crop transpiration.
- Crop transpiration adds vapour under light.
- Ventilation removes vapour when the inside air is more humid than outside
  air.
- Crop CO2 uptake reduces air CO2 when ventilation is isolated.
- CO2 injection increases air CO2 and is exposed as a flux.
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
