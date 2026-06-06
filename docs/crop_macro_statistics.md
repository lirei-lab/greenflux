# Crop Macro Statistics

GreenFlux needs crop statistics that are useful before a simulation is promoted
to a data-generation, controller-testing or anomaly-detection dataset. A good
crop run should not only produce a plausible final yield; it should also expose
which drivers created the variation.

The crop macro-statistics layer lives in `greenflux.analysis.crop_statistics`.

## What It Measures

`simulate_crop_drivers` accepts explicit crop-driver samples:

- PAR
- CO2
- air temperature
- crop water stress
- optional plant density

It runs the staged tomato crop model and reports:

- duration and sample count
- final, mean and maximum LAI
- final buffer, leaf, stem and fruit biomass
- harvested dry and fresh yield
- integrated net photosynthesis
- integrated respiration
- fruit, leaf and stem growth
- crop CO2 exchange
- mean PAR, CO2, temperature and water stress
- coefficient of variation or standard deviation for drivers
- buffer saturation fraction

These are macro checks for biological plausibility and data-generator
readiness. They complement climate validation; they do not replace climate
temperature, vapour and CO2 residual checks.

## Variation Contributions

`analyze_crop_driver_variation` estimates how much each driver contributes to a
selected macro target. The default method is intentionally simple and
traceable:

1. Run the baseline crop simulation.
2. Hold one driver at its time-weighted mean.
3. Re-run the crop simulation.
4. Compare the target against baseline.

The contribution delta is:

```text
baseline_target - constant_driver_target
```

A positive delta means the observed temporal variation increased the target
relative to the constant-driver run. A negative delta means the variation
reduced the target. The absolute contribution and contribution share are used
for ranking.

Useful targets include:

- `harvested_fresh_kg_m2`
- `harvested_dry_kg_m2`
- `net_photosynthesis_kg_m2`
- `crop_co2_exchange_kg_m2`
- `final_fruit_kg_m2`

For short horizons, `net_photosynthesis_kg_m2` is usually more informative than
harvest because tomato harvest has biological delay. For longer horizons,
`harvested_fresh_kg_m2` is the better production target.

## Acceptance Layer

`assess_crop_macro_statistics` provides a small acceptance gate. It currently
checks:

- enough samples
- enough horizon duration
- positive net photosynthesis
- buffer saturation not excessively dominant
- mean water stress not too low

This is not a scientific publication-grade crop validation gate. It is a
guardrail for generated datasets: before using a run for ML or controller
benchmarking, the crop must have a signal, not just noise or a pathological
state trajectory.

## Example

Run:

```bash
uv run python examples/analyze_crop_macro_statistics.py
```

Outputs:

- `outputs/crop_macro_statistics/crop_macro_statistics.json`
- `outputs/crop_macro_statistics/crop_driver_contributions.csv`
- `outputs/crop_macro_statistics/crop_macro_statistics_report.md`

The example uses a 60-day synthetic tomato driver sequence so that both
photosynthesis and harvest have visible macro signals.

## How This Supports Controllers

Controllers should be evaluated with climate and crop statistics together:

- climate objective: temperature, humidity, CO2, energy and resource use
- crop macro objective: LAI, biomass, photosynthesis, yield and crop CO2 uptake
- driver contribution objective: no single uncontrolled hidden driver should
  explain all crop variation unless the scenario intentionally tests that
  mechanism

This allows controller comparisons to answer better questions:

- Did a lighting policy improve yield because it increased useful PAR?
- Did a CO2 policy increase crop uptake or just raise air concentration?
- Did water stress suppress transpiration and carbon assimilation?
- Did a temperature policy shift biomass to fruit or only increase respiration?

## Next Steps

1. Build crop-driver samples directly from project simulations.
2. Add project-local crop macro reports under each project's `results/`.
3. Add regime summaries for day/night, lighting-on/off and water-stressed
   periods.
4. Add comparison reports across controllers and random scenario seeds.
5. Use AGC crop observations to validate LAI, dry matter, fruit load and
   harvest timing, not only cumulative yield.

