# OpenModelica reference trace for `Greenhouses.Examples.Greenhouse_1`

The first external yardstick `src/greenflux/systems/greenhouse_1.py` has ever had. Until it
existed, that module was checked against nothing — which is how it survived years with its air
temperature pinned identically to the setpoint (`max|T_air − T_setpoint| = 0.0` over 8279
records) while being documented as a traceable port with `air.T` as a state.

## What is here

- `greenhouse_1_reference.csv` — one sample per simulated day plus the final state, from a full
  season (0 → 8 640 000 s). Downsampled from a 52 189-row, 10.6 MB raw result.
- `simulate_greenhouse_1.mos` — the script that produced it.
- `openmodelica-compat.patch` — the changes needed to make the Dymola-authored library build
  under OpenModelica. **Applies to a COPY**; `vendor/` must stay pristine.

## Reproducing it

Requires Docker and the `openmodelica/openmodelica:v1.26.1-minimal` image. Copy
`vendor/Greenhouses-Library` somewhere under `/tmp`, apply the patch to the copy, then:

    docker run --rm -v "<libcopy>":/ghlib -v "<outdir>":/out -w /out \
      openmodelica/openmodelica:v1.26.1-minimal omc /out/simulate_greenhouse_1.mos

Three things will waste a day if you rediscover them the hard way:

- **`setCommandLineOptions("--removeSimpleEquations=none")` is mandatory.** OMC 1.26.1 has an
  alias-elimination bug on this library: it reported `MV_flow = A²·ΔVP` (1.568e11 instead of
  0.2632) with every input correct and a zero residual, and it is sensitive to model structure —
  the identical expression was right in one wrapper and wrong in another. Measured effect on this
  model: `q_tot` differs by up to 2.7e-2 relative between flagged and unflagged builds.
- **Never mount anything at `/lib`** inside the container. It shadows the container's system
  libraries and you get `exec /usr/bin/omc: no such file or directory`.
- The Modelica Standard Library is not in the minimal image; install it in-container with
  `installPackage(Modelica, "3.2.2", exactMatch=false)`.

## What it says about the Python port (2026-07-30)

| quantity | Python | Modelica | ratio |
| --- | ---: | ---: | ---: |
| thermal energy kWh/m² | 370.47 | **145.17** | 2.55x |
| illumination kWh/m² | 248.90 | **119.90** | 2.08x |
| harvested dry matter kg/m² | 4.418 | **0.646** | 6.84x |
| final LAI | 2.70 | 2.70 | 1.00 |

Three independent disagreements. The LAI match is not evidence of agreement — the Python
`lai_max` is exactly 2.7, so both are sitting on a ceiling, and the Modelica source declares
`LAI_MAX = 3.5`.

The illumination gap is the cleanest lead: it is an integral of installed power times on-hours,
so a factor of two comes from comparing two numbers rather than from an investigation. Nothing in
the July 2026 work touched lighting, so it is an isolated pre-existing defect.

The thermal gap is partly explained: the `U_vents` law keys on **outside** relative humidity
(`vent_rh_gain * max(0, rh_out − 80)`), so it cracks the vents in 63 % of winter hours because the
Dutch winter outdoors is humid. That cost nothing while ventilation was a bookkeeping artifact and
is expensive now that it is a real loss. How much of the 2.55x it accounts for is unmeasured.

**Do not treat these numbers as a defect list for `greenhouse_unit.py`.** That is a different
model of a different greenhouse, with no Modelica counterpart, validated against measured data
(2.17 °C RMSE out of sample). Only `greenhouse_1.py` is a port of this example.
