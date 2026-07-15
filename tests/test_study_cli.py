import pathlib
import tempfile
import unittest
from unittest import mock


class StudyCliTest(unittest.TestCase):
    def test_study_run_invokes_runner_and_writes(self):
        from greenflux.cli import main

        study = mock.Mock(study_id="demo")
        with mock.patch("greenflux.cli.load_study", return_value=study) as load, \
             mock.patch("greenflux.cli.run_study", return_value={"status": "optimal"}) as run, \
             mock.patch("greenflux.cli.study_results_dir") as results_dir:
            tmp = pathlib.Path(tempfile.mkdtemp())
            results_dir.return_value = tmp
            rc = main(["study", "run", "studies/demo/study.json",
                       "--projects-root", "projects", "--data-root", "data/raw"])
        self.assertEqual(rc, 0)
        load.assert_called_once()
        run.assert_called_once()
        self.assertTrue((tmp / "result.json").exists())


if __name__ == "__main__":
    unittest.main()
