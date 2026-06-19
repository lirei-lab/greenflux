"""Shared machinery for the IVP-vs-explicit gold-standard parity gate (PAR-01..PAR-04).

This module is the single spine the parity tests in ``tests/test_ivp_parity.py`` are
built on. It owns:

* ``_load_records`` — the SINGLE owner of ``(installation -> records)`` (D-02): every
  downstream test slices windows from this one loader, never re-deriving it, so the
  record list fed to BOTH integration paths comes from one source.
* ``_shared_schedule`` — the ONE per-interval forcing closure ``(time_s, state) ->
  GreenhouseUnitInputs`` fed to both paths. Forcing is piecewise-constant per 300 s
  record interval (D-04); the gold standard sub-steps it at ``dt = interval/300 = 1 s``.
* ``_gold_standard`` — the converged fine-step explicit reference.
* ``_run_ivp`` — the nine-state adaptive climate IVP (rtol 1e-8, atol 1e-10 9-vector).
* ``_max_state_deviations`` — per-NAMED-field max-abs-deviation over the trajectory
  (never raw vector index — Landmine 3).
* ``_assert_non_clipping`` — the D-06 runtime smoothness guard / PAR-03 reader.
* ``PINNED_WINDOWS`` — smooth 24 h / 72 h and high-humidity windows discovered offline.

Conventions (CLAUDE.md): module-level underscore helpers, NOT pytest fixtures and no
conftest; absolute ``greenflux.`` imports only; frozen dataclasses consumed read-only;
no silent ``max(0.0, ...)`` STATE guards added (the flux-rate clamp inside
``saturation_relaxation_flux`` is the model's, not ours).

Reproduce the PINNED_WINDOWS discovery (requires ``data/raw/greenlight_led_hps``)::

    uv run --extra dev --extra simulation --extra data python - <<'PY'
    import tests._parity_harness as h
    from greenflux.analysis.clipping_stress import select_high_humidity_windows
    for inst in ("HPS", "LED"):
        records = h._load_records(inst)
        print(inst, "span_days", records[-1].time_s / 86400.0)
        print(inst, "humidity", [(w.start_s, w.max_indoor_relative_humidity_percent)
                                  for w in select_high_humidity_windows(records, period_days=1.0, top_n=5)])
        # smoothness of a candidate: zero supersaturation over the gold standard
        print(inst, "smooth?", h._supersaturation_sum(*h._dual_paths(inst, start_s=S, duration_s=86400.0)[1:2], ))
    PY
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import replace
from statistics import mean

import numpy as np

from greenflux.constants import (
    STANDARD_OUTDOOR_CO2_PPM,
    celsius_to_kelvin,
    co2_ppm_to_mg_m3,
)
from greenflux.equations.psychrometrics import saturated_vapour_pressure, water_vapour_pressure
from greenflux.equipment.heating import PipeHeatingNetwork
from greenflux.flows.mass_transfer import vapour_condensation_flow
from greenflux.io.calibration_data import CalibrationClimateRecord, load_greenlight_raw_records
from greenflux.projects.builder import build_greenhouse_unit, initial_greenhouse_unit_state
from greenflux.projects.store import load_project
from greenflux.simulators import ScipyIVPOptions, simulate_fixed_step
from greenflux.systems import (
    GreenhouseUnit,
    GreenhouseUnitInputs,
    GreenhouseUnitState,
    simulate_greenhouse_unit_climate_ivp,
)


# The Bleiswijk replay grid is a verified 300 s record interval; the gold standard
# sub-steps each interval at interval/300 = 1 s to reproduce integration_substeps=300.
RECORD_INTERVAL_S = 300.0
GOLD_SUBSTEPS = 300

# The five SC-1 climate states whose named fields the parity gate compares.
PARITY_STATE_FIELDS = (
    "air_temperature_k",
    "vapour_pressure_pa",
    "co2_mg_m3",
    "thermal_mass_temperature_k",
    "moisture_buffer_vapour_pressure_pa",
)


def _project_path(installation: str) -> str:
    return f"projects/greenlight_{installation.lower()}_bleiswijk/project.json"


def _req(value: float | None, name: str) -> float:
    if value is None:
        raise ValueError(f"record missing required field: {name}")
    return value


def _defined(*values: float | None) -> list[float]:
    return [value for value in values if value is not None]


def _fraction(value: float) -> float:
    """Clamp a 0..1 actuator fraction (NOT a state guard — this bounds forcing input)."""
    return min(1.0, max(0.0, value))


def _load_unit(installation: str) -> tuple[GreenhouseUnit, object]:
    """Build the node-enabled unit from the committed project.json (Landmine 1).

    Returns ``(unit, project)``. Asserts both nine-state nodes are enabled — the legacy
    GreenLight default project builder leaves them False and makes the parity vacuous, so
    the unit MUST come from the committed project.json instead (Landmine 1).
    """
    project = load_project(_project_path(installation))
    unit = build_greenhouse_unit(project)
    if not (unit.parameters.thermal_mass_node_enabled and unit.parameters.moisture_buffer_node_enabled):
        raise AssertionError(
            f"{installation}: thermal-mass AND moisture-buffer nodes must both be enabled "
            "(build the unit from the committed project.json, not the legacy GreenLight default)"
        )
    return unit, project


def _load_records(installation: str) -> tuple[CalibrationClimateRecord, ...]:
    """SINGLE owner of (installation -> records).

    A thin wrapper around ``load_greenlight_raw_records`` and the ONLY call site of it
    in the parity harness/tests — downstream code slices windows from this list so both
    paths see records from one source (protects D-02). Do not inline the loader elsewhere.
    """
    return load_greenlight_raw_records(installation=installation)


def _window_records(
    records: Sequence[CalibrationClimateRecord], *, start_s: float, duration_s: float
) -> tuple[CalibrationClimateRecord, ...]:
    """Slice an ALREADY-LOADED record list (records-in) to ``[start_s, start_s+duration_s]``.

    Canonical call site: ``_window_records(_load_records(installation), start_s=..., duration_s=...)``.
    Asserts the slice spacing is the verified 300 s record interval so a misaligned or
    gappy window fails loudly rather than silently corrupting the gold-standard grid.
    """
    stop_s = start_s + duration_s
    window = tuple(record for record in records if start_s <= record.time_s <= stop_s)
    if len(window) < 2:
        raise ValueError(f"window [{start_s}, {stop_s}] s contains fewer than two records")
    spacing = np.diff(np.array([record.time_s for record in window]))
    if not np.allclose(spacing, RECORD_INTERVAL_S):
        raise ValueError(
            f"window spacing is not the {RECORD_INTERVAL_S} s record interval: "
            f"observed steps {sorted(set(spacing.tolist()))[:5]}"
        )
    return window


def _initial_state(project: object, records: Sequence[CalibrationClimateRecord]) -> GreenhouseUnitState:
    """Build the initial unit state from the first record's measured indoor climate (kw-only).

    Seeds the nine-state node fields so BOTH paths start from an identical, fully-populated
    vector. ``initial_greenhouse_unit_state`` leaves the thermal-mass / moisture-buffer /
    local-CO2 states ``None``; the climate IVP seeds them on pack (thermal-mass <- air,
    moisture-buffer <- vapour, local-CO2 <- CO2), so the explicit gold standard must seed
    them the same way — otherwise the two paths disagree at t=0 (None vs float) on exactly
    the node states the parity gate compares.
    """
    first = records[0]
    base = initial_greenhouse_unit_state(
        project,
        air_temperature_c=_req(first.indoor_temperature_c, "indoor temperature"),
        relative_humidity_percent=_req(first.indoor_relative_humidity_percent, "indoor RH"),
        co2_ppm=_req(first.indoor_co2_ppm, "indoor CO2"),
    )
    return replace(
        base,
        local_co2_mg_m3=base.co2_mg_m3,
        thermal_mass_temperature_k=base.air_temperature_k,
        moisture_buffer_vapour_pressure_pa=base.vapour_pressure_pa,
    )


def _pipe_heating_w_m2(
    record: CalibrationClimateRecord, *, floor_area_m2: float, air_temperature_k: float
) -> float:
    """Greenlight pipe-rail + grow-pipe heating (W/m2), mirroring the replay shape.

    Evaluated at the record's MEASURED indoor air temperature so the forcing stays
    record-only and piecewise-constant per interval (D-04) — not the live solver state.
    """
    heat_flux_w_m2 = 0.0
    if record.pipe_low_temperature_c is not None:
        rail = PipeHeatingNetwork.greenlight_pipe_rail(floor_area_m2=floor_area_m2)
        heat_flux_w_m2 += rail.heat_output(
            pipe_temperature_k=celsius_to_kelvin(record.pipe_low_temperature_c),
            air_temperature_k=air_temperature_k,
        ).heat_flux_w_m2
    if record.pipe_grow_temperature_c is not None:
        grow = PipeHeatingNetwork.greenlight_grow_pipe(floor_area_m2=floor_area_m2)
        heat_flux_w_m2 += grow.heat_output(
            pipe_temperature_k=celsius_to_kelvin(record.pipe_grow_temperature_c),
            air_temperature_k=air_temperature_k,
        ).heat_flux_w_m2
    return max(0.0, heat_flux_w_m2)


def _cover_condensation_kg_m2_s(
    project: object, record: CalibrationClimateRecord, vapour_pressure_air_pa: float
) -> float:
    """External cover-condensation vapour sink (kg/m2/s) mirroring the replay shape.

    Evaluated at the record's measured indoor vapour pressure (record-only forcing).
    """
    outside_temperature_c = _req(record.outside_temperature_c, "outside temperature")
    air_temperature_c = _req(record.indoor_temperature_c, "indoor temperature")
    cover_temperature_c = 0.65 * outside_temperature_c + 0.35 * air_temperature_c
    surface_vapour_pressure_pa = saturated_vapour_pressure(cover_temperature_c)
    heat_exchange_coefficient_w_m2_k = 2.8 + 1.2 * max(0.0, record.wind_speed_m_s or 0.0)
    flow_kg_s = vapour_condensation_flow(
        floor_area_m2=project.geometry.floor_area_m2,
        vapour_pressure_air_pa=vapour_pressure_air_pa,
        vapour_pressure_surface_pa=surface_vapour_pressure_pa,
        heat_exchange_coefficient_w_m2_k=heat_exchange_coefficient_w_m2_k,
    )
    return flow_kg_s / project.geometry.floor_area_m2


def _interval_inputs(
    project: object, *, inventory: object, lighting_power_w_m2: float, record: CalibrationClimateRecord
) -> GreenhouseUnitInputs:
    """One piecewise-constant ``GreenhouseUnitInputs`` for a record interval.

    Mirrors the SHAPE of the replay's per-record inputs builder harness-locally (D-03 —
    the replay internals are neither imported nor modified). State-dependent terms
    (pipe heating, cover condensation) are evaluated at the record's measured indoor
    climate so the forcing is record-only and identical for both integration paths.
    """
    indoor_temperature_c = _req(record.indoor_temperature_c, "indoor temperature")
    air_temperature_k = celsius_to_kelvin(indoor_temperature_c)
    indoor_vapour_pressure_pa = water_vapour_pressure(
        indoor_temperature_c, _req(record.indoor_relative_humidity_percent, "indoor RH")
    )
    vents = _defined(record.vent_lee_percent, record.vent_wind_percent)
    roof_opening = _fraction(mean(vents) / 100.0) if vents else 0.0
    screen_closure = _fraction(
        max(_defined(record.energy_screen_percent, record.blackout_screen_percent), default=0.0) / 100.0
    )
    lighting_fraction = _fraction(_req(record.lighting_percent, "lighting percent") / 100.0)
    heating_power_w_m2 = _pipe_heating_w_m2(
        record, floor_area_m2=project.geometry.floor_area_m2, air_temperature_k=air_temperature_k
    )
    co2_signal = 1.0 if record.co2_injection == 1.0 else 0.0
    co2_injection_mg_m2_s = inventory.co2_source.dose(1.0).co2_flow_mg_m2_s * co2_signal
    vapour_sink_kg_m2_s = _cover_condensation_kg_m2_s(project, record, indoor_vapour_pressure_pa)
    return GreenhouseUnitInputs(
        outside_temperature_k=celsius_to_kelvin(_req(record.outside_temperature_c, "outside temperature")),
        outside_relative_humidity_percent=_req(record.outside_relative_humidity_percent, "outside RH"),
        outside_co2_mg_m3=co2_ppm_to_mg_m3(STANDARD_OUTDOOR_CO2_PPM),
        wind_speed_m_s=max(0.0, record.wind_speed_m_s or 0.0),
        global_radiation_w_m2=max(0.0, record.global_radiation_w_m2 or 0.0),
        roof_opening=roof_opening,
        screen_closure=screen_closure,
        heating_power_w_m2=heating_power_w_m2,
        lighting_power_w_m2=lighting_power_w_m2 * lighting_fraction,
        co2_injection_mg_m2_s=co2_injection_mg_m2_s,
        vapour_sink_kg_m2_s=vapour_sink_kg_m2_s,
        cover_condensation_exposure_fraction=1.0 - screen_closure * project.envelope.screen_heat_loss_reduction,
    )


def _shared_schedule(
    unit: GreenhouseUnit, project: object, records: Sequence[CalibrationClimateRecord]
) -> Callable[[float, GreenhouseUnitState], GreenhouseUnitInputs]:
    """Build the ONE forcing closure fed to BOTH integration paths (D-02).

    Inputs are precomputed once per record interval and held piecewise-constant; the
    closure indexes by interval, so ``state`` is unused (forcing is record-only and the
    state-driven flows re-evaluate inside the derivative/step, D-04). The SAME returned
    object must be passed to ``_gold_standard`` and ``_run_ivp`` — do not rebuild it.

    Needs ``project`` (not just ``unit``) for the equipment inventory, installed lighting
    power and envelope screen-loss reduction, which live on the project, not the unit
    parameters; ``_load_unit`` returns both so the canonical flow has it to hand.
    """
    inventory = project.equipment_inventory()
    lighting_power_w_m2 = project.equipment.lighting.installed_power_w_m2
    interval_inputs = tuple(
        _interval_inputs(project, inventory=inventory, lighting_power_w_m2=lighting_power_w_m2, record=record)
        for record in records[:-1]
    )
    start_time_s = records[0].time_s
    interval_s = records[1].time_s - records[0].time_s
    last_index = len(interval_inputs) - 1

    def schedule(time_s: float, _state: GreenhouseUnitState) -> GreenhouseUnitInputs:
        index = int((time_s - start_time_s) // interval_s)
        index = min(max(index, 0), last_index)
        return interval_inputs[index]

    return schedule


def _gold_standard(
    unit: GreenhouseUnit,
    initial: GreenhouseUnitState,
    schedule: Callable[[float, GreenhouseUnitState], GreenhouseUnitInputs],
    records: Sequence[CalibrationClimateRecord],
):
    """Explicit fine-step gold standard at ``dt = interval/300`` (= 1 s on the 300 s grid).

    The flat 1 s run reproduces ``integration_substeps=300`` because the shared closure
    is piecewise-constant per interval. Returns the ``SimulationResult``.
    """
    interval_s = records[1].time_s - records[0].time_s
    return simulate_fixed_step(
        unit,
        initial_state=initial,
        input_schedule=schedule,
        start_s=records[0].time_s,
        stop_s=records[-1].time_s,
        dt_s=interval_s / GOLD_SUBSTEPS,
    )


def _gold_state_at(gold, time_s: float) -> GreenhouseUnitState:
    """Return the gold state whose time matches ``time_s`` on the uniform 1 s grid (Landmine 5).

    O(1): the gold grid is uniform from ``start_s`` at the sub-step ``dt``, so the index is
    computed directly. Raises if no sub-step lands on ``time_s`` (misalignment fails loudly).
    """
    start_time_s = gold.records[0].time_s
    dt_s = gold.records[1].time_s - gold.records[0].time_s
    index = round((time_s - start_time_s) / dt_s)
    if not 0 <= index < len(gold.records):
        raise ValueError(f"t={time_s} s lies outside the gold-standard range")
    record = gold.records[index]
    if abs(record.time_s - time_s) >= 1.0e-6:
        raise ValueError(f"no gold sub-step aligned to t={time_s} s (nearest {record.time_s} s)")
    return record.state


def _atol_vector_9() -> np.ndarray:
    """Uniform 9-vector atol matching the locked scalar 1e-10, sized to the 9 climate states.

    The climate IVP packs exactly nine states (Landmine 2), so a 9-vector is valid here;
    the full-state entry would require the longer crop-inclusive vector length.
    """
    return np.full(9, 1.0e-10)


def _run_ivp(
    unit: GreenhouseUnit,
    initial: GreenhouseUnitState,
    schedule: Callable[[float, GreenhouseUnitState], GreenhouseUnitInputs],
    t_eval: Sequence[float],
):
    """Run the nine-state adaptive climate IVP on the record grid (rtol 1e-8, atol 1e-10 9-vector)."""
    return simulate_greenhouse_unit_climate_ivp(
        unit,
        initial_state=initial,
        input_schedule=schedule,
        start_s=t_eval[0],
        stop_s=t_eval[-1],
        t_eval_s=tuple(t_eval),
        options=ScipyIVPOptions(
            method="RK45", relative_tolerance=1e-8, absolute_tolerance=_atol_vector_9()
        ),
    )


def _max_state_deviations(ivp, gold, fields: Sequence[str]) -> dict[str, tuple[float, float]]:
    """Per-NAMED-field max-abs-deviation over every t_eval point (Landmine 3 — never raw index).

    Returns ``{field: (max_abs_deviation, worst_time_s)}`` so callers can name the field and
    the worst time in failure messages.
    """
    deviations: dict[str, tuple[float, float]] = {}
    for field in fields:
        worst_deviation = 0.0
        worst_time_s = ivp.time_s[0] if ivp.time_s else 0.0
        for index, time_s in enumerate(ivp.time_s):
            gold_state = _gold_state_at(gold, time_s)
            deviation = abs(getattr(ivp.states[index], field) - getattr(gold_state, field))
            if deviation > worst_deviation:
                worst_deviation = deviation
                worst_time_s = time_s
        deviations[field] = (worst_deviation, worst_time_s)
    return deviations


def _supersaturation_sum(gold) -> float:
    """Total explicit supersaturation-clip (Pa) over a gold run — the offline smoothness metric."""
    return sum(step.fluxes.vapour_pressure_supersaturation_clipping_pa for step in gold.steps())


def _assert_non_clipping(test_case, ivp, gold) -> None:
    """D-06 runtime smoothness guard / PAR-03 reader: zero clip & conservation on BOTH paths.

    Asserts the three IVP non-negativity clip-event counts and the three explicit
    ``*_clipping_*`` flux sums over ``gold.steps()`` are all zero. A non-zero count on
    EITHER path fails — making silent dataset/calibration drift loud rather than quietly
    invalidating the gold standard.
    """
    test_case.assertEqual(
        ivp.vapour_pressure_clipping_event_count, 0, "IVP vapour-pressure floor fired (non-smooth window)"
    )
    test_case.assertEqual(
        ivp.co2_clipping_event_count, 0, "IVP CO2 floor fired (non-smooth window)"
    )
    test_case.assertEqual(
        ivp.local_co2_clipping_event_count, 0, "IVP local-CO2 floor fired (non-smooth window)"
    )
    vapour_clip_pa = sum(step.fluxes.vapour_pressure_clipping_pa for step in gold.steps())
    supersaturation_clip_pa = _supersaturation_sum(gold)
    co2_clip_mg_m3 = sum(step.fluxes.co2_clipping_mg_m3 for step in gold.steps())
    test_case.assertEqual(vapour_clip_pa, 0.0, "explicit vapour-pressure clip fired (non-smooth window)")
    test_case.assertEqual(
        supersaturation_clip_pa, 0.0, "explicit supersaturation clip fired (non-smooth window)"
    )
    test_case.assertEqual(co2_clip_mg_m3, 0.0, "explicit CO2 clip fired (non-smooth window)")


def _dual_paths(installation: str, *, start_s: float, duration_s: float):
    """Build both integration paths over one window from the SAME shared closure (D-02).

    Returns ``(ivp, gold, records, t_eval)``. The single construction site shared by the
    24 h / 72 h parity, zero-clip and convergence tests so the ONE closure feeds both paths
    and records always come from the single ``_load_records`` owner.
    """
    unit, project = _load_unit(installation)
    records = _window_records(_load_records(installation), start_s=start_s, duration_s=duration_s)
    initial = _initial_state(project, records)
    schedule = _shared_schedule(unit, project, records)
    gold = _gold_standard(unit, initial, schedule, records)
    t_eval = tuple(record.time_s for record in records)
    ivp = _run_ivp(unit, initial, schedule, t_eval)
    return ivp, gold, records, t_eval


# ---------------------------------------------------------------------------
# Pinned windows (discovered offline — populated in Task 3).
# ---------------------------------------------------------------------------
PINNED_WINDOWS: dict[str, dict[str, tuple[float, float]]] = {}


def _pinned_window(installation: str, kind: str) -> tuple[float, float]:
    """Return ``(start_s, duration_s)`` for a pinned window; raises on an unknown key."""
    try:
        return PINNED_WINDOWS[installation][kind]
    except KeyError as exc:  # pragma: no cover - guards a mis-keyed lookup
        raise KeyError(
            f"no pinned window for installation={installation!r} kind={kind!r}; "
            f"known: {{i: list(k) for i, k in PINNED_WINDOWS.items()}}"
        ) from exc
