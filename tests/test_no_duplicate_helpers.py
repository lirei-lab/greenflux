"""Identical helpers defined in more than one module are a maintenance trap.

Measured 2026-08-04: `clamp` existed three times -- controls/base.py and crop/_math.py were
byte-identical, controls/climate.py differed only by having defaults -- and `timestamp_run_id`
twice, identically. The studies layer copied it from the projects layer instead of importing.

Scoped to public names, as the test name says. Underscore-prefixed helpers are module-private by
convention and the package has ten of them repeated across unrelated modules (`_percentile`,
`_write_report`, `_require_positive` and so on); folding those together is a separate decision
about which layer should own each, not part of this cleanup.
"""

import ast
import collections
import pathlib
import unittest

# ThermalScreen legitimately names two different concepts: a graph asset in assets.py and an
# energy balance in components/screen.py. air_through_screen in flows/ is a documented thin
# delegate to components/screen.py. Both are allowed; the point is that they are decided, not
# accidental.
ALLOWED_SHARED_NAMES = frozenset({
    "ThermalScreen",
    "air_through_screen",
    "AirThroughScreenResult",
    "air_through_screen_air_exchange_rate",
})


class NoDuplicateHelpersTest(unittest.TestCase):
    def test_no_public_name_is_defined_in_two_modules(self):
        definitions = collections.defaultdict(list)
        for path in pathlib.Path("src/greenflux").rglob("*.py"):
            tree = ast.parse(path.read_text())
            for node in tree.body:
                if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and not node.name.startswith("_"):
                    definitions[node.name].append(str(path))

        duplicated = {
            name: paths
            for name, paths in definitions.items()
            if len(paths) > 1 and name not in ALLOWED_SHARED_NAMES
        }

        self.assertEqual(duplicated, {})
