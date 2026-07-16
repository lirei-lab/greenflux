import unittest

from greenflux.provenance import RunProvenance


class RunProvenanceTest(unittest.TestCase):
    def test_create_fills_version_and_timestamp(self):
        prov = RunProvenance.create(
            kind="study", run_id="s1", project_id="p", metrics={"score": 1.0}
        )
        self.assertEqual(prov.kind, "study")
        self.assertEqual(prov.run_id, "s1")
        self.assertEqual(prov.project_id, "p")
        self.assertTrue(prov.greenflux_version)
        self.assertTrue(prov.created_at_utc)
        self.assertEqual(prov.metrics["score"], 1.0)

    def test_explicit_version_and_timestamp_preserved(self):
        prov = RunProvenance.create(
            kind="experiment", run_id="e1", project_id="p",
            created_at_utc="2026-07-16T00:00:00Z", greenflux_version="9.9.9",
        )
        self.assertEqual(prov.created_at_utc, "2026-07-16T00:00:00Z")
        self.assertEqual(prov.greenflux_version, "9.9.9")

    def test_to_dict_shape(self):
        prov = RunProvenance.create(
            kind="study", run_id="s1", project_id="p", tags=("demo",), notes="n"
        )
        d = prov.to_dict()
        self.assertEqual(
            set(d),
            {"kind", "run_id", "project_id", "greenflux_version", "created_at_utc",
             "metrics", "tags", "notes"},
        )
        self.assertEqual(d["tags"], ["demo"])
        self.assertEqual(d["kind"], "study")

    def test_invalid_kind_rejected(self):
        with self.assertRaises(ValueError):
            RunProvenance.create(kind="banana", run_id="x", project_id="p")


if __name__ == "__main__":
    unittest.main()
