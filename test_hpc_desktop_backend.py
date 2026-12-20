"""Isolated desktop acceptance tests. No user ledger or real Slurm transport."""
import json
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from hpc_core import SCRIPT
from hpc_desktop import ProjectRegistry
from hpc_desktop_queue import QueueView
from hpc_trial_integration import TrialService, SCRIPT_TEXT
from hpc_trial_policy import DesktopSubmissionWorkbench


def observation(state, code="", where="/demo/job"):
    return dict(state=state, exit=code, workdir=where)


class QueueTests(unittest.TestCase):
    def test_retest_failure_keeps_last_snapshot_and_never_marks_it_fresh(self):
        from hpc_slurm import RemoteError
        def read(_):
            if seen:
                raise RemoteError("synthetic disconnect")
            seen.append(True)
            return {}, {"82": observation("RUNNING")}
        seen = []
        view = QueueView({"sim": ("Sim", SimpleNamespace(transport=None), [])}, read)
        first = view.connect("sim")
        retry = view.connect("sim")
        self.assertEqual(retry["jobs"], first["jobs"])
        self.assertEqual(retry["status"], "stale")
        self.assertEqual(retry["last_success_at"], first["last_success_at"])

    def test_poll_does_not_hold_connection_lock_or_revive_disconnected_queue(self):
        started, release, disconnected = threading.Event(), threading.Event(), threading.Event()
        def reader(_):
            started.set()
            release.wait(4)
            return {}, {"11": observation("RUNNING")}
        view = QueueView({"sim": ("Sim", SimpleNamespace(transport=None), [])}, reader)
        result = []
        poll = threading.Thread(target=lambda: result.append(view.jobs()))
        poll.start()
        self.assertTrue(started.wait(2))
        def detach():
            view.disconnect()
            disconnected.set()
        off = threading.Thread(target=detach)
        off.start()
        try:
            self.assertTrue(disconnected.wait(1))
        finally:
            release.set()
            off.join(5)
            poll.join(5)
        self.assertEqual(result[0]["status"], "disconnected")
        self.assertFalse(view.jobs()["jobs"])

    def test_task_diagnosis_survives_refresh_only_for_same_assignment(self):
        ticks = [0]
        receipt = dict(connection_id="sim", id="11_1", workdir="/demo/job", software="gaussian",
                       project=dict(id="p", label="Demo", run_id="11_1"))
        seen = []
        def tail(directory, task):
            seen.append(task)
            return dict(status="ok", candidate="c06", text="Convergence failure\nError termination")
        server = SimpleNamespace(transport=SimpleNamespace(gaussian_task_tail=tail))
        job = observation("COMPLETED", "0:0")
        view = QueueView({"sim": ("Sim", server, [])}, lambda _: ({"11_1": job}, {}),
                         clock=lambda: ticks[0], receipts=lambda: [receipt])
        self.assertEqual(view.jobs()["jobs"][0]["program_status"], "unverified")
        self.assertEqual(view.detail("11_1")["log"]["reason_code"], "scf_not_converged")
        for t in (1, 35, 70):
            ticks[0] = t
            snap = view.jobs()
            item = snap["jobs"][0]
            self.assertEqual((item["program_status"], item["candidate"]), ("failed", "c06"))
            self.assertEqual(snap["batches"][0]["reasons"], {"scf_not_converged": 1})
            self.assertNotIn("/demo/job", json.dumps(snap))
        self.assertEqual(seen, ["1"])
        ticks[0] = 110
        receipt["workdir"] = job["workdir"] = "/demo/another"
        self.assertEqual(view.jobs()["jobs"][0]["program_status"], "unverified")
        view.detail("11_1")
        ticks[0] = 145
        job.update(state="PENDING", exit="")
        self.assertEqual(view.jobs()["jobs"][0]["program_status"], "unverified")
        view.disconnect()
        self.assertFalse(view.jobs()["batches"])


class DesktopBackendTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.demo = TrialService(tmp.name)
        self.work = self.demo.work
        self.slurm = self.demo.transport
        self.registry = ProjectRegistry(self.root / "desktop.json", self.root / "prefs.json",
                                        [self.work.root], simulation=(self.work.root, self.slurm))
        self.key = self.registry.list()["projects"][0]["id"]
        self.view = QueueView(self.registry.connection_services(), reader=lambda _: ({}, {}), auto_connect=False)
        self.view.connect("simulation")
        self.run = self.demo.demo_cases["Gaussian"]["pass"]

    def action(self, name, data=None):
        return self.registry.approval(self.key, self.view, name, data)

    def version(self, key=None):
        row = self.work.get(key or self.run)
        return dict(run_id=row["run_id"], revision=row["current_rev"], hash=row["review_hash"])

    def manual(self):
        frozen = self.version()
        review = self.action("review", frozen)
        return dict(frozen, connection_epoch=review["connection_epoch"], connection_id=review["connection"]["id"])

    def enable(self):
        templates = self.action("view")["templates"]
        rules = []
        for tool in ("Gaussian", "ORCA"):
            entry = next(t for t in templates if t["template_run_id"] == self.demo.demo_cases[tool]["template"])
            rules.append({k: entry[k] for k in ("template_run_id", "revision", "hash", "partitions",
                                                "coordinate_paths", "limits")})
            rules[-1]["scientific_fields"] = {}
        self.assertEqual(self.action("enable", dict(rules=rules, max_submissions=3, valid_hours=1))["status"], "ok")

    def test_array_uses_own_log_not_failed_batch_and_separates_scheduler(self):
        script = SCRIPT_TEXT.replace(b"#!/bin/bash", b"#!/bin/bash\n#SBATCH --array=1-4")
        draft = self.work.create_draft({SCRIPT: script}, "Gaussian", steps=[
            dict(id="opt", label="Geometry", program="Gaussian")])
        key = draft["run_id"]
        rec = self.work.approve_and_submit(key, draft["current_rev"], draft["review_hash"])
        jid = rec["slurm_job_id"]
        entries = {jid + "_" + tid: observation(state, code, rec["submitted_dir"])
                   for tid, state, code in [("1", "COMPLETED", "0:0"), ("2", "FAILED", "1:0"),
                                            ("3", "FAILED", "1:0"), ("4", "COMPLETED", "0:0")]}
        self.slurm.states.update(entries)
        with patch.object(self.slurm, "status", return_value=entries):
            self.work.refresh_status([key])
        _, _, requests = self.work._log_requests(key, 60)
        logs = {"1": "Normal termination of Gaussian", "2": "Error termination"}
        self.work._store_log_tails(key, jid, requests, {k: (requests[k][0], v) for k,v in logs.items()}, 60)
        view = QueueView(self.registry.connection_services(), lambda _: (entries, {}))
        snap = view.jobs()
        by_id = {j["id"]: j for j in snap["jobs"]}
        self.assertEqual([by_id[j]["program_status"] for j in entries],
                         ["succeeded", "failed", "unverified", "unverified"])
        self.assertEqual([by_id[j]["status"] for j in entries],
                         ["succeeded", "program_failed", "scheduler_failed", "completed_unverified"])
        self.assertEqual(by_id[jid + "_1"]["step_title"], "Geometry")
        batch, = snap["batches"]
        self.assertEqual((batch["total"], batch["done"], batch["failed"], batch["succeeded"]), (4, 4, 2, 1))
        member = view.services["simulation"][2][0][1]
        with patch.object(member, "live_log", return_value=dict(status="ok", text="Normal termination of Gaussian")):
            self.assertEqual(view.detail(jid + "_1")["log"]["program_status"], "succeeded")
            self.assertEqual(view.detail(jid + "_4")["job"]["program_status"], "succeeded")
        self.assertEqual(view.jobs()["batches"][0]["succeeded"], 2)

    def test_home_is_local_scoped_and_excludes_archived_and_trash(self):
        self.view.disconnect()
        home = self.registry.records(self.key)["overview"]
        self.assertTrue(any(x["kind"] == "confirm_input" for x in home["decisions"]))
        self.assertTrue(any(x["run_id"] == "003_crest" for x in home["active"]))
        self.assertTrue(any(x["run_id"] == "001_crest" for x in home["recent_results"]))
        for private in ("008_crest", "009_gaussian", "review_hash", "log_evidence", "verification",
                        "remote_dir", "submit_token", str(self.root)):
            self.assertNotIn(private, json.dumps(home))
        self.assertTrue(home["workflows"])
        pending = self.action("view")["pending"]
        self.assertTrue(next(row for row in pending if row["workflow_code"] == "NEEDS_INPUT")["questions"])
        self.assertNotIn("tasks", pending[0])

    def test_missing_browser_response_recovers_same_receipt_offline(self):
        data = self.manual()
        before = len(self.slurm.jobs)
        with patch.object(DesktopSubmissionWorkbench, "_view", side_effect=OSError("view after receipt")):
            result = self.action("approve", data)
        self.assertTrue(result["existing"])
        self.view.disconnect()
        found = self.action("receipt", self.version())
        self.assertEqual(found["receipt_state"], "accepted")
        self.assertEqual(found["job_id"], result["job_id"])
        self.assertEqual(self.action("receipt", dict(self.version(), hash="a"*64))["status"], "rejected")
        self.assertEqual(self.action("approve", data)["job_id"], found["job_id"])
        self.assertEqual(len(self.slurm.jobs), before + 1)

    def test_changed_project_target_invalidates_confirmation(self):
        data = self.manual()
        path = self.work.root / "project.json"
        config = json.loads(path.read_text(encoding="utf-8"))
        path.write_text(json.dumps(dict(config, remote_root="/changed")), encoding="utf-8")
        before = len(self.slurm.jobs)
        self.assertEqual(self.action("approve", data)["error_key"], "approval_connection_changed")
        self.assertEqual(len(self.slurm.jobs), before)

    def test_registered_array_is_one_local_decision_with_preserved_children(self):
        folder = self.root / "folder"
        folder.mkdir()
        reg = ProjectRegistry(self.root / "catalog.json", self.root / "absent.json", [folder])
        key = reg.list()["projects"][0]["id"]
        rows = [dict(connection_id="sim", job_id=f"71_{n}", project=str(folder), workdir="/sim/job",
                     software="gaussian", slurm_state="FAILED" if n < 3 else "COMPLETED") for n in (1, 2, 3)]
        (self.root / "receipts.json").write_text(json.dumps({"jobs": rows}), encoding="utf-8")
        result = reg.records(key)
        self.assertEqual([r["job_id"] for r in result["runs"]], ["71_1", "71_2", "71_3"])
        decision, = result["overview"]["decisions"]
        self.assertEqual(decision["software"], "Gaussian")
        self.assertEqual(decision["progress"]["failed"], 2)
        self.assertEqual(decision["progress"]["completed_unverified"], 1)
        self.assertNotIn("/sim/job", json.dumps(result))

    def test_unpersisted_return_becomes_unconfirmed_then_reconciles_once(self):
        data = self.manual()
        before = len(self.slurm.jobs)
        with patch.object(DesktopSubmissionWorkbench, "_accept", side_effect=OSError("write interrupted")):
            result = self.action("approve", data)
        self.assertEqual(result["receipt_state"], "unconfirmed")
        self.assertFalse(result["job_id"])
        self.assertEqual(self.action("receipt", self.version())["receipt_state"], "unconfirmed")
        self.assertTrue(self.action("approve", data)["existing"])
        rec = self.action("reconcile", dict(run_id=self.run))
        self.assertEqual(rec["receipt_state"], "accepted")
        self.assertEqual(len(self.slurm.jobs), before + 1)

    def test_policy_pause_during_staging_blocks_dispatch(self):
        self.enable()
        started, release, paused = threading.Event(), threading.Event(), threading.Event()
        before = len(self.slurm.jobs)
        def delay(*args):
            started.set()
            release.wait(5)
            return "a"*64
        results = []
        def pause():
            if self.action("pause", {})["status"] == "ok":
                paused.set()
        with patch.object(self.slurm, "stage", side_effect=delay):
            submit = threading.Thread(target=lambda: results.append(self.action("submit_auto", self.version())))
            submit.start()
            self.assertTrue(started.wait(3))
            stop = threading.Thread(target=pause)
            stop.start()
            try:
                self.assertTrue(paused.wait(1))
            finally:
                release.set()
                submit.join(6)
                stop.join(6)
        self.assertEqual(results[0]["status"], "rejected")
        self.assertEqual(len(self.slurm.jobs), before)
        self.assertEqual(self.work.auto_policy()["remaining_submissions"], 3)

    def test_voided_template_cannot_authorize_but_other_rule_still_works(self):
        self.enable()
        self.work.void_draft(self.demo.demo_cases["Gaussian"]["template"])
        self.assertEqual(self.action("submit_auto", self.version())["status"], "manual_review")
        other = self.version(self.demo.demo_cases["ORCA"]["pass"])
        self.assertEqual(self.action("submit_auto", other)["status"], "ok")
        self.assertEqual(self.work.auto_policy()["remaining_submissions"], 2)

    def test_superseded_template_does_not_reactivate_automatic_rule(self):
        self.enable()
        key = self.demo.demo_cases["Gaussian"]["template"]
        self.work.return_for_revision(key, "Please revise")
        self.work.create_draft({SCRIPT: SCRIPT_TEXT}, "Gaussian", actor="codex", parent=key)
        self.assertEqual(self.work.get(key)["workflow_code"], "SUPERSEDED")
        self.assertEqual(self.action("submit_auto", self.version())["status"], "manual_review")
        self.assertEqual(self.work.auto_policy()["remaining_submissions"], 3)

    def test_offline_approval_preview_creates_no_lock_or_mutation(self):
        from test_hpc_trial_readonly import fingerprint
        self.view.disconnect()
        self.work.lock.unlink(missing_ok=True)
        before = fingerprint(self.work.root)
        self.registry.records(self.key)
        self.action("view")
        self.assertEqual(fingerprint(self.work.root), before)

    def test_automatic_acceptance_with_interrupted_response_spends_one_slot(self):
        self.enable()
        before = len(self.slurm.jobs)
        version = self.version()
        with patch.object(DesktopSubmissionWorkbench, "_view", side_effect=OSError("interrupted")):
            result = self.action("submit_auto", version)
        self.assertEqual(result["receipt_state"], "accepted")
        again = self.action("submit_auto", version)
        self.assertTrue(again["existing"])
        self.assertEqual(result["job_id"], again["job_id"])
        self.assertEqual(len(self.slurm.jobs), before + 1)
        self.assertEqual(self.work.auto_policy()["remaining_submissions"], 2)
