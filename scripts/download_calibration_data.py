"""Download and prepare external calibration datasets for GreenFlux.

The script uses public 4TU.ResearchData file URLs and writes extracted data into
the layout expected by GreenFlux loaders:

    data/raw/agc_2019/
    data/raw/greenlight_led_hps/

Raw datasets are intentionally ignored by git.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path


DATA_4TU_BASE = "https://data.4tu.nl"


@dataclass(frozen=True)
class RemoteFile:
    label: str
    filename: str
    url: str


AGC_ARCHIVE = RemoteFile(
    label="AGC 2019 archive",
    filename="AutonomousGreenhouseChallenge_edition2.7z",
    url=f"{DATA_4TU_BASE}/file/8b35675d-7549-49cc-a8c3-dedec8d3f23e/12ed099a-41b1-4a1c-a7be-12b588f2e34a",
)


GREENLIGHT_FILES = (
    RemoteFile(
        label="GreenLight readme",
        filename="greenlight_Readme.txt",
        url=f"{DATA_4TU_BASE}/file/78968e1b-eaea-4f37-89f9-2b98ba3ed865/48322cd9-9794-4f22-ba8b-2e41e10f1777",
    ),
    RemoteFile(
        label="GreenLight methodology",
        filename="greenlight_Methodology.txt",
        url=f"{DATA_4TU_BASE}/file/78968e1b-eaea-4f37-89f9-2b98ba3ed865/5846dd98-6c33-4221-b702-a4601164d066",
    ),
    RemoteFile(
        label="GreenLight processed data",
        filename="greenlight_Processed_data.zip",
        url=f"{DATA_4TU_BASE}/file/78968e1b-eaea-4f37-89f9-2b98ba3ed865/d5c5962c-8f05-44b7-910a-b8c4c24c1bd8",
    ),
    RemoteFile(
        label="GreenLight raw data",
        filename="greenlight_Raw_data.zip",
        url=f"{DATA_4TU_BASE}/file/78968e1b-eaea-4f37-89f9-2b98ba3ed865/b1b18804-6d23-42f6-8e8e-4e3c72652973",
    ),
)


AGC_EXPECTED_FILES = (
    "Weather/Weather.csv",
    "Reference/GreenhouseClimate.csv",
    "Reference/CropParameters.csv",
    "Reference/Production.csv",
    "Reference/TomQuality.csv",
)


GREENLIGHT_EXPECTED_FILES = (
    "Raw data/Weather raw.csv",
    "Raw data/HPS raw.csv",
    "Raw data/LED raw.csv",
    "Processed data/dataHPS.csv",
    "Processed data/dataLED.csv",
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", choices=("all", "agc", "greenlight"), default="all")
    parser.add_argument("--raw-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--download-root", type=Path, default=Path("data/downloads"))
    parser.add_argument("--force", action="store_true", help="redownload files that already exist")
    parser.add_argument("--no-download", action="store_true", help="use existing downloaded files only")
    parser.add_argument("--no-extract", action="store_true", help="download files without extracting archives")
    parser.add_argument("--verify-only", action="store_true", help="only check the expected data layout")
    parser.add_argument(
        "--agc-archive",
        type=Path,
        default=None,
        help="existing AGC .7z archive to extract instead of the default downloaded path",
    )
    parser.add_argument(
        "--greenlight-raw-archive",
        type=Path,
        default=None,
        help="existing GreenLight raw-data zip to extract instead of the default downloaded path",
    )
    parser.add_argument(
        "--greenlight-processed-archive",
        type=Path,
        default=None,
        help="existing GreenLight processed-data zip to extract instead of the default downloaded path",
    )
    args = parser.parse_args(argv)

    if args.verify_only:
        return _verify_and_print(args.dataset, args.raw_root)

    args.raw_root.mkdir(parents=True, exist_ok=True)
    args.download_root.mkdir(parents=True, exist_ok=True)

    if args.dataset in {"all", "agc"}:
        _prepare_agc(args)
    if args.dataset in {"all", "greenlight"}:
        _prepare_greenlight(args)

    return _verify_and_print(args.dataset, args.raw_root)


def _prepare_agc(args: argparse.Namespace) -> None:
    archive = args.agc_archive or args.download_root / AGC_ARCHIVE.filename
    if args.agc_archive is None and not args.no_download:
        download_file(AGC_ARCHIVE, archive, force=args.force)
    if args.no_extract:
        return
    destination = args.raw_root / "agc_2019"
    try:
        extract_7z_archive(archive, destination)
    except RuntimeError as exc:
        print(f"warning: {exc}", file=sys.stderr)
        print(
            "AGC archive was not extracted. Install p7zip/7zip or extract "
            f"`{archive}` manually into `{destination}`.",
            file=sys.stderr,
        )


def _prepare_greenlight(args: argparse.Namespace) -> None:
    paths: dict[str, Path] = {}
    for remote in GREENLIGHT_FILES:
        destination = args.download_root / remote.filename
        if not args.no_download:
            download_file(remote, destination, force=args.force)
        paths[remote.filename] = destination

    raw_root = args.raw_root
    for filename in ("greenlight_Readme.txt", "greenlight_Methodology.txt"):
        source = paths[filename]
        if source.exists():
            shutil.copy2(source, raw_root / filename)

    if args.no_extract:
        return

    greenlight_root = raw_root / "greenlight_led_hps"
    raw_archive = args.greenlight_raw_archive or paths["greenlight_Raw_data.zip"]
    processed_archive = args.greenlight_processed_archive or paths["greenlight_Processed_data.zip"]
    extract_zip_archive(raw_archive, greenlight_root)
    extract_zip_archive(processed_archive, greenlight_root)


def download_file(remote: RemoteFile, destination: Path, *, force: bool = False) -> Path:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() and not force:
        print(f"exists: {destination}")
        return destination

    print(f"download: {remote.label} -> {destination}")
    request = urllib.request.Request(remote.url, headers={"User-Agent": "greenflux-data-downloader/0.1"})
    tmp = destination.with_suffix(destination.suffix + ".part")
    with urllib.request.urlopen(request) as response, tmp.open("wb") as handle:
        shutil.copyfileobj(response, handle)
    tmp.replace(destination)
    return destination


def extract_zip_archive(archive: Path, destination: Path) -> None:
    if not archive.exists():
        raise FileNotFoundError(f"missing zip archive: {archive}")
    print(f"extract: {archive} -> {destination}")
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as zip_handle:
        safe_extract_zip(zip_handle, destination)


def safe_extract_zip(zip_handle: zipfile.ZipFile, destination: Path) -> None:
    root = destination.resolve()
    for member in zip_handle.infolist():
        target = (destination / member.filename).resolve()
        if target != root and root not in target.parents:
            raise ValueError(f"zip member escapes destination: {member.filename}")
    zip_handle.extractall(destination)


def extract_7z_archive(archive: Path, destination: Path) -> None:
    if not archive.exists():
        raise FileNotFoundError(f"missing 7z archive: {archive}")
    executable = find_7z_executable()
    if executable is None:
        raise RuntimeError("could not find a 7z executable (`7z`, `7zz` or `7za`) on PATH")
    print(f"extract: {archive} -> {destination}")
    destination.mkdir(parents=True, exist_ok=True)
    subprocess.run([executable, "x", str(archive), f"-o{destination}", "-y"], check=True)


def find_7z_executable() -> str | None:
    for name in ("7z", "7zz", "7za"):
        path = shutil.which(name)
        if path:
            return path
    return None


def missing_expected_files(root: Path, expected_files: tuple[str, ...]) -> tuple[Path, ...]:
    return tuple(root / relative for relative in expected_files if not (root / relative).exists())


def _verify_and_print(dataset: str, raw_root: Path) -> int:
    checks: list[tuple[str, Path, tuple[str, ...]]] = []
    if dataset in {"all", "agc"}:
        checks.append(("AGC 2019", raw_root / "agc_2019", AGC_EXPECTED_FILES))
    if dataset in {"all", "greenlight"}:
        checks.append(("GreenLight LED/HPS", raw_root / "greenlight_led_hps", GREENLIGHT_EXPECTED_FILES))

    missing: list[Path] = []
    for label, root, expected in checks:
        dataset_missing = list(missing_expected_files(root, expected))
        if dataset_missing:
            print(f"{label}: missing {len(dataset_missing)} expected files")
            for path in dataset_missing:
                print(f"  - {path}")
            missing.extend(dataset_missing)
        else:
            print(f"{label}: OK at {root}")

    if missing:
        return 1
    print("data layout is ready")
    print("preview command: uv run python examples/inspect_calibration_datasets.py")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
