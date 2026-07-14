"""Rule-based anomaly classifier over a ResidualBundle (physics discriminators).

The discriminators:
- a single measurement channel drifts while the controller keeps behaving (saturation
  unchanged) and the residual is not vent-correlated -> a SENSOR fault on that channel;
- several channels shift coherently AND the controller saturates far more than expected
  -> EQUIPMENT degradation (the plant is under-delivering);
- the residual tracks the roof-opening state -> VENTILATION over-exchange (structural / stuck vent).
"""

from __future__ import annotations

from dataclasses import dataclass

from greenflux.analysis.anomaly.residuals import ResidualBundle

# Per-channel "significant residual" thresholds (K, Pa, mg/m³).
_SIGNIFICANT = {"air_temperature_k": 0.5, "vapour_pressure_pa": 50.0, "co2_mg_m3": 30.0}
_VENT_CORR_THRESHOLD = 0.6
_SATURATION_FACTOR = 5


@dataclass(frozen=True)
class AnomalyDiagnosis:
    """The classifier's verdict."""

    anomaly_type: str  # none | sensor_drift | equipment_degradation | ventilation_overexchange
    subject: str | None  # channel or actuator implicated
    confidence: float


def classify_anomaly(bundle: ResidualBundle) -> AnomalyDiagnosis:
    """Classify the dominant anomaly signature in a residual bundle."""

    significant = {
        ch: bundle.channel_drift_magnitude(ch)
        for ch in _SIGNIFICANT
        if bundle.channel_drift_magnitude(ch) > _SIGNIFICANT[ch]
    }

    if not significant:
        return AnomalyDiagnosis(anomaly_type="none", subject=None, confidence=1.0)

    # Ventilation over-exchange: residual strongly correlated with roof opening.
    vent_corr = max(
        (abs(bundle.residual_vent_correlation(ch)) for ch in significant), default=0.0
    )
    if vent_corr >= _VENT_CORR_THRESHOLD:
        return AnomalyDiagnosis(
            anomaly_type="ventilation_overexchange", subject="roof_opening", confidence=vent_corr
        )

    # Equipment degradation: multiple channels shifted AND controller saturating far more.
    saturation_elevated = (
        bundle.observed_saturation > max(1, bundle.expected_saturation) * _SATURATION_FACTOR
    )
    if len(significant) >= 2 and saturation_elevated:
        return AnomalyDiagnosis(
            anomaly_type="equipment_degradation", subject="heating_actuator", confidence=0.8
        )

    # Sensor drift: a single channel drifts, saturation unchanged, no vent correlation.
    if len(significant) == 1 and not saturation_elevated:
        channel = next(iter(significant))
        return AnomalyDiagnosis(anomaly_type="sensor_drift", subject=channel, confidence=0.75)

    # Ambiguous multi-channel without saturation — report equipment as the safer default.
    return AnomalyDiagnosis(
        anomaly_type="equipment_degradation", subject="heating_actuator", confidence=0.5
    )
