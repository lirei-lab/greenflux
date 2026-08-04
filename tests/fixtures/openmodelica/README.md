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
`vendor/Greenhouses-Library` somewhere under `/tmp`, apply the patch to the copy with
`patch -p1 < openmodelica-compat.patch` from the copy's root, then:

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

## What it says about the Python port

**READ THIS FIRST — the trace covers 100 days, not the season.** `simulate` was given
`stopTime = 8_640_000 s`, but the driving data `10Dec-22Nov.txt` spans **29_804_400 s**
(8279 hourly rows, ~345 days). The Python `simulate_greenhouse_1_full()` runs the whole file.
**Any comparison must clip the Python run to the same window**, or it compares 100 days against
345 and every ratio is meaningless. An earlier reading of this fixture did exactly that and
reported thermal 2.55x, illumination 2.08x and dry matter 6.84x as physics disagreements. They
were not; they were the span mismatch.

Once the windows are matched, the one quantity checked so far agrees exactly:

| quantity | Python (0 → 8.64e6 s) | Modelica | difference |
| --- | ---: | ---: | ---: |
| illumination kWh/m² | 119.9 | 119.9 | **0.0 %** |

The lamp schedule is column 10 of the data file, read identically by both (`TMY_and_control.y[10]`
with `columns=1:10` maps to file column 10; the Python reads index 9 of the same row). Integrating
the column directly gives 1199 on-hours inside the window and 2489 over the full file — matching
each side's own figure. So the Python reads and integrates the schedule correctly.

The thermal and crop channels have **not** been compared on a matched window yet. Do that before
drawing any conclusion about them. A known Python-side defect that will show up when you do: the
`U_vents` law keys on **outside** relative humidity (`vent_rh_gain * max(0, rh_out − 80)`), so it
cracks the vents in 63 % of winter hours because the Dutch winter outdoors is humid — cheap while
ventilation was a bookkeeping artifact, expensive now that it is a real loss.

The final LAI matches at 2.70 on both sides, but that is not evidence of agreement: the Python
`lai_max` is exactly 2.7, so both sit on a ceiling, and the Modelica source declares `LAI_MAX = 3.5`.

Regenerating over the full span means `stopTime = 29804400`. Budget several hours.

**Do not treat these numbers as a defect list for `greenhouse_unit.py`.** That is a different
model of a different greenhouse, with no Modelica counterpart, validated against measured data
(2.17 °C RMSE out of sample). Only `greenhouse_1.py` is a port of this example.
