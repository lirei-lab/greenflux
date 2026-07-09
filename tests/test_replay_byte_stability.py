import hashlib
import struct
import unittest
from pathlib import Path

from greenflux.analysis.greenlight_periods import split_greenlight_records_into_periods
from greenflux.analysis.greenlight_validation import (
    GreenLightCalibrationParameters,
    simulate_greenlight_open_loop,
)
from greenflux.io.calibration_data import load_greenlight_raw_records
from greenflux.projects.store import load_project

DATA = Path("data/raw/greenlight_led_hps")


def _replay_hash(installation: str, profile_name: str) -> str:
    project = load_project(f"projects/greenlight_{installation.lower()}_bleiswijk/project.json")
    profile = project.calibration_profile(profile_name)
    fields = GreenLightCalibrationParameters.__dataclass_fields__
    kw = {n: getattr(profile, n) for n in fields}
    records = load_greenlight_raw_records(str(DATA), installation=installation, limit=None)
    window = split_greenlight_records_into_periods(records, period_days=1.0, stride_days=8.0, max_periods=1)[0]
    result = simulate_greenlight_open_loop(window, installation=installation, project=project, **kw)
    digest = hashlib.sha256()
    for s in result.samples:
        digest.update(
            struct.pack(
                "<ddd",
                s.simulated_air_temperature_c,
                s.simulated_vapour_pressure_pa,
                s.simulated_co2_ppm,
            )
        )
    return digest.hexdigest()


@unittest.skipUnless(DATA.exists(), "dataset not present")
class ReplayByteStabilityTest(unittest.TestCase):
    # Pins the replay trajectory so the calibration-forcing extraction is proven
    # behaviour-preserving. Captured on the pre-refactor code.
    EXPECTED = {
        ("HPS", "measured_replay"): "517136d1add1f8fbb891568d52cf61ae951ab690689a9b5483b55ac622c23962",
        ("HPS", "measured_replay_physical"): "e0914fa6e0e8e5531de4d0072051cbd9ae43e4cba994b64b9a640e1775512e83",
        ("LED", "measured_replay"): "fb892c417dbc58733c696cc199de2b179f2ebd24919b8b5bd7022f5eab165a60",
    }

    def test_replay_trajectories_are_byte_stable(self):
        for (installation, profile), expected in self.EXPECTED.items():
            with self.subTest(installation=installation, profile=profile):
                self.assertEqual(_replay_hash(installation, profile), expected)


if __name__ == "__main__":
    unittest.main()
