"""Per-period weather aggregation + a seeded scenario ensemble for planning.

Aggregates raw weather into weekly (mean outdoor temperature, solar light sum) tuples,
then builds a discrete ensemble of (weather offset, solar scale, gas price) scenarios.
The RNG is seeded for reproducibility. Probabilities are uniform over the grid.
"""

from __future__ import annotations

import itertools
from dataclasses import dataclass

import numpy as np

from greenflux.weather.schema import WeatherDataset

# PAR is ~45% of global shortwave; 1 J of PAR ~ 4.57 umol of photons.
_PAR_FRACTION = 0.45
_UMOL_PER_J_PAR = 4.57


@dataclass(frozen=True)
class PeriodWeather:
    """Aggregated exogenous drivers for one planning period."""

    mean_outdoor_temperature_c: float
    solar_light_sum_mol_m2_day: float
    days: float


@dataclass(frozen=True)
class PlanningScenario:
    """One realization: per-period weather + a gas price + its probability."""

    period_outdoor_temperature_c: tuple[float, ...]
    period_solar_light_sum_mol_m2_day: tuple[float, ...]
    gas_price_per_kwh: float
    probability: float


def aggregate_weather_to_periods(
    weather: WeatherDataset, *, period_days: float
) -> tuple[PeriodWeather, ...]:
    """Bucket weather records into fixed-length periods; mean temp + daily light sum."""

    if not weather.records:
        raise ValueError("weather dataset is empty")
    period_s = period_days * 86400.0
    t0 = weather.records[0].time_s
    buckets: dict[int, list] = {}
    for record in weather.records:
        idx = int((record.time_s - t0) // period_s)
        buckets.setdefault(idx, []).append(record)

    periods = []
    for idx in sorted(buckets):
        recs = buckets[idx]
        temps = [r.temperature_c for r in recs if r.temperature_c is not None]
        # integrate PAR photon flux over the bucket -> mol/m2, then per day
        ghi = np.array([(r.global_horizontal_w_m2 or 0.0) for r in recs], dtype=float)
        # assume uniform record spacing within the bucket
        if len(recs) > 1:
            dt_s = (recs[-1].time_s - recs[0].time_s) / (len(recs) - 1)
        else:
            dt_s = period_s
        par_umol_m2 = float(np.sum(ghi * _PAR_FRACTION * _UMOL_PER_J_PAR * dt_s))
        span_days = max((len(recs) * dt_s) / 86400.0, 1e-9)
        light_sum_mol_m2_day = (par_umol_m2 / 1e6) / span_days
        periods.append(
            PeriodWeather(
                mean_outdoor_temperature_c=float(np.mean(temps)) if temps else 0.0,
                solar_light_sum_mol_m2_day=light_sum_mol_m2_day,
                days=span_days,
            )
        )
    return tuple(periods)


def build_scenarios(
    base_periods: tuple[PeriodWeather, ...],
    *,
    temperature_offsets_c: tuple[float, ...],
    solar_scales: tuple[float, ...],
    gas_prices_per_kwh: tuple[float, ...],
    seed: int,
) -> tuple[PlanningScenario, ...]:
    """Cartesian ensemble of (temp offset, solar scale, gas price) over base periods."""

    rng = np.random.default_rng(seed)  # deterministic; reserved for future stochastic jitter
    _ = rng
    combos = list(itertools.product(temperature_offsets_c, solar_scales, gas_prices_per_kwh))
    prob = 1.0 / len(combos)
    scenarios = []
    for d_temp, s_scale, price in combos:
        scenarios.append(
            PlanningScenario(
                period_outdoor_temperature_c=tuple(
                    p.mean_outdoor_temperature_c + d_temp for p in base_periods
                ),
                period_solar_light_sum_mol_m2_day=tuple(
                    p.solar_light_sum_mol_m2_day * s_scale for p in base_periods
                ),
                gas_price_per_kwh=price,
                probability=prob,
            )
        )
    return tuple(scenarios)
