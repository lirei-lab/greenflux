# GreenFlux — Deep Structural Model Review

Structural audit of the greenhouse physics: state architecture, inter-state
coupling, balance mechanisms, decoupled/dead terms, and fixed↔IVP consistency.
Produced 2026-07-08 from a three-front parallel analysis of
`systems/greenhouse_unit.py` (explicit step), `systems/greenhouse_unit_ode.py`
(IVP derivatives), the `equipment/`, `flows/`, `components/` primitives, and the
`projects/` + `analysis/` parameter paths.

## Executive summary

The nine climate-state derivatives are a **faithful term-for-term match** between
the explicit and IVP paths — the milestone physics is sound. The real issues are
**structural**, in three classes:

1. **Energy non-conservation in the vapour↔heat coupling** — condensation and
   dehumidification remove vapour but their latent heat is dropped from the air
   energy balance (while fogging is conservative). *This is a plausible,
   previously-unconsidered mechanism for the cold-window bias the heat-balance
   milestone concluded was "unachievable" — see §5.*
2. **A large decoupled parameter surface** — `project-run` consumes only ~3 of
   ~30 calibration-profile fields; the rest (including the screen-insulation
   factor) are inert under that entry point.
3. **Parity-gate coverage gaps** — the promoted default (full-state IVP with an
   evolving crop) is never parity-verified; only 5 of 9 climate states are
   value-compared, on windows pre-screened to avoid every clip.

## State architecture

Integrated climate states (`GREENHOUSE_UNIT_CLIMATE_STATE_NAMES`, 9) + crop pools:
air temperature, vapour pressure, CO2, local CO2, cover/screen/floor temperature,
thermal-mass temperature, moisture-buffer vapour pressure.

**Inter-state coupling (directionality is the key):**

| Coupling | Carrier | Direction | Conservative? |
|---|---|---|---|
| air ↔ thermal-mass | `thermal_mass_air_heat_w_m2` | **two-way** | ✅ yes (equal & opposite) |
| air-vapour ↔ moisture-buffer | `moisture_buffer_air_flux_kg_m2_s` | **two-way** | ✅ yes |
| air → cover/screen/floor temp | relaxation equilibrium weight | **one-way** | ⚠️ surfaces are energy dead-ends |
| cover/screen/floor → air-vapour | condensation sink | **one-way** | ⚠️ latent heat dropped (§1) |
| crop ↔ climate | transpiration + CO2 exchange | **two-way (flux)** | ✅ feedback complete in both paths |
| global CO2 → local CO2 | relaxation | one-way (by design) | ✅ intentional (sensor read-out) |
| canopy | quasi-steady algebraic (not a state) | couples air/vapour/CO2 | ✅ |

## Findings by severity

### 🔴 HIGH — 1. Condensation & dehumidifier latent heat is dropped from the air energy balance

The vapour sinks remove mass but not enthalpy:
- **Condensation** (cover/screen/floor): `total_vapour_sink_kg_m2_s` is subtracted
  from the vapour balance (`greenhouse_unit.py:457-463`, ODE `547-574`) but the
  released latent heat is **not** added to `sensible_w` (`greenhouse_unit.py:406-415`)
  in either path.
- **Dehumidifier**: `sensible_w` includes `dehumidifier.sensible_heat_w_m2` but
  **not** `dehumidifier.latent_power_w_m2` — the latter is computed
  (`equipment/humidity.py:144-148`), surfaced as flux
  `dehumidifier_latent_power_w_m2` (`greenhouse_unit.py:558`), and fed to no balance.
- **Contrast: fogging is conservative** — `fogging.latent_power_w_m2` (negative,
  cooling) is added to `sensible_w` AND its vapour to the vapour balance.

Present identically in both solver paths → a *shared physics gap*, not a parity
gap. Physically, cover condensation's latent heat plausibly leaves outward (cold
cover), but **screen/floor/bulk-air condensation latent heat stays inside** and
should warm the air. The model warms the air by 0 in all cases.

