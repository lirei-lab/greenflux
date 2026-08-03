# Physical-Model Audit (July 2026)

A end-to-end audit of the physics: which terms are computed, which reach a state
tendency, whether the calibration actually arrives at the plant, and whether the
equipment is realistic. It was prompted by a control study whose headline turned out to
rest on a plant with a calibrated term silently missing.

The short version: **the physics and the calibration were sound; the wiring between
them and the study layer was not.** Two terms were being dropped without an error, a
warning, or a failing test.

## 1. Two silent drops, both fixed

### The calibrated cover-condensation sink (commit 76836e4)

`greenhouse_unit_weather_input_schedule` returned its input record unchanged whenever no
measured-control dataset was supplied. The calibrated sink was applied only inside
`_apply_measured_controls`, i.e. only on the replay path. Every study, every
`project-run --mode forward`, and every example therefore ran a winter greenhouse with
**condensation of exactly zero** — no passive dehumidification at all. The dynamic
`CondensationSurface` nodes are a separate mechanism and are disabled in these projects,
so nothing covered for it.

Measured on LED Bleiswijk, week from day 40, setpoint 18 C, roof shut: the dropped sink
is 0.021 kg/m2/h, mean RH falls 84.5 % -> 74.3 %, and hours above 85 % RH fall
**109 -> 51.5**.

The replay path was left untouched: it reads outside temperature from the calibration
record rather than the weather record, so merging the two call sites would have changed
replay results. The term now has three application sites and no orphans.

### The calibration profile on the study unit (commit 4346b5b)

`build_greenhouse_unit(project)` does not apply a calibration profile, and
`_apply_profile_to_project` documents the consequence in its own docstring: the unit then
under-vents relative to the validated path. Against `measured_replay_physical` — the
profile the project itself declares as default:

| parameter | raw project | with profile |
| --- | ---: | ---: |
| `roof_vent.flow_resistance_coefficient` | 107.8 | 20.1 |
| `roof_vent.discharge_coefficient` | 0.515 | 0.912 |
| `envelope_u_w_m2_k` | 4.43 | 4.85 |

Calibrated venting is both far stronger and far more expensive: a 0.10 roof opening goes
from 17.5 h above 85 % RH at 16.06 kWh/m2 to 0.0 h at 24.78 kWh/m2.

**A trap worth recording:** an earlier parameter diff reported "only envelope_u differs"
and missed all of the above, because it compared scalars on the top-level
`GreenhouseUnitParameters` and `roof_vent` is a nested dataclass. Compare nested objects
when auditing calibration wiring.

## 2. Terms computed but not routed into a balance

| term | magnitude | status |
| --- | --- | --- |
| canopy transpiration latent + canopy-absorbed radiation | -20.5 and +14.4 W/m2, net -6.0 | by design; routed only when `canopy_node_enabled` |
| condensation latent heat (cover/screen/floor) | ~14 W/m2 | known gap, tested 2026-07-08, marginal lever |
| `dehumidifier_latent_power_w_m2` | inert here (capacity 0) | computed, surfaced as a flux, consumed by nothing |

The canopy pair is already surfaced honestly by
`analysis/balance_decomposition.py` as `candidate_heat_terms_w_m2` — reported, not summed
into `net_heat_w_m2`, so model closure is preserved. It is the intended design of the
`canopy_node_enabled=False` branch, not an oversight.

The condensation latent heat is a genuine energy-conservation gap. It was prototyped as a
`condensation_latent_heat_to_air_fraction` knob and swept: crediting 70 % of the ~14 W/m2
warms the worst cold window by only +0.25 C and worsens the warm window, because warming
the air suppresses the condensation that produces the latent heat. Self-limiting, and a
marginal lever. Not re-opened.

`dehumidifier_latent_power_w_m2` is a true orphan, but both projects set
`dehumidifier_capacity_kg_m2_s = 0.0`, so it is currently inert. It would become a real
conservation error the moment a project enables a dehumidifier.

## 3. Simplifications absorbed by the calibration

Neither of these is a bug; both mean `envelope_u` is doing more work than its name says.

- **The thermal-mass node has no conduction to deep soil.** `thermal_mass_net_w_m2` is
  `-thermal_mass_air_heat + solar_absorbed`, so the floor is adiabatic below and returns
  all absorbed solar to the air.
