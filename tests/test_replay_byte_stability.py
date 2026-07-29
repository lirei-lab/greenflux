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
    #
    # Re-pinned again for the vent-area export fix: project.json carried the CALIBRATED
    # roof-to-floor ratio (0.12 x the measured_replay multiplier) instead of the geometric
    # 0.12, so applying any profile multiplied a second time and this replay path -- which
    # does receive a project -- resolved 0.683 instead of the intended 0.286. Out of sample
    # the effect is small (HPS T 2.37 -> 2.34 C, RH 9.06 -> 8.83 %; LED flat), because the
    # measured winter vent openings are small enough that infiltration dominates the flow.
    #
    # Re-pinned a third time for 805c5f6, which restores the maintenance-respiration RGR factor
    # (TomatoYieldModel.mo:339-343) on leaf and stem. Crop physics feeds LAI, LAI feeds the solar
    # canopy/floor split, so every climate state moves. Worth noting the pattern: three of these
    # re-pins happened in one session, each legitimate. A stable hash never meant the model was
    # right -- only that it had not changed.
    EXPECTED = {
        ("HPS", "measured_replay"): "221549aadbf050a8d991e5cd94f0dfe502ff950e7e078589eaa3ed9a8364b61f",
        ("HPS", "measured_replay_physical"): "a4da9a3e6caf6c582e343e180c90d2d4e64e281cf414506b1470dac1da6d0ce8",
        ("LED", "measured_replay"): "bbce657dd2395f31327f36d888f9ebac03628c833ad6d17b395d17d9e78e1ce0",
    }

    def test_replay_trajectories_are_byte_stable(self):
        for (installation, profile), expected in self.EXPECTED.items():
            with self.subTest(installation=installation, profile=profile):
                self.assertEqual(_replay_hash(installation, profile), expected)


if __name__ == "__main__":
    unittest.main()