**Quantified on the milestone's worst cold window (HPS w10, 03-14):** mean total
condensation ≈ 5.7e-6 kg m⁻² s⁻¹ → **≈14.1 W m⁻² of latent heat dropped from the
air balance, = 40% of the 35 W m⁻² mean heating power.** w10's cold bias is −2.3 C;
a sustained ~14 W m⁻² deficit (even the inside-condensing fraction of it) is a
material, previously-unexamined contributor. The heat-balance milestone
(`docs/heat_balance_milestone.md`) investigated screen insulation, pipe→air
partition and envelope-U gradient dependence — but **never the dropped condensation
latent heat**, which fires precisely in the cold, closed-screen, high-RH windows
that fail. Only the per-surface split (cover-outward vs screen/floor-inward) needs
resolving before crediting it.

### 🔴 HIGH — 2. `project-run` ignores ~25 of ~30 calibration-profile fields

`GreenhouseCalibrationProfile` (`schema.py:749-835`) is a large calibration
surface, but `projects/builder.py` consumes only **three** physics fields —
`pipe_heat_transfer_multiplier`, `ventilation_opening_scale`,
`co2_injection_duty_factor`. Everything else stored/calibrated into `project.json`
is **silently dropped** under `project-run`, including:
- **`envelope_screen_insulation_factor`** — the exact twin of the earlier
  `screen_heat_loss_reduction` gap. `GreenhouseUnitParameters` consumes it in both
  model paths, but `to_greenhouse_unit_parameters` (`schema.py:916-941`) never
  passes it, pinning it at 0.0 under `project-run`. It only bites through the
  `analysis/greenlight_validation.py` path.
- `effective_envelope_u_w_m2_k`, `condensation_multiplier`,
  `dynamic_condensation_enabled`, the 5 `cover_condensation_*`, all `co2_*`
  distribution fields, `vent_area_multiplier`, `vent_discharge_coefficient`,
  `vent_flow_resistance_coefficient`.

These fields DO bite through the analysis/replay path (`GreenLightCalibrationParameters`
→ `simulate_greenlight_open_loop`), so the GreenLight validation is fine — but a
`project.json` run via `project-run` uses a largely cosmetic profile. Structural
decoupling: two parallel calibration structures with overlapping names, only one
wired to the builder.

### 🟠 MEDIUM — 3. Parity gate covers only the climate-only IVP with a frozen crop

The promoted default solver is `simulate_greenhouse_unit_ivp` (full-state,
evolving crop). The parity gate runs `simulate_greenhouse_unit_climate_ivp`
(9-state, crop **frozen** every step via `_climate_stepper`) against a crop-fixed
gold standard, comparing only 5 of 9 fields
(`air_temperature, vapour_pressure, co2, thermal_mass_temperature,
moisture_buffer_vapour_pressure`) on windows pre-screened to zero clip. Never
value-compared: `local_co2_mg_m3`, the three surface temperatures, and **the
entire crop-state coupling of the default solver**. The clipping asymmetries below
are all dormant on these windows but live in real operation.

### 🟠 MEDIUM — 4. Floor-absorbed solar vanishes when the thermal-mass node is off

`components/solar.py:230` partitions `floor_global_w_m2` distinctly from
`air_global_w_m2`. Floor solar reaches the air **only** through the thermal-mass
node (`greenhouse_unit.py:390` / ODE `506`, inside `if thermal_mass_node_enabled`).
The dataclass/`GreenhouseUnit()` default is `False`, so on a default run the floor
solar partition is computed, surfaced as `solar_floor_w_m2`, and absorbed nowhere
— silent shortwave loss, under-heating daytime air. Mitigation: both shipped replay
projects set `thermal_mass_node_enabled: true`, so the canonical replay avoids it.

### 🟠 MEDIUM — 5. Cover/screen/floor temperature nodes are thermodynamic dead-ends

These three integrated states relax toward an air/outside-weighted equilibrium and
are consumed **only** by their own surface saturation vapour pressure for the
condensation flux. They exchange no sensible heat with the air and receive no
latent heating from the condensation load they carry (ties to §1). The lumped
`envelope_u` term is the sensible surrogate; the surface temperatures cannot cool
the air or self-heat. Latent structural simplification.

### 🟡 LOW — 6. Clipping asymmetries between paths