- **There is no longwave radiation exchange with the sky** in any envelope module.

So the fitted `envelope_u = 4.85 W/m2/K` lumps cover conduction, ground loss and net
longwave. It sits in a physically plausible range for single glass with a screen, which
is why the fit looks honest — but it is why a catalogue cover-U value will never match it.

## 4. Solver parity

The explicit and IVP paths compute `sensible_w` from identical terms
(`greenhouse_unit.py:411` and `greenhouse_unit_ode.py:515`). No parity gap in the
sensible balance.

## 5. Equipment realism

Checked against typical Dutch practice. Nothing implausible.

| parameter | LED project | typical |
| --- | --- | --- |
| LED installed | 116 W/m2 at 1.6 umol/J = 186 umol/m2/s | 100-200 umol/m2/s in lit tomato |
| CO2 capacity | 5.0 mg/m2/s = 180 kg/ha/h | 100-200 kg/ha/h |
| cover U | 4.43 W/m2/K | single glass with screen |
| thermal screen | -35 % heat loss | 30-47 % |
| drip | 2.0 L/h x 2.5 /m2 | standard high-wire tomato |
| dehumidifier / fogging | 0.0 (absent) | correct: Bleiswijk had neither |

## 6. The canopy node: a documented rejection, re-tested and upheld

`docs/uncertainty_and_residual_diagnostics.md` enables the quasi-steady canopy node for
HPS and disables it for LED, and records the evidence for that split. A single contiguous
validation window suggested the opposite for LED (T RMSE 3.64 -> 3.19, VP 269 -> 173 Pa),
which would have been a reason to change it.

It was re-tested properly instead: 14 strided one-day periods across the full 112-day
dataset, both installations, both directions, with `co2_setpoint_gain = 0.03`.

| configuration | T RMSE | T bias | RH RMSE | VP RMSE | CO2 RMSE |
| --- | ---: | ---: | ---: | ---: | ---: |
| LED canopy OFF *(shipped)* | 2.17 | +0.24 | **8.11 %** | **262.3** | 83.6 |
| LED canopy ON | 2.01 | -0.38 | 10.69 % | 315.5 | 83.6 |
| HPS canopy OFF | 2.76 | +1.21 | 8.47 % | 410.5 | 60.6 |
| HPS canopy ON *(shipped)* | **2.38** | +0.54 | 9.00 % | **307.2** | 60.6 |

**Re-verified 2026-08-03 with the corrected harness.** The numbers below were measured while
`plot_validation._simulate` still dropped 15 of the 25 calibration fields (fixed in fa03bf6 /
de74c8c), and this conclusion rested on RH and vapour -- exactly the channels the dropped
`dynamic_condensation_enabled` and cover-condensation fields drive. Re-run with every field
passed:

| configuration | T RMSE | RH RMSE | VP RMSE |
| --- | ---: | ---: | ---: |
| LED canopy OFF *(shipped)* | 2.17 | **8.17 %** | **252.3** |
| LED canopy ON | 2.01 | 10.67 % | 310.5 |
| HPS canopy OFF | 2.79 | **7.81 %** | 299.5 |
| HPS canopy ON *(shipped)* | **2.34** | 9.93 % | **273.7** |

The split survives, but HPS changes character. On the incomplete harness it looked like a near
clean sweep (RH 8.47 vs 9.00); it is actually a **trade-off** -- the node buys temperature (-16 %)
and vapour (-9 %) at the cost of 2.12 points of RH. Describe it that way rather than as a win.

The shipped per-installation split is correct: the node helps HPS (T -14 %, VP -25 %) and
regresses LED humidity and vapour, reproducing the documented "RH 8.6 -> 11.1" to within
measurement noise. The contiguous-window result was one unlucky window, which is the
in-sample/out-of-sample trap this repository has already been bitten by twice.

**A measurement error worth recording:** the first pass of this test ran with
`co2_setpoint_gain = 0.0`, whose own help text describes it as "raw binary signal
(inverted CO2)". That produced a CO2 bias of -500 to -740 ppm across every period and
looked like a serious model defect. With the documented default of 0.03 the same test
gives 61-84 ppm. The defect was the invocation, not the model.

