"""Isolated approval exercises for the browser's multi-template rules."""

import tempfile
import threading
import unittest

from hpc_core import SCRIPT, Workbench, WorkbenchError
from hpc_slurm import RemoteError
from hpc_trial_integration import TrialService


class MultiPolicyTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.service = TrialService(folder.name, localized_preview=True)
        self.work = self.service.work
        self.demos = self.service.demo_cases

    def rule(self, software, allowed=None):
        template = self.work.get(self.demos[software]["template"])
        return dict(template_run_id=template["run_id"], revision=template["current_rev"], hash=template["review_hash"],
                    partitions=["demo_cpu"], coordinate_paths=["inputs/cluster_seed.xyz"],
                    limits=dict(max_cpus_per_task=4, max_mem_gb=8, max_walltime_hours=1, max_array_tasks=1),
                    scientific_fields=allowed or {})

    def enable(self, count=5, hours=1, rules=None):
        allowed = {SCRIPT: {"energy_window": {"kind": "range", "min": 6, "max": 9}}}
        rules = rules if rules is not None else [self.rule("CREST", allowed), self.rule("Gaussian"), self.rule("ORCA")]
        return self.service.post("auto_policy", dict(action="enable", payload=dict(rules=rules, max_submissions=count,
                                                                                   valid_hours=hours)))["auto_policy"]

    def submit(self, software, case="pass"):
        selected = self.work.get(self.demos[software][case])
        return self.work.submit_auto(selected["run_id"], selected["current_rev"], selected["review_hash"], actor="codex")

    def test_batch_locks_distinct_programs_and_allowed_science_only(self):
        self.assertEqual(self.work.auto_policy()["status"], "disabled")
        policy = self.enable()
        self.assertEqual({rule["stages"][0] for rule in policy["rules"]}, {"CREST", "Gaussian", "ORCA"})
        for tool in ("CREST", "Gaussian", "ORCA"):
            self.assertEqual(self.submit(tool)["workflow_code"], "QUEUED")
            with self.assertRaises(WorkbenchError):
                self.submit(tool, "fail")
        with self.assertRaises(WorkbenchError):
            self.submit("CREST", "unlisted")
        self.assertEqual(self.work.auto_policy()["remaining_submissions"], 2)

    def test_manual_comparison_includes_only_confirmed_fields_and_complete_diff(self):
        self.enable()
        result = self.service.post("simulate_policy_cases", {})
        rows = {(row["program"], row["case"]): row for row in result["results"]}
        evidence = rows["CREST", "fail"]["evidence"]
        self.assertEqual(evidence["rows"], [dict(path=SCRIPT, field="energy_window",
                                                 label_key="editor.crest.energy_window", before="6.0", after="15.0",
                                                 scope=dict(kind="range", min=6, max=9))])
        self.assertIn("cluster_seed.xyz", evidence["diff"])
        self.assertIn("--ewin 15.0", evidence["diff"])
        unlocked = rows["CREST", "unlisted"]["evidence"]["rows"]
        self.assertEqual([(row["field"], row["before"], row["after"], row["scope"]) for row in unlocked],
                         [("method", "--gfn2", "--gfn1", None)])
        self.assertIsNone(rows["ORCA", "fail"]["evidence"]["rows"][0]["scope"])
        self.assertEqual(rows["Gaussian", "fail"]["evidence"]["rows"][0]["field"], "route")

    def test_manual_comparison_is_omitted_for_ambiguous_or_unreadable_input(self):
        scope = {SCRIPT: {"energy_window": dict(kind="range", min=6, max=9)}}
        original = self.rule("CREST", scope)
        model = self.work._files(self.work._load(original["template_run_id"]), original["revision"])
        unsafe = self.work.create_draft({**model, SCRIPT: model[SCRIPT].replace(b"--ewin 6.0", b"--ewin $RANGE")},
                                        "CREST", actor="codex")
        self.enable(rules=[original])
        with self.assertRaises(WorkbenchError) as failed:
            self.work.submit_auto(unsafe["run_id"], unsafe["current_rev"], unsafe["review_hash"], actor="codex")
        self.assertIsNone(failed.exception.evidence)
        self.work.auto_policy("revoke")
        clone = self.work.create_draft(model, "CREST", actor="codex")
        self.enable(rules=[original, dict(original, template_run_id=clone["run_id"], hash=clone["review_hash"])])
        result = self.service.post("simulate_policy_cases", {})
        crest = [row for row in result["results"] if row["program"] == "CREST"]
        self.assertTrue(crest)
        self.assertTrue(all(row["status"] == "manual" and "evidence" not in row for row in crest))

    def test_multiple_matches_and_motion_after_template_revision_go_to_review(self):
        crest = self.rule("CREST", {SCRIPT: {"energy_window": dict(kind="range", min=6, max=9)}})
        model = self.work._files(self.work._load(crest["template_run_id"]), crest["revision"])
        clone = self.work.create_draft(model, "CREST", actor="codex")
        self.enable(rules=[crest, dict(crest, template_run_id=clone["run_id"], revision=clone["current_rev"], hash=clone["review_hash"])])
        with self.assertRaisesRegex(WorkbenchError, "多条"):
            self.submit("CREST")
        self.work.auto_policy("revoke")
        self.enable(rules=[crest])
        self.work.freeze_revision(crest["template_run_id"])
        with self.assertRaisesRegex(WorkbenchError, "版本"):
            self.submit("CREST")
        self.assertEqual(self.work.auto_policy()["remaining_submissions"], 5)

    def test_pause_rule_revoke_and_expiry(self):
        policy = self.enable()
        rule = next(row for row in policy["rules"] if row["stages"] == ["Gaussian"])
        self.service.post("auto_policy", dict(action="pause", payload={"rule_id": rule["rule_id"]}))
        with self.assertRaisesRegex(WorkbenchError, "暂停"):
            self.submit("Gaussian")
        self.assertEqual(self.submit("ORCA")["workflow_code"], "QUEUED")
        self.service.post("auto_policy", dict(action="revoke", payload={"rule_id": rule["rule_id"]}))
        with self.assertRaisesRegex(WorkbenchError, "撤销"):
            self.submit("Gaussian")
        self.work.auto_policy("revoke")
        self.assertEqual(self.enable(hours=1e-12)["status"], "expired")
        with self.assertRaisesRegex(WorkbenchError, "到期"):
            self.submit("Gaussian")

    def test_shared_quota_and_uncertain_receipt_are_reserved_once(self):
        self.enable(count=1)
        transport = self.service.transport
        original = transport.submit
        entered, release = threading.Event(), threading.Event()
        results = []

        def lose_receipt(*args):
            original(*args)
            entered.set()
            if not release.wait(5):
                raise RuntimeError("test timed out")
            raise RemoteError("simulated uncertain receipt")

        transport.submit = lose_receipt
        thread = threading.Thread(target=lambda: results.append(self.submit("Gaussian")))
        thread.start()
        try:
            self.assertTrue(entered.wait(5))
            with self.assertRaisesRegex(WorkbenchError, "用尽"):
                self.submit("ORCA")
        finally:
            release.set()
            thread.join(5)
        self.assertEqual(results[0]["workflow_code"], "SUBMIT_UNKNOWN")
        with self.assertRaises(WorkbenchError):
            self.submit("Gaussian")
        reconciled = self.work.reconcile_submit(results[0]["run_id"])
        self.assertEqual(reconciled["workflow_code"], "QUEUED")
        self.assertEqual(self.work.auto_policy()["remaining_submissions"], 0)

    def test_legacy_workbench_rejects_multi_rules_and_entire_route_is_never_variable(self):
        legacy = Workbench(self.work.root, transport=self.service.transport)
        with self.assertRaises(WorkbenchError):
            legacy.auto_policy("enable", dict(rules=[self.rule("ORCA")], max_submissions=2, valid_hours=1))
        route = self.rule("Gaussian", {"inputs/demo.gjf": {"route": dict(kind="choices", values=["#p HF/3-21G"])}})
        with self.assertRaises(WorkbenchError):
            self.enable(rules=[route])
        self.assertEqual(self.work.auto_policy()["status"], "disabled")