- **moisture-buffer**: explicit has **no** non-negativity floor
  (`greenhouse_unit.py:472-475`); IVP floors at output (`ode.py:283`). Can diverge
  when the buffer goes negative.
- **local-CO2 floor** (`co2.py:72`) and **condensation clamp**
  (`humidity.py:113-115`) drop their clipped magnitude (not surfaced as
  diagnostics), unlike the vapour/CO2 floors which are surfaced.
- surface-temperature relaxation `min(1, dt/tau)` is silent and dt-dependent
  (a parity hazard the frozen 1 s gold standard hides).

### 🟡 LOW — 7. `tau_sat_s` (IVP-only saturation sink) — intentional asymmetry

`tau_sat_s` drives a smooth saturation-relaxation sink in the IVP path only; the
explicit path hard-clips `min(vp, svp)` at the post-step air temperature. Documented
and deliberate, but a calibrated `tau_sat_s` moves only the adaptive solver, and the
two paths condense supersaturation by different rules (PAR-04 reconciles them only
within 35% on one window/installation).

### 🟡 LOW — 8. Dead fields

`window_length_m` / `window_width_m` on `GreenhouseUnitParameters`
(`greenhouse_unit.py:113-114`) are never read by `step` or either derivative (only
the detailed `Greenhouse_1` port uses same-named direct args).

## Daytime discrepancy → the wind-driven ventilation lever (2026-07-08)

The validation figures localize the largest HPS model-data gap to the **daytime**
regime (air-temp MAE 2.0 C by day vs 0.75-1.3 C otherwise; RH and vapour pressure
also worst by day). A daytime error decomposition (783 samples, radiation >50
W/m2) attributes the daytime cold error to **heat-loss terms**: wind
(corr −0.36, strongest robust driver), roof-opening (−0.22), inside-outside
gradient (−0.12); radiation and transpiration are collinear (solar) and net-small.
So the model under-predicts the daytime temperature peak because it **loses too
much heat when windy / vented**, and the RH/VP over-prediction cascades from the
cooler air (same T→RH mechanism as the cold-window bias).

**Lever found — an uncalibrated coefficient.** The vent law is
`flows/ventilation.py::natural_ventilation_rate_2` (Boulard & Baille 1995):
`driving = buoyancy(ΔT) + wind_pressure_coefficient·wind²`, `f_vent ∝ √driving`.
`wind_pressure_coefficient` (`RoofVent`, default **0.09**) is a fixed
Boulard-Baille value that is **not in the calibration** (0 references in
`greenlight_validation`) — the vent calibration tuned area/discharge/flow-resistance
around this stale guess. Recalibration test (sweep, other params fixed, 12 windows):

| wind_pc | T RMSE | day T bias | day T MAE | RH RMSE | VP RMSE | CO2 RMSE |
|---|---|---|---|---|---|---|
| 0.090 (default) | 2.35 | −1.01 | 2.04 | 9.7 | 297 | 91.1 |
| 0.030 | 2.32 | −0.86 | 1.94 | 9.6 | 287 | 91.1 |
| 0.000 | 2.33 | −0.70 | 1.88 | 9.3 | 283 | 91.5 |

Lowering it **monotonically improves** the daytime cold bias, RH and vapour
pressure with no CO2 cost — a genuine lever. But the effect is **modest** (~0.3 C
of the ~1 C daytime bias; a −0.70 C daytime bias remains at wind_pc=0 from the
envelope/gradient loss), so it is a **partial** fix.

**Joint vent recalibration (DONE, commit 24f0acf).** `wind_pressure_coefficient`
is now threaded through the calibration and added to the thermal Optuna stage
(default 0.09 keeps every path byte-stable). A joint recalibration (HPS,
daytime-focused, 50 trials):

| | T RMSE | day bias | day MAE | RH | VP | CO2 |
|---|---|---|---|---|---|---|
| baseline | 2.35 | −1.01 | 2.04 | 9.7 | 297 | 91.1 |
| **joint** | **2.21** | **−0.27** | **1.65** | 9.5 | 271 | 94.1 |