## 7. Out-of-sample accuracy, as it actually stands

Fourteen strided one-day periods across the whole dataset, shipped configuration:

| installation | T RMSE | RH RMSE | VP RMSE | CO2 RMSE |
| --- | ---: | ---: | ---: | ---: |
| LED | 2.17 C | 8.11 % | 262 Pa | 84 ppm |
| HPS | 2.38 C | 9.00 % | 307 Pa | 61 ppm |

Both temperatures sit under the 2.5 C acceptance target. CO2 is 6-8 % nRMSE against
means near 1000 ppm.

## 8. The calibrators, re-run — and a default that is a trap

Both per-project replay calibrators were re-run (`projects/*/scripts/calibrate.py`, run id
`audit_2026_07_29`). They score much better than the shipped profiles: LED 3.35 -> 1.99,
HPS 5.45 -> 1.78. The fitted parameters should have been the warning sign:

| parameter | shipped | fresh 1-day fit |
| --- | ---: | ---: |
| `effective_envelope_u_w_m2_k` (LED) | 4.43 | **1.11** |
| `vent_flow_resistance_coefficient` (LED) | 107.8 | **0.0022** |
| `vent_flow_resistance_coefficient` (HPS) | 9.75 | **119.6** |

An envelope U of 1.11 W/m2/K is a greenhouse that does not exist, and the vent resistance
moves in *opposite directions* on the two installations. Evaluated on 14 strided
out-of-sample periods:

| | T RMSE | RH RMSE | VP RMSE |
| --- | ---: | ---: | ---: |
| LED shipped | **2.17 C** | **8.11 %** | 262.3 |
| LED fresh 1-day fit | 6.45 C | 26.46 % | 287.5 |
| HPS shipped | **2.38 C** | **9.00 %** | **307.2** |
| HPS fresh 1-day fit | 3.35 C | 24.25 % | 403.7 |

The fresh fit is 40-67 % better in-sample and about 3x worse out of sample. **Nothing was
promoted; the shipped profiles stand**, and surviving a challenger that beats them on its
own training day is a stronger endorsement of them than the original fit was.

The cause is the script's own default: `--limit 289` is one day of 5-minute records. That
default silently produces an overfit calibration, so both `calibrate.py` docstrings now
carry the measured evidence and point here.

## 9. Capacitance fix re-verified with the corrected harness (2026-08-03)

The `a3cf6a6` measurement was taken while `plot_validation._simulate` still dropped 15 of the 25
calibration fields. Re-run with every field passed, and with both capacitances confirmed different
between the two arms (21 821 vs 100 000 Pa·m²/kg; 6.2 vs 4.0 m):

| | T | RH | VP | CO2 |
| --- | ---: | ---: | ---: | ---: |
| LED physical | 2.17 | 8.17 % | **252.3** | 100.5 |
| LED legacy | 2.17 | 8.10 % | 262.6 | **87.0** |
| HPS physical | 2.34 | 9.93 % | **273.7** | 64.8 |
| HPS legacy | 2.35 | 9.79 % | 280.1 | **56.6** |

The original finding holds: vapour — the state the coefficient governs — improves on both
installations, CO2 degrades because its calibration was fitted around the 4.0 m depth, and
temperature is unmoved.

**The justification was never the metric.** A model whose vapour lives in a 1.35 m greenhouse while
its heat lives in a 6.2 m one is wrong even when it calibrates well; that vapour also improves is
confirmation, not the reason. Had vapour worsened, the fix would still be correct and CO2 would
still want recalibrating.

**A third instrument failure, caught by the same rule.** The first attempt at this re-measurement
built its "legacy" arm with `replace(project, geometry=replace(project.geometry))`, which changes
nothing, so both arms were identical and would have read as "no effect". The tell was again two
numbers that must differ coming out equal. That rule — *identical numbers mean a broken
instrument* — caught the inert thermal screen, the dropped harness field, and this. In all three
the instrument was mine.

## What this changes about how to trust a result

Roughly 700 tests were green throughout, because they all verify that the code *runs*,
not that the physics *arrives*. A calibrated term that is silently discarded is
indistinguishable from a term that was never implemented. The two tests added in 76836e4
are of the second kind: they assert that a physical term reaches the plant.
