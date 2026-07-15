"""Run a bundled study programmatically and print a short summary.

Usage: python examples/run_study.py studies/plan_led_demo/study.json

The declarative studies live under studies/<id>/study.json and are also runnable via the CLI
(`greenflux study run studies/<id>/study.json`). This script shows the programmatic path.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from greenflux.studies.runners import run_study
from greenflux.studies.store import load_study

DEFAULT_STUDY = Path("studies/plan_led_demo/study.json")


def main() -> int:
    study_path = Path(sys.argv[1]) if len(sys.argv) > 1 else DEFAULT_STUDY
    study = load_study(study_path)
    result = run_study(study, projects_root=Path("projects"), data_root=Path("data/raw"))
    print(f"study '{study.study_id}' ({study.type}):")
    print(json.dumps(result, indent=2, sort_keys=True)[:2000])
    return 0


if __name__ == "__main__":
    sys.exit(main())
