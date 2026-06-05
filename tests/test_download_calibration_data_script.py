import tempfile
import unittest
import zipfile
from pathlib import Path

from scripts.download_calibration_data import main, missing_expected_files, safe_extract_zip


class DownloadCalibrationDataScriptTest(unittest.TestCase):
    def test_safe_extract_zip_rejects_path_traversal(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "bad.zip"
            destination = Path(directory) / "out"
            with zipfile.ZipFile(archive, "w") as zip_handle:
                zip_handle.writestr("../escape.txt", "bad")

            with zipfile.ZipFile(archive) as zip_handle:
                with self.assertRaises(ValueError):
                    safe_extract_zip(zip_handle, destination)

    def test_safe_extract_zip_extracts_inside_destination(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "good.zip"
            destination = Path(directory) / "out"
            with zipfile.ZipFile(archive, "w") as zip_handle:
                zip_handle.writestr("Raw data/Weather raw.csv", "time,value\n0,1\n")

            with zipfile.ZipFile(archive) as zip_handle:
                safe_extract_zip(zip_handle, destination)

            self.assertTrue((destination / "Raw data" / "Weather raw.csv").exists())

    def test_missing_expected_files_reports_absent_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "present.csv").write_text("x\n", encoding="utf-8")

            missing = missing_expected_files(root, ("present.csv", "missing.csv"))

        self.assertEqual(tuple(path.name for path in missing), ("missing.csv",))

    def test_verify_only_returns_success_for_minimal_expected_layout(self):
        with tempfile.TemporaryDirectory() as directory:
            raw_root = Path(directory) / "raw"
            agc = raw_root / "agc_2019"
            greenlight = raw_root / "greenlight_led_hps"
            for relative in (
                agc / "Weather" / "Weather.csv",
                agc / "Reference" / "GreenhouseClimate.csv",
                agc / "Reference" / "CropParameters.csv",
                agc / "Reference" / "Production.csv",
                agc / "Reference" / "TomQuality.csv",
                greenlight / "Raw data" / "Weather raw.csv",
                greenlight / "Raw data" / "HPS raw.csv",
                greenlight / "Raw data" / "LED raw.csv",
                greenlight / "Processed data" / "dataHPS.csv",
                greenlight / "Processed data" / "dataLED.csv",
            ):
                relative.parent.mkdir(parents=True, exist_ok=True)
                relative.write_text("x\n", encoding="utf-8")

            exit_code = main(["--verify-only", "--raw-root", str(raw_root)])

        self.assertEqual(exit_code, 0)


if __name__ == "__main__":
    unittest.main()
