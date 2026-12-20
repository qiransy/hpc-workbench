"""Desktop batch acceptance using only a temporary project and simulated Slurm."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hpc_core import SCRIPT, WorkbenchError
from hpc_desktop import ProjectRegistry
from hpc_desktop_queue import QueueView
from hpc_slurm import RemoteError
from hpc_trial_integration import TrialService, GAUSSIAN, SCRIPT_TEXT
from hpc_trial_policy import DesktopSubmissionWorkbench


class BatchTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        demo = TrialService(temp.name)
        self.work, self.scheduler = demo.work, demo.transport
        self.restart()
        self.view.connect("simulation")
        self.before = len(self.scheduler.jobs)
        self.a, self.b = self.make("1"), self.make("2")

    def restart(self):
        self.registry = ProjectRegistry(self.root / "desktop.json", self.root / "prefs.json",
                                        [self.work.root], simulation=(self.work.root, self.scheduler))
        self.key = self.registry.list()["projects"][0]["id"]
        self.view = QueueView(self.registry.connection_services(), reader=lambda _: ({}, {}), auto_connect=False)

    def make(self, x, purpose="Energy", batch="set1", model=None, script=SCRIPT_TEXT, **kw):
        inp = (model or GAUSSIAN.replace(b" Opt", b" SP")).replace(b"H 0 0 1", b"H 0 0 " + x.encode())
        return self.work.create_draft({SCRIPT: script, "inputs/job.gjf": inp}, "Gaussian", actor="codex",
                                      batch_id=batch, purpose=purpose, **kw)["run_id"]

    def call(self, action="view", **kw):
        return self.registry.approval(self.key, self.view, action, kw)

    def item(self, key):
        r = self.work.get(key)
        return dict(run_id=key, revision=r["current_rev"], hash=r["review_hash"])

    def plan(self):
        return self.call("batch_review", items=[self.item(self.a), self.item(self.b)])["approval"]

    def test_groups_and_exclusions(self):
        self.make("3", model=GAUSSIAN.replace(b"B3LYP", b"MP2"))
        self.make("4", purpose="Other")
        self.make("5", batch="set2")
        self.make("6", script=SCRIPT_TEXT.replace(b"8G", b"16G"))
        self.make("7", model=GAUSSIAN.replace(b"H 0 0 1", b"C 0 0 1"))
        self.make("8", questions=["Confirm"])
        groups = self.call()["groups"]
        group = next(g for g in groups if self.a in g["run_ids"])
        self.assertEqual(set(group["run_ids"]), {self.a, self.b})
        self.assertEqual(group["purpose"], "Energy")
        self.assertEqual(group["resources"]["cpus_per_task"], 4)
        self.assertEqual(len(self.scheduler.jobs), self.before)

    def test_full_check_before_first_job(self):
        plan = self.plan()
        for invalid in (dict(plan, items=plan["items"]*2), dict(plan, items=list(reversed(plan["items"])))):
            self.assertEqual(self.call("batch_approve", **invalid)["status"], "rejected")
        self.view.disconnect()
        self.view.connect("simulation")
        self.assertEqual(self.call("batch_approve", **plan)["status"], "rejected")
        plan = self.plan()
        self.work.freeze_revision(self.b)
        self.assertEqual(self.call("batch_approve", **plan)["status"], "rejected")
        self.assertEqual(len(self.scheduler.jobs), self.before)

    def test_38_conformers_split_and_submit_37(self):
        ids = [self.a, self.b] + [self.make(str(i)) for i in range(3, 38)]
        other = self.make("38", model=GAUSSIAN.replace(b" Opt", b" SP").replace(b"6-31G(d)", b"def2TZVP"))
        view = self.call()
        group = next(g for g in view["groups"] if self.a in g["run_ids"])
        exception = next(g for g in view["groups"] if other in g["run_ids"])
        self.assertEqual(exception["compare_to"], group["group_id"])
        self.assertEqual(exception["changes"][0]["field"], "route")
        self.assertEqual(set(ids), set(group["run_ids"]))
        plan = self.call("batch_review", items=[self.item(key) for key in ids])["approval"]
        self.assertEqual(self.call("batch_review", items=[self.item(self.a), self.item(other)])["status"], "rejected")
        result = self.call("batch_approve", **plan)
        self.assertEqual(len({r["job_id"] for r in result["results"]}), 37)
        self.assertEqual(len(self.scheduler.jobs), self.before + 37)
        self.assertEqual(self.work.get(other)["workflow_code"], "PENDING_REVIEW")

    def test_orca_xyzfile_and_ambiguous_input(self):
        from hpc_trial_integration import ORCA, IODINE
        def create(driver, xyz):
            files = {SCRIPT: SCRIPT_TEXT, "inputs/cluster_seed.xyz": xyz, "inputs/job.inp": driver}
            return self.work.create_draft(files, "ORCA", actor="agent", batch_id="xy", purpose="Properties",
                                          mapping={"0": {"input_rel": "inputs/job.inp"}})["run_id"]
        first = create(ORCA, IODINE)
        other = create(ORCA, IODINE.replace(b"3.2", b"3.3"))
        bad = create(ORCA.replace(b"cluster_seed", b"unrelated"), IODINE)
        group = next(g for g in self.call()["groups"] if first in g["run_ids"])
        self.assertEqual(set(group["run_ids"]), {first, other})
        self.assertEqual(self.call("batch_review", items=[self.item(bad)])["status"], "rejected")

    def test_frozen_file_tamper_aborts_before_upload(self):
        plan = self.plan()
        path = self.work.runs / self.b / "revisions/rev_001/files/inputs/job.gjf"
        path.write_bytes(b"modified")
        with patch.object(self.scheduler, "stage", side_effect=AssertionError("unexpected upload")):
            self.assertEqual(self.call("batch_approve", **plan)["status"], "rejected")
        self.assertEqual(len(self.scheduler.jobs), self.before)

    def test_connection_change_after_first_stops_further_submissions(self):
        plan = self.plan()
        submit = self.scheduler.submit
        def disconnect(*args):
            receipt = submit(*args)
            self.view.disconnect()
            return receipt
        with patch.object(self.scheduler, "submit", side_effect=disconnect):
            result = self.call("batch_approve", **plan)
        self.assertEqual([r["receipt_state"] for r in result["results"]], ["accepted", "not_attempted"])
        self.assertEqual(len(self.scheduler.jobs), self.before + 1)

    def test_receipts_survive_restart(self):
        plan = self.plan()
        result = self.call("batch_approve", **plan)
        self.assertEqual(result["status"], "ok")
        self.assertEqual(len({r["job_id"] for r in result["results"]}), 2)
        self.assertEqual(self.call("batch_approve", **plan)["status"], "rejected")
        self.restart()
        rows = [r for r in self.call()["history"] if r["run_id"] in (self.a, self.b)]
        self.assertEqual([r["decision"] for r in rows], ["batch", "batch"])
        self.assertTrue(all(r["job_id"] for r in rows))
        self.assertEqual(len(self.scheduler.jobs), self.before + 2)

    def test_lost_receipt_stops_queue(self):
        plan = self.plan()
        submit = self.scheduler.submit
        def lose(*args):
            submit(*args)
            raise RemoteError("lost")
        with patch.object(self.scheduler, "submit", side_effect=lose):
            result = self.call("batch_approve", **plan)
        self.assertEqual([r["receipt_state"] for r in result["results"]], ["unconfirmed", "not_attempted"])
        self.assertEqual(self.call("batch_approve", **plan)["status"], "rejected")
        self.assertTrue(self.call("reconcile", run_id=self.a)["job_id"])
        self.assertEqual(len(self.scheduler.jobs), self.before + 1)

    def test_return_is_version_bound(self):
        item = self.item(self.a)
        self.work.freeze_revision(self.a)
        self.assertEqual(self.call("return_for_revision", **item, reason="check")["status"], "rejected")
        item = self.item(self.a)
        self.view.disconnect()
        self.assertEqual(self.call("return_for_revision", **item, reason="check")["status"], "ok")
        self.restart()
        self.assertTrue(any(r["run_id"] == self.a and r["decision"] == "returned" for r in self.call()["history"]))
        with self.assertRaises(WorkbenchError):
            self.work.approve_and_submit(self.a, item["revision"], item["hash"])

    def test_scoped_agent_rule(self):
        plan = self.plan()
        response = self.call("enable_coordinates", **plan, max_submissions=2, valid_hours=1)
        self.assertEqual(response["status"], "ok")
        self.assertEqual(len(self.scheduler.jobs), self.before)
        agent = DesktopSubmissionWorkbench(self.work.root, transport=self.scheduler)
        def send(key):
            item = self.item(key)
            return agent.submit_auto(key, item["revision"], item["hash"])
        self.assertTrue(send(self.b)["slurm_job_id"])
        for bad in [self.make("4", model=GAUSSIAN), self.make("5", purpose="Geometry"),
                    self.make("6", batch="set2")]:
            with self.assertRaises(WorkbenchError):
                send(bad)
        self.call("pause")
        with self.assertRaises(WorkbenchError):
            send(self.a)
        self.assertEqual(len(self.scheduler.jobs), self.before + 1)

    def test_agent_cli_future_member_and_limit(self):
        from hpc_cli import execute, make_parser
        plan = self.plan()
        self.assertEqual(self.call("enable_coordinates", **plan, max_submissions=1, valid_hours=1)["status"], "ok")
        source = self.root / "source"
        (source / "inputs").mkdir(parents=True)
        script = source / "submit.slurm"
        script.write_bytes(SCRIPT_TEXT)
        (source / "inputs/job.gjf").write_bytes(GAUSSIAN.replace(b" Opt", b" SP").replace(b"H 0 0 1", b"H 0 0 1.4"))
        project = ["--project", str(self.work.root)]
        with patch("hpc_core.BitviseSlurm", return_value=self.scheduler):
            args = make_parser().parse_args(["draft", *project, "--script", str(script), "--input-root", str(source),
                                             "--inputs", str(source / "inputs"), "--stage", "Gaussian",
                                             "--batch-id", "set1", "--purpose", "Energy"])
            new = execute(args)
            self.assertEqual(len(self.scheduler.jobs), self.before)
            def send(key):
                item = self.item(key)
                return execute(make_parser().parse_args(["submit-auto", *project, "--run", key,
                                                         "--revision", item["revision"], "--hash", item["hash"]]))
            self.assertTrue(send(new["run_id"])["slurm_job_id"])
            with self.assertRaises(WorkbenchError):
                send(self.a)
        self.assertEqual(len(self.scheduler.jobs), self.before + 1)

    def test_project_badge_workflow_and_history(self):
        view = self.call()
        self.assertEqual(self.registry.list()["projects"][0]["pending_count"], len(view["pending"]))
        steps = [s for flow in self.registry.records(self.key)["overview"]["workflows"] for s in flow["steps"]]
        self.assertTrue(any(s.get("input_source", {}).get("kind") == "input" for s in steps))
        self.assertTrue(any(s.get("failure_summary", {}).get("failure.scf") == 1 for s in steps))
        self.assertNotIn(str(self.root), str(view["history"]))

    def test_edited_script_or_malformed_geometry_is_not_a_coordinate_change(self):
        keys = [self.make("3", script=SCRIPT_TEXT + b"echo additional\n"),
                self.make("4", model=GAUSSIAN.replace(b" Opt", b" SP").replace(b"0 1\r\nO", b"1 2\r\nO")),
                self.make("5", model=GAUSSIAN + b"--Link1--\n"),
                self.make("6", model=GAUSSIAN.replace(b" Opt", b" SP").replace(b"H 0 1 0", b"H 0 1 0 X"))]
        for key in keys:
            self.assertEqual(self.call("batch_review", items=[self.item(self.a), self.item(key)])["status"], "rejected")
        self.assertEqual(len(self.scheduler.jobs), self.before)