Daytime cold bias cut **73%** (−1.01 → −0.27), overall T RMSE −6%, RH and VP
better, CO2 +3%. **Root cause:** the win comes NOT from wind_pc (best 0.086,
~unchanged) but from re-tuning the vent balance — chiefly reducing the over-large
`vent_area_multiplier` (2.22 → 1.55). The daytime cold bias is largely an
**over-venting calibration** issue: the current measured_replay fit over-vents by
day → over-cools → misses the peak.

**BUT — the improvement does not survive a train/test check (2026-07-08).** That
result optimized AND evaluated on the same 12 strided OOS windows, i.e. it was
**in-sample overfitting**. Regenerating the validation figures with the
recalibrated params showed the *contiguous* 7-day figure window got WORSE
(T 1.84 → 1.95, RH 12.8 → 15.3). A proper train/test recalibration (optimize on 6
windows, hold out 6 + the contiguous window) yields only a **marginal, mixed**
robust gain: held-out T 2.36 → 2.29 (−3%), dayMAE better, but RH worse on the
contiguous window (8.0 → 9.8). So there is **no recalibrated set that robustly
beats the validated baseline** — the over-venting diagnosis is real and valuable,
but the lumped model's per-window/per-regime trade-offs are irreducible (the same
ceiling seen for the cold-window and CO2 residuals). The recalibrated profile was
therefore NOT promoted; the model stays at the validated `measured_replay`
baseline. Durable outputs of this thread: `wind_pressure_coefficient` is now
calibratable (was a stale fixed 0.09), the project-run↔profile wiring is fixed,
and the daytime/over-venting diagnosis is documented.

## Recommended actions (priority order)

1. ~~**Test the condensation-latent-heat hypothesis against the cold-window bias
   (§1).**~~ **DONE 2026-07-08 — real gap, but a marginal lever.** A byte-stable
   `condensation_latent_heat_to_air_fraction` knob (credit fraction of the
   cover+screen+floor condensation latent heat back to the air) was prototyped in
   the IVP derivative and swept on w06/w09/w10/w11. Result: crediting even 70% of
   the ~14 W m⁻² only warms w10 by **+0.25 C** (−2.33→−2.08) and w11 by +0.27 C,
   while worsening warm w09 by +0.46 — far from the 2.3 C gap. The analytical ~3 C
   estimate ignored a strong **self-limiting feedback**: warming the air reduces the
   condensation that produces the latent heat, so the effect saturates fast. The
   energy-conservation gap is genuine, but coupling it does NOT re-open the
   heat-balance milestone. Prototype reverted (was IVP-only); a proper fix would
   still need the per-surface split + both paths but is low-value for the bias.
2. **Wire the builder→profile fields (§2), `envelope_screen_insulation_factor`
   first.** Make `project-run` honor the calibrated profile.
   **PARTIALLY DONE 2026-07-08 (commits e6a79eb, 12b39b7):**
   `envelope_screen_insulation_factor` and `effective_envelope_u_w_m2_k` are now
   injected onto the unit in `simulate_project_greenhouse_unit`. Key finding that
   resolves the byte-stability question: for the shipped projects the exported
   **project definition already equals the `measured_replay` profile** (envelope U,
   condensation, vent, co2 all match to full precision), so wiring is byte-stable
   for the default; the gap only bit profile **selection** — e.g.
   `--calibration-profile measured_replay_ivp` was silently using the definition's
   envelope U (4.4987) instead of the IVP profile's (3.6857). Now the two
   temperature-dominant unit params take effect.
   **Remaining (lower value, nested objects):** `condensation_multiplier`,
   `dynamic_condensation_enabled`, `cover_condensation_*` (→ `CondensationSurface`),
   and the co2/vent distribution fields (→ `RoofVent`/co2 config). These also
   already match the definition for `measured_replay` (byte-stable), so they only
   matter under a non-default profile selection, and each maps to a nested
   dataclass rather than a scalar `replace`.
3. **Harden the parity gate (§3):** add a full-state (evolving-crop) parity test;
   value-compare `local_co2` + surface temps; add a humid window that bounds the
   saturation-sink trajectory gap; add a negative-buffer/CO2 test to pin the
   floor-vs-no-floor policy.
4. **Decide + document floor-solar routing when thermal-mass is off (§4)** and add
   a conservation diagnostic.
5. Clean up dead `window_*` fields (§8).
