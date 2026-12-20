"""Desktop simulator must serve only its own existing, task-bound logs."""

import tempfile
import unittest
from unittest.mock import patch

from hpc_trial_integration import TrialService
from hpc_trial_readonly import ReadOnlyTrialService


class SimulatedLogsTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        demo = TrialService(folder.name)
        self.transport = demo.transport
        self.reader = ReadOnlyTrialService(demo.work.root, transport=self.transport)

    def test_all_five_desktop_examples_have_scoped_status_and_bounded_logs(self):
        expected = {
            "001_crest": ("COMPLETED", "CREST TERMINATED NORMALLY"),
            "002_gaussian": ("COMPLETED", "Normal termination of Gaussian"),
            "003_crest": ("RUNNING", None),
            "007_nqcc": ("FAILED", "SCF convergence failed"),
            "009_gaussian": ("COMPLETED", "Normal termination of Gaussian"),
        }
        with patch("subprocess.run", side_effect=AssertionError("Unexpected external command")):
            for key, (state, marker) in expected.items():
                with self.subTest(run_id=key):
                    self.assertEqual(self.reader.live_status(key)["rows"][0]["state"], state)
                    result = self.reader.live_log(key, "0")
                    if marker:
                        self.assertEqual(result["status"], "ok")
                        self.assertIn(marker, result["text"])
                    else:
                        self.assertEqual(result["status"], "not_found")
                        self.assertNotIn("text", result)

    def test_log_requires_same_job_directory_task_and_declared_name(self):
        record = self.reader._read_run("007_nqcc")
        job = record["slurm_job_id"]
        directory = record["submitted_dir"]
        root = self.reader.work.remote_root
        name = record["tasks"][0]["log_evidence"]["path"]
        query = self.transport.known_status(job)
        self.assertEqual(list(query), [job])
        self.assertEqual(query[job]["workdir"], directory)
        self.assertEqual(self.transport.known_status("99999"), {})
        with self.assertRaises(ValueError):
            self.transport.known_status(job + ",99999")
        with self.assertRaises(ValueError):
            self.transport.log_tails(directory, {"0": [name]}, 1, project_root=root + "-other")
        self.assertEqual(self.transport.log_tails(directory, {"1": [name], "0": ["unknown.log"]}, 1), {})
        self.assertEqual(self.transport.log_tails(directory, {"0": "../" + name}, 1), {})
        self.assertEqual(self.transport.log_tails(directory + "-other", {"0": [name]}, 1), {})
        self.assertEqual(self.transport.log_tails(directory, {"0": [name]}, 1, project_root=root),
                         {"0": (name, "ORCA FINISHED BY ERROR TERMINATION\n")})
        self.transport.logs[directory] = "x" * 70000 + "\nlast\n"
        self.assertEqual(self.transport.log_tails(directory, {"0": [name]}, 80), {"0": (name, "last\n")})
        self.transport.jobs[directory + "-other"] = self.transport.jobs.pop(directory)
        self.assertEqual(self.reader.live_log("007_nqcc", "0")["status"], "unverified")
        self.assertEqual(self.transport.log_tails(directory, {"0": [name]}, 1), {})
