import shlex
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from hpc_cli import make_parser
from hpc_core import SCRIPT, Workbench, WorkbenchError, sha
from hpc_slurm import BitviseSlurm, RemoteError, parse_status, relpath
from hpc_trial_integration import CREST_SCRIPT, GAUSSIAN, ORCA, TrialService

BATCH = """#!/bin/bash
#SBATCH --cpus-per-task=4
#SBATCH --mem=8G
#SBATCH --time=01:00:00
#SBATCH --array=7,19%2
echo "task $SLURM_ARRAY_TASK_ID"
"""
FILES = {SCRIPT: BATCH, "inputs/conf_007.gjf": "sample input 7\n", "inputs/conf_019.gjf": "sample input 19\n"}
MAPPING = {"7": {"input_rel": "inputs/conf_007.gjf", "output_rel": "logs/007.log"},
           "19": {"input_rel": "inputs/conf_019.gjf", "output_rel": "logs/019.log"}}
XYZ = b"1\n\nO 0.0 0.0 0.0\n"
ONE = BATCH.replace("#SBATCH --array=7,19%2", "#SBATCH --partition=compute").encode()


class SimulatedSlurm:
    def __init__(self):
        self.mode = "ok"
        self.calls = []
        self.found = set()
        self.statuses = {}
        self.pause = None
        self.results = {}
        self.log = "Convergence failure\nError termination from Gaussian\n"

    def stage(self, where, files, directives):
        if self.mode == "staging-crash":
            raise KeyboardInterrupt
        self.files = dict(files)
        return "a"*64

    def submit(self, where, token, seal):
        self.calls.append((where, token, seal))
        if self.pause:
            self.pause.wait(5)
        if self.mode == "lost-receipt":
            raise RemoteError("模拟：调度器接收后回传中断")
        return "845312;simulator"

    def reconcile(self, where, token, started_at):
        return self.found

    def status(self, ids):
        if self.mode == "offline":
            raise RemoteError("模拟断网")
        return self.statuses

    def tail(self, where, choices, uselines):
        return choices[0], self.log

    def inventory(self, where, **kwargs):
        return {name: dict(bytes=len(data), sha256=sha(data)) for name, data in self.results.items()}, []

    def download(self, where, entries, destination):
        for name in entries:
            path = destination / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(self.results[name])

    def test_connection(self):
        return "slurm simulator"


class WorkbenchTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        Workbench.init(self.temp.name, "/home/user/isolated")
        self.cluster = SimulatedSlurm()
        self.app = Workbench(self.temp.name, self.cluster)

    def tearDown(self):
        self.temp.cleanup()

    def draft(self):
        return self.app.create_draft(FILES, "Gaussian", mapping=MAPPING)

    def submit(self, rec, **kwargs):
        return self.app.approve_and_submit(rec["run_id"], rec["current_rev"], rec["review_hash"], **kwargs)

    def test_snapshot_and_approval_are_bound(self):
        rec = self.draft()
        key = rec["run_id"]
        changed = dict(rec["working_files"], **{"inputs/conf_019.gjf": "changed content\n"})
        saved = self.app.save_draft_working(key, changed, rec["remote_dir"], "change", rec["working_hash"])
        self.assertEqual(rec["revisions"][0]["files"]["inputs/conf_019.gjf"], "sample input 19\n")
        with self.assertRaises(WorkbenchError):
            self.submit(rec)
        diff = self.app.freeze_revision(key, expected_hash=saved["working_hash"])
        self.assertEqual(diff["current_rev"], "rev_002")
        result = self.submit(diff)
        self.assertEqual(result["slurm_job_id"], "845312")
        self.assertEqual(result["submitted_rev"], "rev_002")
        with self.assertRaises(WorkbenchError):
            self.app.void_draft(result["run_id"])
        self.assertEqual(self.cluster.files["inputs/conf_019.gjf"], b"changed content\n")
        self.assertIn("-", self.cluster.calls[0][0].rsplit("/", 1)[1])
        with self.assertRaises(WorkbenchError):
            self.submit(diff)

    def test_voided_draft_preserves_snapshot_and_blocks_old_approval(self):
        rec = self.app.create_draft(FILES, "Gaussian", actor="codex", mapping=MAPPING)
        key = rec["run_id"]
        expected = {key: {"rev": rec["current_rev"], "hash": rec["review_hash"]}}
        grant = self.app.manage_grants("create", dict(run_ids=[key], expected_scope=expected,
                                                     max_submissions=1, valid_hours=1))
        self.app.void_draft(key)
        reopened = Workbench(self.temp.name, self.cluster)
        saved = reopened.get(key)
        self.assertEqual(saved["workflow_code"], "VOIDED")
        self.assertEqual(saved["revisions"], rec["revisions"])
        self.assertEqual(saved["events"][-1][1:3], ("human", "作废草稿"))
        with self.assertRaises(WorkbenchError):
            self.submit(rec, grant_id=grant["grant_id"], actor="codex")
        copy = reopened.fork_run_as_draft(key)
        self.assertEqual(copy["parent_run"], key)
        self.assertEqual(copy["working_files"], rec["working_files"])
        self.assertFalse(self.cluster.calls)

    def test_missing_receipt_and_missing_history_never_releases(self):
        self.cluster.mode = "lost-receipt"
        rec = self.draft()
        result = self.submit(rec)
        self.assertEqual(result["workflow_code"], "SUBMIT_UNKNOWN")
        with self.assertRaises(WorkbenchError):
            self.app.void_draft(result["run_id"])
        reopened = Workbench(self.temp.name, self.cluster)
        self.assertEqual(reopened.reconcile_submit(rec["run_id"])["workflow_code"], "SUBMIT_UNKNOWN")
        with self.assertRaises(WorkbenchError):
            self.submit(rec)
        self.cluster.found = {"845312", "845312;simulator"}
        recovered = reopened.reconcile_submit(rec["run_id"])
        self.assertEqual(recovered["slurm_job_id"], "845312")
        self.assertEqual(len(self.cluster.calls), 1)

    def test_recovery_can_distinguish_staging_from_submitted(self):
        self.cluster.mode = "staging-crash"
        rec = self.draft()
        with self.assertRaises(KeyboardInterrupt):
            self.submit(rec)
        self.assertEqual(self.app.get(rec["run_id"])["workflow_code"], "SUBMITTING")
        self.assertEqual(self.app.reconcile_submit(rec["run_id"])["workflow_code"], "SUBMIT_FAILED")
        self.assertEqual(self.cluster.calls, [])

    def test_one_remaining_grant_is_reserved_across_runs(self):
        first, second = self.draft(), self.draft()
        expected = {r["run_id"]: {"rev": r["current_rev"], "hash": r["review_hash"]} for r in (first, second)}
        grant = self.app.manage_grants("create", dict(run_ids=list(expected), expected_scope=expected,
                                                     max_submissions=1, valid_hours=1))
        self.cluster.pause = threading.Event()
        errors = []

        def work():
            try:
                self.submit(first, grant_id=grant["grant_id"], actor="codex")
            except Exception as e:
                errors.append(e)

        t = threading.Thread(target=work)
        t.start()
        try:
            for _ in range(200):
                if self.cluster.calls:
                    break
                threading.Event().wait(.01)
            self.assertTrue(self.cluster.calls)
            with self.assertRaises(WorkbenchError):
                self.submit(second, grant_id=grant["grant_id"], actor="gemini")
        finally:
            self.cluster.pause.set()
            t.join(5)
        self.assertEqual(errors, [])
        self.assertEqual(len(self.cluster.calls), 1)

    def test_retry_uses_selected_inputs_and_original_indices(self):
        rec = self.submit(self.draft())
        self.cluster.statuses = {"845312_7": {"state": "COMPLETED"}, "845312_19": {"state": "TIMEOUT", "exit": "0:15"}}
        self.app.refresh_status()
        self.assertEqual(self.app.get(rec["run_id"])["workflow_code"], "PARTIAL_FAIL")
        fork = self.app.fork_run_as_draft(rec["run_id"], ["19"])
        self.assertEqual(fork["parent_run"], rec["run_id"])
        self.assertEqual([t["task_id"] for t in fork["tasks"]], ["19"])
        self.assertNotIn("inputs/conf_007.gjf", fork["working_files"])
        self.assertIn("#SBATCH --array=19%1", fork["working_files"][SCRIPT])

    def test_offline_and_scientific_result_stay_separate(self):
        rec = self.submit(self.draft())
        self.cluster.statuses = {"845312_7": {"state": "COMPLETED", "exit": "0:0"}}
        context, _ = self.app.refresh_status()
        self.app.fetch_log_tail(rec["run_id"], "7")
        after = self.app.get(rec["run_id"])
        self.assertEqual(after["tasks"][0]["slurm_state"], "COMPLETED")
        self.assertIn("SCF", after["tasks"][0]["program"])
        self.assertEqual(after["verification_state"], "未核查")
        self.cluster.mode = "offline"
        offline, tasks = self.app.refresh_status()
        self.assertTrue(offline["is_offline"])
        self.assertEqual(offline["last_synced_at"], context["last_synced_at"])
        self.assertEqual(tasks[0]["scheduler_state"], after["scheduler_state"])

    def test_batch_log_snapshot_records_results_and_preserves_other_evidence(self):
        rec = self.submit(self.draft())
        calls = []

        def fetch(where, requests, count):
            calls.append((where, requests, count))
            return {"7": ("logs/007.log", "Convergence failure\nError termination from Gaussian\n")}

        self.cluster.log_tails = fetch
        result = self.app.fetch_run_logs(rec["run_id"])
        self.assertEqual(result, {"found": 1, "requested": 2, "missing": ["19"]})
        self.assertEqual(len(calls), 1)
        refreshed = self.app.get(rec["run_id"])
        self.assertIn("SCF", refreshed["tasks"][0]["program"])
        self.assertEqual(refreshed["tasks"][1]["program"], "未运行")
        self.assertIn("Error termination", refreshed["logs"]["7"])


    def test_human_decision_required(self):
        rec = self.app.create_draft(FILES, "Gaussian", questions=["是否调整约束？"])
        with self.assertRaises(WorkbenchError):
            self.submit(rec)
        with self.assertRaises(WorkbenchError):
            self.submit(rec, human_reply="采用更严格约束", accept_current=True)
        self.assertEqual(self.cluster.calls, [])


    def agent_xyz(self, coordinates=XYZ, script=ONE, stage="CREST", questions=()):
        return self.app.create_draft({SCRIPT: script, "inputs/molecule.xyz": coordinates}, stage,
                                     actor="codex", questions=questions)

    def enable_auto(self, template, **overrides):
        policy = dict(template_run_id=template["run_id"], revision=template["current_rev"], hash=template["review_hash"],
                      stages=["CREST"], partitions=["compute"], coordinate_paths=["inputs/molecule.xyz"],
                      limits=dict(max_cpus_per_task=4, max_mem_gb=8, max_walltime_hours=1, max_array_tasks=1),
                      max_submissions=1, valid_hours=1)
        return self.app.auto_policy("enable", {**policy, **overrides})

    def auto(self, record):
        return self.app.submit_auto(record["run_id"], record["current_rev"], record["review_hash"], actor="codex")

    def test_batch_approval_checks_each_reviewed_version(self):
        first, second, third = [self.draft() for _ in range(3)]
        self.app.freeze_revision(second["run_id"])
        results = self.app.batch_approve(dict(run_id=row["run_id"], revision=row["current_rev"], hash=row["review_hash"])
                                         for row in (first, second, third))
        self.assertEqual(["record" in row for row in results], [True, False, True])
        self.assertEqual(len(self.cluster.calls), 2)
        self.assertIn("审批版本", results[1]["error"])

    def test_auto_policy_checks_scope_and_reserves_unknown_attempt(self):
        template = self.agent_xyz()
        child = self.agent_xyz(XYZ.replace(b"O 0.0", b"I 0.1"))
        with self.assertRaises(WorkbenchError):
            self.auto(child)
        with self.assertRaisesRegex(WorkbenchError, "分区"):
            self.enable_auto(template, partitions=["short"])
        with self.assertRaisesRegex(WorkbenchError, "资源超过"):
            self.enable_auto(template, limits=dict(max_cpus_per_task=3, max_mem_gb=8,
                                                  max_walltime_hours=1, max_array_tasks=1))
        self.enable_auto(template)
        for draft in (self.agent_xyz(script=ONE + b"hostname\n"),
                      self.agent_xyz(XYZ.replace(b"\n\n", b"\ncommand\n")),
                      self.agent_xyz(stage="NQCC"), self.agent_xyz(questions=["确认结构"])):
            with self.assertRaises(WorkbenchError):
                self.auto(draft)
        self.app.auto_policy("pause")
        with self.assertRaises(WorkbenchError):
            self.auto(child)
        self.app.auto_policy("resume")
        self.cluster.mode = "lost-receipt"
        pending = self.auto(child)
        self.assertEqual(pending["workflow_code"], "SUBMIT_UNKNOWN")
        self.assertEqual(self.app.auto_policy()["remaining_submissions"], 0)
        with self.assertRaises(WorkbenchError):
            self.auto(template)
        with self.assertRaises(WorkbenchError):
            self.auto(child)
        self.app.auto_policy("revoke")
        self.cluster.found = {"845312"}
        self.assertEqual(self.app.reconcile_submit(child["run_id"])["slurm_job_id"], "845312")
        self.assertEqual(len(self.cluster.calls), 1)

    def test_pause_during_preparation_blocks_scheduler_request(self):
        rec = self.agent_xyz()
        self.enable_auto(rec)
        original = self.cluster.stage

        def stage(*args):
            self.app.auto_policy("pause")
            self.app.auto_policy("resume")
            return original(*args)

        self.cluster.stage = stage
        self.assertEqual(self.auto(rec)["workflow_code"], "SUBMIT_FAILED")
        self.assertEqual(self.app.auto_policy()["remaining_submissions"], 1)
        self.assertFalse(self.cluster.calls)

    def test_expired_auto_policy_stays_in_manual_review(self):
        rec = self.agent_xyz()
        self.assertEqual(self.enable_auto(rec, valid_hours=1e-12)["status"], "expired")
        with self.assertRaises(WorkbenchError):
            self.auto(rec)
        self.assertFalse(self.cluster.calls)

    def test_batch_recycle_restores_with_new_revision_and_archive_requires_terminal(self):
        first, second = self.agent_xyz(), self.agent_xyz()
        active = self.submit(self.agent_xyz())
        self.assertIn("error", self.app.batch_visibility("archive", [active["run_id"]])[0])
        ids = [r["run_id"] for r in (first, second, active)]
        moved = self.app.batch_visibility("trash", ids)
        self.assertEqual([item.get("record", {}).get("visibility") for item in moved], ["trashed", "trashed", None])
        restored = self.app.batch_visibility("restore", ids[:2])
        self.assertEqual(restored[0]["record"]["current_rev"], "rev_002")
        with self.assertRaises(WorkbenchError):
            self.submit(first)
        self.cluster.statuses["845312"] = dict(state="FAILED", exit="1:0")
        self.app.refresh_status([active["run_id"]])
        archived = self.app.batch_visibility("archive", ids[2:])[0]["record"]
        self.assertEqual((archived["workflow_code"], archived["visibility"]), ("PARTIAL_FAIL", "archived"))
        self.assertEqual(self.app.batch_visibility("restore", ids[2:])[0]["record"]["visibility"], "visible")
        self.assertEqual(len(self.cluster.calls), 1)

    def test_quick_edit_changes_only_the_recognized_value(self):
        script = ONE.replace(b"4\n", b"4 \n").rstrip(b"\n")
        draft = self.agent_xyz(script=script)
        args = (draft["run_id"], draft["current_rev"], draft["review_hash"])
        changes = {"--cpus-per-task": "2"}
        preview = self.app.preview_edit(*args, changes)
        self.assertIn("-#SBATCH --cpus-per-task=4 \n+#SBATCH --cpus-per-task=2 \n", preview["diff"])
        with self.assertRaises(WorkbenchError):
            self.app.apply_edit(*args, changes, "wrong")
        after = self.app.apply_edit(*args, changes, preview["candidate_hash"])["record"]
        self.assertEqual(after["working_files"][SCRIPT].encode(), script.replace(b"task=4", b"task=2"))
        with self.assertRaises(WorkbenchError):
            self.submit(draft)
        self.assertEqual(self.app.preview_edit(after["run_id"], after["current_rev"], after["review_hash"],
                                               {"--array": "0-9"})["status"], "full_edit")
        short = self.agent_xyz(script=ONE.replace(b"--cpus-per-task=4", b"-c 4"))
        self.assertEqual(self.app.preview_edit(short["run_id"], short["current_rev"], short["review_hash"])["status"], "full_edit")

    def test_offline_monomer_to_cluster_chain_and_independent_nqcc_failure(self):
        monomer = self.submit(self.agent_xyz(stage="Gaussian"))

        def finish(record, log, output, status="COMPLETED", exit_code="0:0"):
            self.cluster.statuses["845312"] = dict(state=status, exit=exit_code)
            self.app.refresh_status([record["run_id"]])
            self.cluster.log = log
            self.app.fetch_log_tail(record["run_id"], "0")
            self.cluster.results = {"optimized.xyz": output}
            return self.app.download_results(record["run_id"])["snapshot"]

        snap = finish(monomer, "Normal termination of Gaussian\n", XYZ)
        args = (monomer["run_id"], "cluster", "CREST", {SCRIPT: ONE}, {"inputs/seed.xyz": "optimized.xyz"})
        cluster = self.app.advance_stage(*args, snapshot=snap)["record"]
        self.assertEqual(cluster["working_files"]["inputs/seed.xyz"].encode(), XYZ)
        self.assertEqual(self.app.advance_stage(*args, snapshot=snap)["record"]["run_id"], cluster["run_id"])
        cluster = self.submit(cluster)
        dimer = b"2\n\nO 0.0 0.0 0.0\nO 0.0 0.0 3.2\n"
        snap = finish(cluster, "CREST TERMINATED NORMALLY\n", dimer)
        step = self.app.advance_stage(cluster["run_id"], "cluster_opt", "ORCA", {SCRIPT: ONE},
                                      {"inputs/cluster.xyz": "optimized.xyz"}, snapshot=snap)
        self.assertEqual(step["status"], "draft")
        self.assertEqual(step["record"]["working_files"]["inputs/cluster.xyz"].encode(), dimer)
        iodine = b"5\n\nI 0 0 0\nH 0 0 1.6\nO 0 0 3.2\nH 0 0 4.1\nH 0.9 0 3.0\n"
        nqcc = self.submit(self.agent_xyz(iodine, stage="NQCC"))
        snap = finish(nqcc, "ORCA FINISHED BY ERROR TERMINATION\n", iodine)
        stopped = self.app.advance_stage(nqcc["run_id"], "follow_up", "ORCA", {SCRIPT: ONE},
                                         {"inputs/cluster.xyz": "optimized.xyz"}, snapshot=snap)
        self.assertEqual(stopped["status"], "blocked")
        self.assertEqual(stopped["evidence"]["tasks"][0]["program"], "ORCA 异常结束")
        self.assertEqual(len(self.app.load_project()[1]), 4)

    def test_stage_handoff_rejects_changed_artifact(self):
        parent = self.submit(self.agent_xyz())
        self.cluster.statuses["845312"] = dict(state="COMPLETED", exit="0:0")
        self.app.refresh_status([parent["run_id"]])
        self.cluster.log = "CREST TERMINATED NORMALLY\n"
        self.app.fetch_log_tail(parent["run_id"], "0")
        self.cluster.results = {"optimized.xyz": XYZ}
        saved = self.app.download_results(parent["run_id"])
        (Path(saved["folder"]) / "files" / "optimized.xyz").write_bytes(b"unexpected geometry")
        stopped = self.app.advance_stage(parent["run_id"], "next", "ORCA", {SCRIPT: ONE},
                                         {"inputs/start.xyz": "optimized.xyz"}, snapshot=saved["snapshot"])
        self.assertEqual(stopped["status"], "blocked")
        self.assertIn("校验未通过", stopped["reason"])
        self.assertEqual(len(self.app.load_project()[1]), 1)

    def test_agent_cli_exposes_only_automatic_policy_read_and_use(self):
        parser = make_parser()
        parsed = parser.parse_args(["submit-auto", "--project", "x", "--run", "001_crest",
                                    "--revision", "rev_001", "--hash", "0"*64])
        self.assertEqual(parsed.command, "submit-auto")
        self.assertEqual(parser.parse_args(["auto-policy", "--project", "x"]).command, "auto-policy")


