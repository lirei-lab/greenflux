# Study: Operational Anomaly Detection (LED demo)

`type: anomaly_detection` · project `greenlight_led_bleiswijk` · config
[`study.json`](study.json)

This study answers a **diagnostics question**: *when the greenhouse misbehaves, can we detect
it and say **which subsystem** is at fault — a sensor, a piece of equipment, or the ventilation
regime — from the model-vs-observed residuals alone?* It demonstrates that GreenFlux's
per-term fluxes and closed-loop actuators enable diagnosis that a naive range check cannot.

For the schema and how to run any study, see [../../docs/studies.md](../../docs/studies.md).

---

## 1. Concepts and models

### Residual diagnostics (the detection model)

The method compares two forward trajectories over the same window:

- an **expected** run — the nominal, healthy model, and
- an **observed** run — the same greenhouse with a fault present.

The per-channel **residual** = observed − expected (air temperature, vapour pressure, CO₂) is
the diagnostic signal. Because we *inject* the fault, we know the ground truth and can score
detection (detected? correct type? how fast?).

### Detectors (pure signal tests)

- **CUSUM** — accumulates small deviations; catches a **slow drift** that a threshold misses.
- **Windowed z-score** — flags an **abrupt step** against a trailing baseline.

### Physics discriminators (the classification model)

The interesting part is not raising an alarm but **attributing** it. Three physical signatures
separate the fault classes:

- **Cross-channel consistency.** A drifting **monitoring** sensor moves only its own residual
  channel; the other channels' physics stay self-consistent. A real physical event moves channels
  together. This holds only while the drifting sensor is *outside* the control loop — see the
  monitoring-vs-control scope note below, which is a real restriction on this study.
- **Controller saturation.** *Equipment* that under-delivers forces the PI controller to
  saturate (peg at capacity) while still missing setpoint — a fingerprint no sensor fault
  produces.
- **Vent correlation.** *Ventilation* over-exchange produces a residual that tracks the
  roof-opening state (cold/dry when vents are open).

### The three fault types

| Fault | Where it acts | Signature |
|---|---|---|
| **sensor_drift** | the *observation* only, on a **monitoring** sensor (plant unaffected) | one channel drifts (CUSUM); other channels + saturation unchanged |
| **equipment_degradation** | the *plant* (boiler capacity loss) | multiple channels shift coherently **and** controller saturation jumps |
| **ventilation_overexchange** | the *plant* (roof over-opens) | residual correlated with roof opening (a *modulated* leak; a constant leak is indistinguishable from under-heating) |

### Scope of `sensor_drift`: a monitoring sensor, not a control sensor

The drift is applied to the **recorded** trajectory after the run
(`studies/runners.py::_apply_sensor_drift`), so it never reaches the controller. That models a
sensor which reports but does not close a loop — a **monitoring** sensor.

It does not model a **control** sensor, and the shipped scenario drifts `air_temperature_k`,
which in a forward run *is* the heating control sensor: `simulate_forward` passes
`state.air_temperature_k` straight into `heating_actuator.demand`
(`simulators/forward.py:176`; ventilation reads temperature and vapour at `:194-195`, CO2 dosing
reads CO2 at `:211`). A real +0.5 K/h drift on that probe would make the PI controller believe
the house is warmer than it is, under-fire, and cool it — moving vapour and CO2 as well, and
**degrading the cross-channel discriminator this study relies on**.

So read the 4/4 score as: these discriminators separate the three faults *when the drifting
sensor is a monitoring one*. The closed-loop case is a different, harder problem, and it is not
what is scored here. Modelling it needs an in-loop observation model, which the simulator does
not have yet — see `docs/internal/sensor_model_layer.md` (internal) for the design.

---

## 2. Methodology

The pipeline, per fault scenario:

1. **Nominal run.** Simulate the healthy greenhouse over the window → *expected* trajectory.
2. **Inject.** Apply the fault to produce the *observed* trajectory — for a sensor fault, the
   drift is added to the reported channel only; for equipment/vent faults, the plant itself is
   perturbed and re-simulated.
3. **Residuals + features.** Build per-channel residual series plus context features
   (observed-vs-expected controller-saturation counts, residual↔roof-opening correlation).
4. **Detect.** Run CUSUM on the most-deviated channel → first-alarm index → detection latency.
5. **Classify.** Apply the rule-based discriminators above → an `AnomalyDiagnosis`
   (`none` / `sensor_drift` / `equipment_degradation` / `ventilation_overexchange`).
6. **Score.** Compare the classification to the injected truth; also run a **no-fault** scenario
   to check for false alarms.

The classifier is deliberately **rule-based, not ML** — the point is to show the physics
discriminators transparently, not to train a black box.

---

## 3. Outputs

Running the study writes a **run-record** to `results/<run_id>/result.json` as
`{"provenance": {...}, "result": {...}}`. The `result` block holds:

| Output | Field | Meaning |
|---|---|---|
| Per-scenario verdicts | `scenarios[]` | For each injected fault: `injected`, `classified`, `subject`, `correct`, `detected`, `latency_hours`, `dominant_channel`, `observed_saturation`, `expected_saturation`. |
| Confusion tally | `correct`, `total` | How many scenarios were classified correctly. |
| Provenance | `provenance` | Shared run-record envelope (kind=study, run_id, project_id, version, timestamp, metrics `correct`/`total`). |

### Worked example (this study's actual output)

```
injected=none                     -> classified=none                     correct=True   latency=None
injected=sensor_drift             -> classified=sensor_drift             correct=True   latency=13.75 h
injected=equipment_degradation    -> classified=equipment_degradation    correct=True   latency=0.25 h
injected=ventilation_overexchange -> classified=ventilation_overexchange correct=True   latency=8.25 h
Correctly classified: 4/4
```

**How to read it.** All four scenarios are classified correctly with no false alarm on the
no-fault case. The latencies are meaningful: equipment degradation is caught almost immediately
(0.25 h — capacity is lost from the start), the sensor drift is caught ~1.75 h after its
12-hour onset (a slow drift needs accumulation), and the ventilation fault surfaces at the
first daytime venting window (8.25 h). The value is the *attribution*: the same "it got cold"
residual is correctly split into a sensor, an actuator and a structural cause using the
discriminators.

---

## 4. Honest limitations

- Scoring is **simulator-vs-simulator** (the fault and any noise are injected, not measured),
  so latencies are indicative, not field-calibrated.
- The classifier thresholds are tuned to these scenarios; it is a demonstrator of the
  discriminators, not a production detector.
- `sensor_drift` covers a **monitoring** sensor only; a drift on an in-loop control sensor is
  not modelled and would weaken the cross-channel discriminator (see §1).
- Residuals are built from the simulator's **true** state, not from a measurement stream. A
  detector reading truth is optimistic about a real deployment, where noise, quantization and
  dropout sit between the plant and the detector.
- A **constant** ventilation leak is genuinely indistinguishable from under-heating (both a
  persistent cold bias); the discriminator only separates a *modulated* (e.g. daytime) leak —
  the shipped scenario uses one.

---

## 5. Reproduce

```bash
uv run --extra simulation \
  greenflux study run studies/anomaly_led_demo/study.json
```

Add or edit faults in [`study.json`](study.json) (`faults[]`), move the `window_start_day`,
or change the detector `cusum_slack` / `cusum_threshold`, then re-run.

Implementation: `greenflux.studies.runners.run_anomaly_study` +
`greenflux.analysis.anomaly.{faults,residuals,detectors,classify}`.
