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
    # Pins the replay trajectory so refactors are proven behaviour-preserving. A hash that
    # moves is a regression UNLESS a deliberate physics change is being landed, in which case
    # re-pin here and record why -- an undocumented re-pin turns this test into a rubber stamp.
    #
    # Re-pinned 2026-07-29 for a3cf6a6, which derives the CO2 and vapour air capacitances from
    # the greenhouse height instead of leaving them at class defaults implying a 4.0 m and a
    # 1.35 m house against a measured 6.2 m. All three states move, including temperature:
    # the vapour and CO2 states feed photosynthesis and transpiration, which move the crop
    # state and hence LAI, which changes the solar canopy/floor split and so the air's solar
    # gain. Out of sample over 14 strided periods the effect is vapour RMSE -4 to -6 %, CO2
    # +11 to +16 % (its calibration was fitted around the 4.0 m depth) and temperature
    # unchanged to two decimals.
    EXPECTED = {
        ("HPS", "measured_replay"): "cb4dbe995dbe4dbf1a5d60d58e84dc003d428094db976390b0c159b67e6ab7bb",
        ("HPS", "measured_replay_physical"): "2770d49f03c5c0d2aad58d620237f30dcfd9ca1510613d89732770973d175401",
        ("LED", "measured_replay"): "100ec1c8044eb35fb8607976372828e681a38e654cec8eddfece72c9ebe6804c",
    }

    def test_replay_trajectories_are_byte_stable(self):
        for (installation, profile), expected in self.EXPECTED.items():
            with self.subTest(installation=installation, profile=profile):
                self.assertEqual(_replay_hash(installation, profile), expected)


if __name__ == "__main__":
    unittest.main()
