# Equipment Modeling Libraries

Audit date: 2026-06-06

GreenFlux should keep its core model dependency-light, but greenhouse equipment
models benefit from mature thermodynamic and network libraries. This note
records the current library choices and the integration plan.

## Recommended Stack

| Library | Role in GreenFlux | Integration status |
| --- | --- | --- |
| CoolProp | Thermophysical and humid-air properties for dehumidifiers, fogging, coils, heat pumps and psychrometric diagnostics. | Started as optional `greenflux[psychrometrics]` backend through `humid_air_state(..., backend="coolprop")`. |
| TESPy | Component-network modeling for heat pumps, chillers, refrigeration cycles, pumps, heat exchangers and thermal plants. | Candidate backend for phase 2; not part of the core dependency set yet. |
| pandapipes | Hydraulic and thermal pipe-network calculations for heating loops or district/greenhouse heat distribution. | Candidate only when we model real pipe networks beyond current per-area pipe heat models. |
| oemof.thermal / oemof.solph | Energy-system optimization, storage dispatch and capacity/operation planning. | Candidate for planning and control studies, not for the core dynamic climate balance. |
| Modelica/FMI | High-fidelity dynamic equipment libraries through FMUs, especially IBPSA/AixLib/Buildings-style HVAC systems. | Candidate for advanced co-simulation, with a heavier toolchain. |

References:

- TESPy documentation: <https://tespy.readthedocs.io/en/main/documentation.html>
- CoolProp documentation: <https://coolprop.org/contents.html>
- CoolProp humid-air properties: <https://coolprop.org/fluid_properties/HumidAir.html>
- pandapipes pipeflow documentation: <https://pandapipes.readthedocs.io/en/latest/pipeflow.html>
- oemof.thermal documentation: <https://oemof-thermal.readthedocs.io/>

## Dependency Policy

The core simulator should stay importable with only `numpy`. Equipment-library
integrations must therefore follow these rules:

- optional dependencies are imported lazily inside backend functions;
- public GreenFlux dataclasses remain stable when optional libraries are absent;
- examples and docs show which extra is needed;
- tests must cover fallback behavior without optional libraries;
- optional backends must never become required for project JSON loading or basic
  simulation.

Current extras:

```bash
uv run --extra psychrometrics python -c "from greenflux.equations import humid_air_state; print(humid_air_state(temperature_c=20, relative_humidity_percent=70, backend='auto'))"
uv run --extra equipment-modeling python -c "from greenflux.equations import coolprop_available; print(coolprop_available())"
```

`equipment-modeling` currently installs the same thermodynamic property backend
needed for the first equipment work. TESPy should be added there only when a
TESPy-backed equipment model is committed and tested.

## First Implemented Step: Humid-Air Backend

GreenFlux now provides `greenflux.equations.psychrometric_backends`:

- `HumidAirState`: dry-air-basis state with temperature, pressure, RH, vapour
  pressure, humidity ratio, enthalpy and dew point;
- `humid_air_state(..., backend="modelica")`: built-in dependency-free
  relation using the current Greenhouses/Modelica saturation equation;
- `humid_air_state(..., backend="coolprop")`: optional CoolProp `HAPropsSI`
  backend;
- `humid_air_state(..., backend="auto")`: CoolProp when installed, otherwise
  the built-in backend.

This is intentionally a helper layer, not a replacement for all existing
psychrometric equations. Existing Greenhouse/Modelica parity functions remain
unchanged. Equipment models can now request richer psychrometric quantities
without hardcoding enthalpy or humidity-ratio equations locally.

## TESPy Integration Plan

TESPy is useful when an equipment model needs a thermodynamic component network
instead of a scalar efficiency formula. Good candidates:

1. vapor-compression dehumidifier or heat pump;
2. chiller/cooling coil;
3. heat recovery between exhaust and supply air;
4. boiler plus thermal storage and water loop;
5. refrigeration or cold-water loop for greenhouse cooling.

The first TESPy-backed model should not be the default model. It should be an
optional backend behind a GreenFlux interface, for example:

```text
greenflux.equipment.backends.tespy
greenflux.equipment.heat_pumps.TESPyHeatPumpModel
greenflux.equipment.humidity.CoolingDehumidifier
```

Acceptance criteria before adding TESPy as a dependency:

- equivalent simple model exists for fallback;
- backend is import-lazy and skipped cleanly when TESPy is unavailable;
- tests verify sign conventions and energy/mass balance consistency;
- one example compares simple vs TESPy-backed equipment over a greenhouse day;
- docs explain parameter provenance and limits.

## Next Implementation Targets

1. Use `HumidAirState` in a richer dehumidifier diagnostic model:
   inlet air -> cooled/saturated coil outlet -> condensate removal -> sensible
   and latent power split.
2. Add optional CoolProp checks to humidity-control tests when the dependency
   is installed.
3. Add a first equipment backend interface only after one real equipment model
   needs it.
4. Keep TESPy documented as phase 2 until the heat-pump/chiller/dehumidifier
   model requires a component network.