class TrialV2Test(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.trial = TrialService(self.temp.name)
        self.work = self.trial.work

    @staticmethod
    def review(rec):
        return rec["run_id"], rec["current_rev"], rec["review_hash"]

    def edit(self, key, path, changes):
        original = self.work.get(key)
        args = self.review(original)
        preview = self.work.preview_science_edit(*args, path, changes)
        self.assertEqual(preview["status"], "ready")
        updated = self.work.apply_science_edit(*args, path, changes, preview["candidate_hash"])["record"]
        self.assertEqual(updated["current_rev"], "rev_002")
        with self.assertRaisesRegex(WorkbenchError, "审批版本"):
            self.work.approve_and_submit(*args)
        return updated, preview

    def test_gaussian_route_preserves_crlf_coordinates_and_basis(self):
        suffix = b"C 0\r\n6-31G(d)\r\n****\r\n"
        rec = self.work.create_draft({SCRIPT: ONE, "inputs/model.gjf": GAUSSIAN + suffix}, "Gaussian", actor="codex")
        path = "inputs/model.gjf"
        new_route = "#p B3LYP/6-31G(d) Opt\n  SCF=(Tight,XQC)\n  Integral=UltraFine"
        updated, preview = self.edit(rec["run_id"], path, {"route": new_route})
        self.assertIn("+  Integral=UltraFine", preview["diff"])
        self.assertEqual(updated["working_files"][path].encode(), (GAUSSIAN + suffix).replace(
            b"#p B3LYP/6-31G(d) Opt\r\n  SCF=Tight", new_route.replace("\n", "\r\n").encode()))
        self.assertEqual(updated["working_files"][SCRIPT], ONE.decode())

    def test_crest_changes_scientific_flags_and_preserves_resource_values(self):
        updated, _ = self.edit("011_crest", SCRIPT, {"method": "--gfn1", "energy_window": "8.5"})
        self.assertEqual(updated["working_files"][SCRIPT].encode(),
                         CREST_SCRIPT.replace(b"--gfn2 --ewin 6.0", b"--gfn1 --ewin 8.5"))
        path = "inputs/cluster_seed.xyz"
        prior = self.work.get("003_crest")
        self.assertEqual(updated["working_files"][path], prior["working_files"][path])

    def test_orca_supports_project_basis_and_eprnmr_patterns_and_leaves_geometry(self):
        path = "inputs/demo.inp"
        changes = {"keywords": "X2C B3LYP VeryTightSCF", "basis.newgto.i": "x2c-TZVPPall",
                   "eprnmr.nuclei": "all I {fgrad,rho,ist=1}", "scf.maxiter": "400"}
        updated, _ = self.edit("006_orca", path, changes)
        expected = ORCA.replace(b" TightSCF", b" VeryTightSCF").replace(b'"x2c-TZVPall"', b'"x2c-TZVPPall"')
        expected = expected.replace(b"{fgrad,ist=1}", b"{fgrad,rho,ist=1}").replace(b"MaxIter 250", b"MaxIter 400")
        self.assertEqual(updated["working_files"][path].encode(), expected)

    def test_unsupported_syntax_falls_back(self):
        for program, path, bad in (
            ("Gaussian", "inputs/bad.gjf", b"%chk=x.chk\n#p HF/3-21G\nOpt"),
            ("Gaussian", "inputs/bad.gjf", GAUSSIAN + b"--Link1--\r\n" + GAUSSIAN),
            ("ORCA", "inputs/bad.inp", ORCA.replace(b"end\n%scf", b"%scf")),
            ("CREST", SCRIPT, CREST_SCRIPT.replace(b"crest inputs", b"time crest inputs")),
        ):
            with self.subTest(program=program, bad=bad[:20]):
                rec = self.work.create_draft({SCRIPT: ONE, path: bad}, program)
                self.assertEqual(self.work.preview_science_edit(*self.review(rec), path)["status"], "full_edit")

    def test_flow_progress_reuses_verified_artifact_and_declared_order(self):
        blocked = self.trial.advance(dict(parent_run_id="007_nqcc", step_id="nqcc_followup", stage="ORCA"))
        self.assertEqual(blocked["status"], "blocked")
        snap, source = self.trial.snapshots["002_gaussian"]
        params = dict(snapshot=snap)
        inputs = {"inputs/seed.xyz": source}
        wrong = self.work.advance_stage("002_gaussian", "unlisted", "ORCA", {SCRIPT: ONE}, inputs, **params)
        self.assertEqual(wrong["status"], "blocked")
        after = self.trial.advance(dict(parent_run_id="002_gaussian", step_id="cluster_followup", stage="CREST"))["record"]
        self.assertEqual(after["flow"]["flow_id"], self.work.get("002_gaussian")["flow"]["flow_id"])
        self.assertIn("inputs/seed.xyz", after["step_result"]["upstream"]["artifacts"])
        self.assertTrue(after["manual_review_required"])
        alternate = self.work.advance_stage("002_gaussian", "single", "ORCA", {SCRIPT: ONE}, inputs,
                                            steps=[dict(id="single", label="单点能计算", program="ORCA")], **params)["record"]
        self.assertEqual(alternate["flow"]["flow_id"], alternate["run_id"])
        self.assertEqual(len(alternate["flow"]["steps"]), 1)
        self.assertEqual(alternate["workflow_code"], "PENDING_REVIEW")

    def test_failure_outbox_deduplicates_and_binds_frozen_version_and_log(self):
        key = "007_nqcc"
        record = self.work.get(key)
        self.assertEqual(record["calculation"]["label"], "计算失败")
        self.assertEqual(record["calculation"]["failures"][0]["reason_key"], "failure.scf")
        self.assertIn("调度异常", record["scheduler_state"])
        failed = record["notifications"][0]
        self.assertEqual((failed["revision"], failed["hash"]), (record["submitted_rev"], record["submitted_hash"]))
        self.assertEqual(failed["status"], "unavailable")
        self.assertIsNone(failed["receipt"])
        self.assertIsNone(failed["agent_ack"])
        self.assertTrue(failed["logs"][0]["log"]["sha256"])
        self.work.fetch_log_tail(key, "0")
        reopened = Workbench(self.work.root, self.trial.transport).get(key)
        self.assertEqual([event["event_id"] for event in reopened["notifications"]], [failed["event_id"]])
        self.assertNotIn("ORCA FINISHED", str(reopened["notifications"]))

    def test_entirely_orca_flow_uses_declared_steps(self):
        rec = self.work.create_draft({SCRIPT: ONE, "inputs/orca.inp": ORCA}, "ORCA", actor="codex", steps=[
            dict(id="opt", label="几何结构优化", program="ORCA"), dict(id="sp", label="单点能计算", program="ORCA"),
        ])
        job = self.work.approve_and_submit(*self.review(rec))
        where = job["submitted_dir"]
        self.trial.transport.states[job["slurm_job_id"]] = {"state": "COMPLETED", "exit": "0:0"}
        self.trial.transport.logs[where] = "ORCA TERMINATED NORMALLY\n"
        self.trial.transport.outputs[where] = {"optimized.xyz": b"1\n\nHe 0 0 0\n"}
        self.work.refresh_status([rec["run_id"]])
        self.work.fetch_log_tail(rec["run_id"], "0")
        snapshot = self.work.download_results(rec["run_id"])["snapshot"]
        next_run = self.work.advance_stage(rec["run_id"], "sp", "ORCA", {SCRIPT: ONE, "inputs/orca.inp": ORCA},
                                           {"inputs/seed.xyz": "optimized.xyz"}, snapshot=snapshot)["record"]
        self.assertEqual(next_run["flow"]["flow_id"], rec["run_id"])
        self.assertEqual(next_run["flow"]["step_id"], "sp")
        self.assertEqual([step["program"] for step in next_run["flow"]["steps"]], ["ORCA", "ORCA"])

    def test_return_persists_once_and_revision_requires_human(self):
        origin = dict(provider="codex", conversation_id="offline-demo-codex")
        rec = self.work.create_draft({SCRIPT: ONE}, "ORCA", actor="codex", agent_session=origin)
        key = rec["run_id"]
        first = self.work.return_for_revision(key, "检查输入。")
        second = self.work.return_for_revision(key, "检查输入。")
        self.assertEqual(first["notifications"], second["notifications"])
        self.assertEqual(len(second["notifications"]), 1)
        notice = second["notifications"][0]
        self.assertEqual(notice["status"], "pending")
        self.assertNotIn("destination", notice)
        with self.assertRaises(WorkbenchError):
            self.work.create_draft({SCRIPT: ONE}, "ORCA", actor="codex", parent=key, revises_event=notice["event_id"])
        successor = self.work.create_draft({SCRIPT: ONE}, "ORCA", actor="codex", parent=key,
                                           agent_session=origin, revises_event=notice["event_id"])
        self.assertTrue(successor["manual_review_required"])
        self.assertEqual(successor["workflow_code"], "PENDING_REVIEW")
        with self.assertRaisesRegex(WorkbenchError, "研究者审阅"):
            self.work.submit_auto(*self.review(successor), actor="codex")


    def test_trial_returns_draft_without_notification_controls(self):
        from hpc_workbench_trial import POST_ROUTES

        self.assertNotIn("notify_agent", POST_ROUTES)
        record = self.work.get("006_orca")
        key, revision, digest = self.review(record)
        payload = dict(run_id=key, revision=revision, expected_hash=digest, human_reply="离线测试批示。")
        with self.assertRaisesRegex(WorkbenchError, "版本已变化"):
            self.trial.post("return_for_revision", {**payload, "expected_hash": "0" * 64})
        self.trial.post("return_for_revision", payload)
        returned = self.work.get(key)
        self.assertEqual(returned["workflow_code"], "REVISION_REQ")
        self.assertEqual(returned["current_rev"], revision)
        self.assertEqual(returned["review_hash"], digest)
        self.assertEqual(len(returned["notifications"]), 1)
        projected = self.trial.decorate(returned)
        self.assertNotIn("agent_notification", projected)
        with self.assertRaisesRegex(WorkbenchError, "已退回"):
            self.work.approve_and_submit(key, revision, digest, accept_current=True)
        result = self.work.batch_approve([dict(run_id=key, revision=revision, hash=digest)])
        self.assertIn("已退回", result[0]["error"])
        self.assertEqual(self.work.get(key)["job_id"], "—")


class TransportTest(unittest.TestCase):
    def test_parses_job_state_and_prefers_queue(self):
        result = parse_status("Q|845312_7|RUNNING||/x\nA|845312_7|PENDING|0:0|/x\nA|845312_19|CANCELLED by 5|0:15|/x")
        self.assertEqual(result["845312_7"]["state"], "RUNNING")
        self.assertEqual(result["845312_19"]["state"], "CANCELLED")
        with self.assertRaises(ValueError):
            relpath("inputs/../outside")

    def test_real_tail_parser_runs_once_for_a_short_array(self):
        client = BitviseSlurm(".", ".", ".")
        calls = []
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for i in range(3):
                (root / f"run-{i}.log").write_bytes(b"old\nprevious\nlast\n")

            def locally(command, description):
                calls.append(command)
                args = shlex.split(command)
                return subprocess.check_output([sys.executable, *args[args.index("python3")+1:]], cwd=temp, encoding="utf-8")

            client._must = locally
            requests = {str(i): [f"run-{i}.log"] for i in range(4)}
            result = client.log_tails("/remote/job", requests, 2)
        self.assertEqual(len(calls), 1)
        self.assertEqual(set(result), {"0", "1", "2"})
        self.assertEqual(result["2"], ["run-2.log", "previous\nlast\n"])


    def test_submit_has_one_launch_and_one_combined_receipt(self):
        client = BitviseSlurm(".", ".", ".")
        seen = []
        def reply(script, timeout):
            seen.append(script)
            return 0, "HPCWB_JOBID=845312;simulator"
        client._remote = reply
        self.assertEqual(client.submit("/remote/unique/run", "a"*32, "c"*64), "845312;simulator")
        self.assertIn("mkdir -- .hpcwb/submit-once", seen[0])
        self.assertIn("mv -- .hpcwb/receipt.tmp .hpcwb/receipt", seen[0])
        self.assertIn("sha256sum -c", seen[0])


if __name__ == "__main__":
    unittest.main()
