"""Connect the Gemini prototype to an isolated Workbench ledger."""

import hashlib
import re
import threading
from pathlib import Path

from hpc_core import EDITABLE, SCRIPT, TERMINAL, Workbench, WorkbenchError
from hpc_slurm import relpath
from hpc_trial_policy import DemoPolicyWorkbench, PolicyReviewRequired

XYZ = b"3\n\nO 0.0 0.0 0.0\nH 0.96 0.0 0.0\nH -0.24 0.93 0.0\n"
CLUSTER = b"6\n\nO 0 0 0\nH 0.96 0 0\nH -0.24 0.93 0\nO 0 0 2.8\nH 0.96 0 2.8\nH -0.24 0.93 2.8\n"
IODINE = b"5\n\nI 0 0 0\nH 0 0 1.6\nO 0 0 3.2\nH 0 0 4.1\nH 0.9 0 3.0\n"
SCRIPT_TEXT = b"""#!/bin/bash
#SBATCH --partition=demo_cpu
#SBATCH --cpus-per-task=4
#SBATCH --mem=8G
#SBATCH --time=01:00:00
# Offline demonstration only. The simulator does not execute this script.
echo "Offline demonstration"
"""
GAUSSIAN = b"%chk=demo.chk\r\n#p B3LYP/6-31G(d) Opt\r\n  SCF=Tight\r\n\r\nOffline example\r\n\r\n0 1\r\nO 0 0 0\r\nH 0 0 1\r\nH 0 1 0\r\n\r\n"
ORCA = b"""! X2C B3LYP TightSCF
%basis
  NewGTO I "x2c-TZVPall"
  end
  DelECP I
end
%eprnmr
  Nuclei = all I {fgrad,ist=1}
end
%scf
  MaxIter 250
end
* xyzfile 0 1 cluster_seed.xyz
"""
CREST_SCRIPT = SCRIPT_TEXT.replace(b'echo "Offline demonstration"', b"crest inputs/cluster_seed.xyz --gfn2 --ewin 6.0 --nci -T 4")


class SimulatedSlurm:
    """Stores simulated receipts and output bytes. It never executes job scripts."""

    def __init__(self):
        self.jobs = {}
        self.states = {}
        self.outputs = {}
        self.logs = {}
        self._log_names = {}

    def stage(self, where, files, directives):
        return hashlib.sha256(files[SCRIPT]).hexdigest()

    def submit(self, where, token, seal):
        job_id = str(845300 + len(self.jobs))
        self.jobs[where] = (job_id, token)
        self.states[job_id] = {"state": "PENDING", "exit": ""}
        return job_id

    def reconcile(self, where, token, started_at):
        job = self.jobs.get(where)
        return [job[0]] if job and job[1] == token else []

    def status(self, ids):
        return {job_id: self.states[job_id] for job_id in ids if job_id in self.states}

    def known_status(self, job_id):
        if not isinstance(job_id, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", job_id):
            raise ValueError("作业号无效。")
        paths = [path for path, (jid, _) in self.jobs.copy().items() if jid == job_id]
        if len(paths) != 1 or job_id not in self.states:
            return {}
        return {job_id: dict(self.states[job_id], workdir=paths[0])}

    def test_connection(self):
        return "Offline Slurm simulator"

    def tail(self, where, choices, count):
        # Demo setup records one synthetic log per job via Workbench.fetch_log_tail.
        # Pin its ledger-selected name here, never from a later desktop query.
        text = self.logs[where]
        key = (where, self.jobs[where][0])
        name = self._log_names.setdefault(key, relpath(choices[0]))
        if name not in choices:
            raise FileNotFoundError(name)
        return name, text

    def log_tails(self, where, requests, count, *, project_root=None):
        from hpc_slurm import remote_path

        where = remote_path(where)
        if project_root is not None and not where.startswith(remote_path(project_root) + "/"):
            raise ValueError("日志目录超出课题范围。")
        if not 1 <= count <= 2000:
            raise ValueError("日志行数无效。")
        job = self.jobs.get(where)
        if not job or job[0] not in self.states:
            return {}
        # The built-in simulator submits only single-task jobs (task 0).
        name = self._log_names.get((where, job[0]))
        text = self.logs.get(where)
        choices = requests.get("0", ())
        if not name or not isinstance(choices, (list, tuple)) or name not in choices or not text:
            return {}
        data = text.encode("utf-8")
        lines = data[-65536:].splitlines(keepends=True)
        if len(data) > 65536 and len(lines) > 1:
            lines = lines[1:]
        return {"0": (name, b"".join(lines[-count:]).decode("utf-8", "replace"))}

    def inventory(self, where, **kwargs):
        return {name: {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
                for name, data in self.outputs.get(where, {}).items()}, []

    def download(self, where, entries, destination):
        for name in entries:
            (destination / name).write_bytes(self.outputs[where][name])

    def cancel(self, job_id, task_ids):
        self.states[job_id] = {"state": "CANCELLED", "exit": "0:15"}


def require(condition, message="请求字段无效。"):
    if not condition:
        raise WorkbenchError(message)


def fields(data, required, optional=()):
    require(type(data) is dict and set(required) <= data.keys() <= (set(required) | set(optional)))


def matching(value, pattern):
    require(isinstance(value, str) and re.fullmatch(pattern, value))
    return value


def run_id(value):
    return matching(value, r"[0-9]{3,8}_[a-z]{1,16}")


def sha256(value):
    return matching(value, r"[0-9a-f]{64}")


def review(data, hash_key):
    return (run_id(data["run_id"]), matching(data["revision"], r"rev_[0-9]{3,8}"), sha256(data[hash_key]))


def array(items, limit=32):
    require(type(items) is list and 0 < len(items) <= limit)
    return items


def visible_result(record, terminal):
    return record["visibility"] == "visible" and terminal and bool(record["slurm_job_id"])


def workflows(records):
    groups = {}
    for record in records:
        if record["visibility"] == "visible" and record["flow"]:
            groups.setdefault(record["flow"]["flow_id"], []).append(record)
    result = []
    for flow_id, group in groups.items():
        flow = group[0]["flow"]
        by_step = {}
        for record in group:
            by_step.setdefault(record["flow"]["step_id"], record)
        items = []
        failed = False
        for order, step in enumerate(flow["steps"], 1):
            record = by_step.get(step["id"], {})
            calc = record.get("calc_status", "not_started")
            scheduled = record.get("step_result", {})
            progress = scheduled.get("progress", {"terminal": 0, "total": 0})
            upstream = scheduled.get("upstream") or {}
            status = {"succeeded": "completed", "running": "running", "failed": "failed",
                      "cancelled": "cancelled"}.get(calc, "pending_approval" if record.get("editable") else "pending")
            if not record and failed:
                status = "blocked"
            failed = failed or calc == "failed"
            structures = list(scheduled.get("structures", []))
            structures.extend(f"{name} ← {item['source']}" for name, item in upstream.get("artifacts", {}).items())
            software = "ORCA" if step["program"] == "NQCC" else step["program"]
            items.append(dict(id=step["id"], order=order, title=step["label"], software=software,
                              step_id=step["id"], revision=record.get("current_rev"), review_hash=record.get("review_hash"),
                              run_id=record.get("run_id", ""), status=status, editable=record.get("editable", False),
                              approvable=record.get("workflow_code") in {"DRAFT", "PENDING_REVIEW", "SUBMIT_FAILED"},
                              input_source=" · ".join(structures), progress=dict(done=progress["terminal"],
                                  total=progress["total"], percent=round(100 * progress["terminal"] / progress["total"])
                                  if progress["total"] else 0),
                              slurm_state_code=record.get("slurm_state_code", "NOT_SUBMITTED"),
                              slurm_summary=record.get("slurm_summary", ""), calc_status=calc,
                              calc_summary=record.get("calc_summary", ""), failure_reason=record.get("failure_reason", ""),
                              workflow_code=record.get("workflow_code")))
        result.append(dict(workflow_id=flow_id, title=flow["steps"][0]["label"], description=flow_id, steps=items))
    return result


class TrialService:
    def __init__(self, folder, localized_preview=False):
        self.folder = Path(folder)
        self.localized_preview = localized_preview
        self.lock = threading.RLock()
        self.session = 0
        self.reset()

    def reset(self):
        self.session += 1
        project = self.folder / f"demo-{self.session}"
        self.transport = SimulatedSlurm()
        Workbench.init(project, "/offline-demo/hpc", name="超算工作台 · 离线试用",
                       sexec="disabled", sftpc="disabled", profile="disabled")
        self.work = DemoPolicyWorkbench(project, transport=self.transport)
        self.snapshots = {}

        def draft(stage, note, coords=XYZ, script=SCRIPT_TEXT, parent=None, questions=(), steps=None, model_bytes=None):
            files = {SCRIPT: CREST_SCRIPT if stage == "CREST" and script == SCRIPT_TEXT else script,
                     "inputs/cluster_seed.xyz": coords}
            model = {"Gaussian": ("inputs/demo.gjf", GAUSSIAN),
                     "ORCA": ("inputs/demo.inp", ORCA), "NQCC": ("inputs/demo.inp", ORCA)}.get(stage)
            mapping = None
            if model:
                files[model[0]] = model[1] if model_bytes is None else model_bytes
                mapping = {"0": {"input_rel": model[0], "output_rel": "demo.log"}}
            return self.work.create_draft(files, stage, note, actor="gemini", parent=parent, questions=questions,
                                          mapping=mapping, steps=steps)

        def simulate(record, state, log=None, artifact=None):
            key, revision, digest = record["run_id"], record["current_rev"], record["review_hash"]
            job = self.work.approve_and_submit(key, revision, digest)
            jid, where = job["slurm_job_id"], job["remote_dir"]
            self.transport.states[jid] = {"state": state, "exit": {"COMPLETED": "0:0", "FAILED": "1:0"}.get(state, "")}
            self.work.refresh_status([key])
            if log:
                self.transport.logs[where] = log
                self.work.fetch_log_tail(key, "0")
            if artifact:
                self.transport.outputs[where] = {artifact[0]: artifact[1]}
                saved = self.work.download_results(key)
                self.snapshots[key] = (saved["snapshot"], artifact[0])
            return key

        monomer = simulate(draft("CREST", "单体构象采样示例", steps=[
            {"id": "search", "label": "初始构型搜索", "program": "CREST"},
        ]), "COMPLETED",
                           "CREST TERMINATED NORMALLY\n", ("crest_best.xyz", XYZ))
        opt = simulate(draft("Gaussian", "单体优化示例", parent=monomer, steps=[
            {"id": "opt", "label": "几何结构优化", "program": "Gaussian"},
            {"id": "cluster_followup", "label": "团簇构型搜索", "program": "CREST"},
        ]), "COMPLETED",
                       "Normal termination of Gaussian\n", ("optimized.xyz", XYZ))
        simulate(draft("CREST", "普通团簇构象搜索示例", CLUSTER, parent=opt, steps=[
            {"id": "search", "label": "初始构型搜索", "program": "CREST"},
        ]), "RUNNING")
        draft("Gaussian", "可审批的团簇优化草稿", CLUSTER)
        gaussian_template = draft("Gaussian", "可用于有限授权的冻结模板", CLUSTER)
        draft("ORCA", "短格式脚本示例，使用全文编辑", CLUSTER,
              SCRIPT_TEXT.replace(b"--cpus-per-task=4", b"-c 4"), questions=["请核对计算设置。"])
        simulate(draft("NQCC", "独立含碘 NQCC 示例，模拟 SCF 失败", IODINE, steps=[
            {"id": "nqcc", "label": "NQCC 计算", "program": "NQCC"},
        ]), "FAILED",
                 "SCF convergence failed\nORCA FINISHED BY ERROR TERMINATION\n", ("incomplete.xyz", IODINE))
        trash = draft("CREST", "可恢复的回收站示例")["run_id"]
        self.work.batch_visibility("trash", [trash])
        archive = simulate(draft("Gaussian", "可恢复的终态归档示例"), "COMPLETED",
                           "Normal termination of Gaussian\n")
        self.work.batch_visibility("archive", [archive])
        gaussian_pass = draft("Gaussian", "模拟核验 · Gaussian 结构变化", CLUSTER.replace(b"2.8", b"2.9"))
        crest_template = draft("CREST", "CREST 科学参数编辑示例", CLUSTER, steps=[
            {"id": "search", "label": "初始构型搜索", "program": "CREST"},
        ])
        orca_template = draft("ORCA", "可用于有限授权的 ORCA 模板", IODINE)
        crest_pass = draft("CREST", "模拟核验 · CREST 结构与能量窗口变化", CLUSTER.replace(b"2.8", b"2.9"),
                          CREST_SCRIPT.replace(b"--ewin 6.0", b"--ewin 8.0"))
        crest_fail = draft("CREST", "模拟核验 · CREST 能量窗口超限", CLUSTER.replace(b"2.8", b"3.0"),
                          CREST_SCRIPT.replace(b"--ewin 6.0", b"--ewin 15.0"))
        crest_unlisted = draft("CREST", "模拟核验 · CREST 未授权方法变化", CLUSTER,
                              CREST_SCRIPT.replace(b"--gfn2", b"--gfn1"))
        gaussian_fail = draft("Gaussian", "模拟核验 · Gaussian 其他关键词变化", CLUSTER,
                             model_bytes=GAUSSIAN.replace(b"SCF=Tight", b"SCF=XQC"))
        orca_pass = draft("ORCA", "模拟核验 · ORCA 结构变化", IODINE.replace(b"3.2", b"3.3"))
        orca_fail = draft("ORCA", "模拟核验 · ORCA 未授权基组变化", IODINE,
                         model_bytes=ORCA.replace(b"x2c-TZVPall", b"x2c-TZVPPall"))
        self.demo_cases = {
            "CREST": {"template": crest_template["run_id"], "pass": crest_pass["run_id"],
                      "fail": crest_fail["run_id"], "unlisted": crest_unlisted["run_id"]},
            "Gaussian": {"template": gaussian_template["run_id"], "pass": gaussian_pass["run_id"],
                         "fail": gaussian_fail["run_id"]},
            "ORCA": {"template": orca_template["run_id"], "pass": orca_pass["run_id"], "fail": orca_fail["run_id"]},
        }

    def seed_desktop_batches(self):
        """Separate from browser fixtures. No real transport, no job submissions."""
        if not isinstance(self.transport, SimulatedSlurm):
            raise WorkbenchError("仅可为隔离模拟添加示例。")
        for index, value in enumerate((b"0.95", b"0.96", b"0.97"), 1):
            xyz = XYZ.replace(b"0.96", value)
            gjf = GAUSSIAN.replace(b" Opt", b" SP").replace(b"H 0 0 1", b"H 0 0 " + value)
            inp = b"! PBE0 def2-SVP Opt\n* xyz 0 1\n" + xyz.split(b"\n", 2)[2] + b"*\n"
            crest = CREST_SCRIPT
            if index == 3:
                gjf = gjf.replace(b"6-31G(d)", b"def2TZVP")
                inp = inp.replace(b"PBE0", b"B3LYP")
                crest = crest.replace(b"--ewin 6.0", b"--ewin 10.0")
            for stage, purpose, files in [
                ("Gaussian", "单点能计算", {SCRIPT: SCRIPT_TEXT, "inputs/job.gjf": gjf}),
                ("ORCA", "几何结构优化", {SCRIPT: SCRIPT_TEXT, "inputs/job.inp": inp}),
                ("CREST", "构象搜索", {SCRIPT: crest, "inputs/cluster_seed.xyz": xyz}),
            ]:
                self.work.create_draft(files, stage, f"{purpose} · {index:02}", actor="agent",
                                       batch_id="demo-" + stage, purpose=purpose)

    def decorate(self, record):
        code, visibility = record["workflow_code"], record["visibility"]
        tasks = record["tasks"]
        terminal = bool(tasks) and all(task.get("slurm_state") in TERMINAL for task in tasks)
        key = record["run_id"]
        group = "nqcc" if record["stage"] == "NQCC" else "monomer" if key in {"001_crest", "002_gaussian"} else "cluster"
        calc = record["calculation"]
        states = {task.get("slurm_state") for task in tasks} - {None, ""}
        slurm = next(iter(states)) if len(states) == 1 else "PARTIAL_FAIL" if states else {
            "QUEUED": "PENDING", "RUNNING": "RUNNING"}.get(code, "NOT_SUBMITTED")
        return {**record, "stage_group": group, "terminal": terminal,
                "editable": visibility == "visible" and code in EDITABLE,
                "can_trash": record["actions"]["trash"], "can_restore": record["actions"]["restore"],
                "can_archive": record["actions"]["archive"],
                "can_cancel": record["actions"]["cancel"],
                "can_verify": visible_result(record, terminal) and calc["status"] == "succeeded",
                "software": "ORCA" if record["stage"] == "NQCC" else record["stage"],
                "calc_status": calc["status"], "calc_summary": calc["reason"] or calc["label"],
                "failure_reason": calc["reason"], "slurm_state_code": slurm, "slurm_summary": record["scheduler_state"],
                "latest_snapshot": self.snapshots.get(key, (None, None))[0]}

    def project(self):
        context, runs = self.work.load_project()
        records = [self.decorate(record) for record in runs]
        return {"project": {"project_name": context["project_name"], "auto_policy": context["auto_policy"],
                            "locale": "zh-CN", "is_offline": True, "workflows": workflows(records),
                            "policy_templates": self.work.template_options(), "demo_cases": self.demo_cases},
                "runs": records}

    def post(self, route, data):
        work = self.work
        if route in {"batch_approve", "batch_visibility"}:
            if route == "batch_visibility":
                fields(data, ("action", "run_ids"))
                action = matching(data["action"], r"trash|archive|restore")
                return {"results": work.batch_visibility(action, [run_id(key) for key in array(data["run_ids"])])}
            fields(data, ("items",))
            for item in array(data["items"]):
                fields(item, ("run_id", "revision", "hash"))
                review(item, "hash")
            return {"results": work.batch_approve(data["items"])}
        if route == "auto_policy":
            fields(data, ("action",), ("payload",))
            action = matching(data["action"], r"enable|pause|resume|revoke")
            payload = data.get("payload")
            if action == "enable":
                if isinstance(payload, dict) and "rules" in payload:
                    self.validate_policy_rules(payload)
                else:
                    self.validate_policy(payload)
            elif payload is not None:
                fields(payload, ("rule_id",))
                matching(payload["rule_id"], r"R[0-9a-f]{10}")
            return {"auto_policy": work.auto_policy(action, payload)}
        if route == "simulate_policy_cases":
            fields(data, ())
            return self.simulate_policy_cases()
        if route in {"preview_edit", "apply_edit"}:
            common = ("run_id", "revision", "expected_hash", "changes")
            fields(data, common + (("candidate_hash",) if route == "apply_edit" else ()))
            args = review(data, "expected_hash")
            changes = data["changes"]
            require(type(changes) is dict and len(changes) <= 8 and all(
                isinstance(key, str) and len(key) <= 60 and isinstance(value, str) and len(value) <= 8192
                for key, value in changes.items()))
            if self.localized_preview:
                return self.compat_science(route, args, changes, data.get("candidate_hash"))
            if route == "apply_edit":
                return work.apply_edit(*args, changes, sha256(data["candidate_hash"]))
            return work.preview_edit(*args, changes)
        if route in {"preview_science_edit", "apply_science_edit"}:
            commit = route == "apply_science_edit"
            common = ("run_id", "revision", "expected_hash")
            fields(data, common + (("path", "changes", "candidate_hash") if commit else ()),
                   () if commit else ("path", "changes"))
            args = review(data, "expected_hash")
            path = data.get("path")
            if path is not None:
                path = relpath(matching(path, r"[A-Za-z0-9_./-]{1,180}"))
            changes = data.get("changes", {})
            require(type(changes) is dict and len(changes) <= 20 and all(
                re.fullmatch(r"[a-z0-9_.]{1,60}", key) and isinstance(value, str) and len(value) <= 8192
                for key, value in changes.items()))
            if commit:
                require(path is not None)
                return work.apply_science_edit(*args, path, changes, sha256(data["candidate_hash"]))
            return work.preview_science_edit(*args, path, changes)
        if route == "save_full_edit":
            return self.save_full_edit(data)
        if route == "advance_stage":
            return self.advance(data)
        if route == "submit_auto":
            fields(data, ("run_id", "revision", "hash"))
            return work.submit_auto(*review(data, "hash"))
        if route == "cancel_job":
            fields(data, ("run_id",))
            key = run_id(data["run_id"])
            require(self.decorate(work.get(key))["can_cancel"], "此模拟轮次当前无法取消。")
            work.cancel_job(key)
            work.refresh_status([key])
            return self.decorate(work.get(key))
        if route == "return_for_revision":
            fields(data, ("run_id", "revision", "expected_hash", "human_reply"))
            key, revision, digest = review(data, "expected_hash")
            reply = data["human_reply"]
            require(isinstance(reply, str) and 0 < len(reply) <= 8192)
            record = work.get(key)
            require(record["current_rev"] == revision and record["review_hash"] == digest,
                    "草稿版本已变化，请重新载入。")
            return work.return_for_revision(key, reply)
        if route == "mark_verified":
            fields(data, ("run_id", "note"))
            key = run_id(data["run_id"])
            require(self.decorate(work.get(key))["can_verify"], "任务没有可核查的成功结果。")
            note = data["note"]
            require(isinstance(note, str) and 0 < len(note) <= 8192)
            return work.mark_verified(key, note)
        if route == "reset":
            fields(data, ())
            self.reset()
            return {"ok": True}
        raise AssertionError(route)

    def compat_science(self, route, args, changes, candidate_hash):
        work = self.work
        listing = work.preview_science_edit(*args)
        valid = [file["path"] for file in listing["files"] if file["status"] == "ready"]
        if len(valid) != 1:
            return dict(status="full_edit", fields=[], software=listing["program"], locked_sections=[],
                        fallback_reason_key="editor.unrecognized")
        if route == "apply_edit":
            return work.apply_science_edit(*args, valid[0], changes, sha256(candidate_hash))
        result = work.preview_science_edit(*args, valid[0], changes)
        result["target_file"] = result["path"]
        result["software"] = listing["program"]
        result["locked_sections"] = ["editor.locked.unedited_bytes"]
        result["fields"] = [dict(field, key=field["id"], control="textarea" if field["format"] == "multiline" else "text",
                                 hint_key="editor.hint") for field in result["fields"]]
        return result

    def simulate_policy_cases(self):
        results = []
        for program, group in self.demo_cases.items():
            for kind, run_id in group.items():
                if kind == "template":
                    continue
                row = self.work.get(run_id)
                entry = dict(run_id=run_id, program=program, case=kind)
                current = row["workflow_code"]
                if current not in EDITABLE:
                    results.append(dict(entry, status="existing", workflow_code=current))
                    continue
                try:
                    submitted = self.work.submit_auto(run_id, row["current_rev"], row["review_hash"])
                    status = "accepted" if submitted["workflow_code"] == "QUEUED" else "uncertain" if (
                        submitted["workflow_code"] == "SUBMIT_UNKNOWN") else "manual"
                    results.append(dict(entry, status=status, reason=submitted.get("detail_summary", "")))
                except PolicyReviewRequired as exc:
                    result = dict(entry, status="manual", reason=str(exc))
                    if exc.evidence:
                        result["evidence"] = exc.evidence
                    results.append(result)
                except (ValueError, OSError) as exc:
                    results.append(dict(entry, status="manual", reason=str(exc)))
        return {"results": results, "auto_policy": self.work.auto_policy()}

    @staticmethod
    def validate_policy_rules(data):
        fields(data, ("rules", "max_submissions", "valid_hours"))
        for rule in array(data["rules"], 20):
            fields(rule, ("template_run_id", "revision", "hash", "partitions", "limits",
                          "coordinate_paths", "scientific_fields"))
            TrialService.validate_policy(dict({k: v for k, v in rule.items() if k != "scientific_fields"},
                                              stages=["Other"], max_submissions=data["max_submissions"],
                                              valid_hours=data["valid_hours"]))
            require(type(rule["scientific_fields"]) is dict and len(rule["scientific_fields"]) <= 16)
            for path, changes in rule["scientific_fields"].items():
                relpath(path)
                require(type(changes) is dict and len(changes) <= 20)

    @staticmethod
    def validate_policy(data):
        fields(data, ("template_run_id", "revision", "hash", "stages", "partitions", "limits",
                      "coordinate_paths", "max_submissions", "valid_hours"))
        run_id(data["template_run_id"])
        matching(data["revision"], r"rev_[0-9]{3,8}")
        sha256(data["hash"])
        for stage in array(data["stages"], 8):
            matching(stage, r"CREST|Gaussian|ORCA|NQCC|Other")
        for part in array(data["partitions"], 8):
            matching(part, r"[a-zA-Z0-9_.-]{1,48}")
        paths = data["coordinate_paths"]
        require(type(paths) is list and len(paths) <= 16)
        for path in paths:
            relpath(matching(path, r"inputs/[a-zA-Z0-9_./-]{1,100}\.xyz"))
        limits = data["limits"]
        fields(limits, ("max_cpus_per_task", "max_mem_gb", "max_walltime_hours", "max_array_tasks"))
        require(all(type(v) in {int, float} and 0 < v <= 10000 for v in limits.values()))
        require(type(data["max_submissions"]) is int and 1 <= data["max_submissions"] <= 100)
        require(type(data["valid_hours"]) in {int, float} and 0 < data["valid_hours"] <= 168)

    def save_full_edit(self, data):
        fields(data, ("run_id", "revision", "expected_hash", "working_files", "remote_dir", "note"))
        key, revision, digest = review(data, "expected_hash")
        record = self.work.get(key)
        require(record["current_rev"] == revision and record["review_hash"] == digest
                and record["working_hash"] == digest, "草稿版本已变化，请重新载入。")
        files = data["working_files"]
        require(type(files) is dict and files.keys() == record["working_files"].keys()
                and all(isinstance(value, str) for value in files.values()))
        require(data["remote_dir"] == record["remote_dir"], "离线试用固定模拟作业目录。")
        note = data["note"]
        require(isinstance(note, str) and len(note) <= 8192)
        saved = self.work.save_draft_working(key, files, record["remote_dir"], note, digest)
        return self.work.freeze_revision(key, "全文编辑", saved["working_hash"])

    def advance(self, data):
        fields(data, ("parent_run_id", "step_id", "stage"))
        parent = run_id(data["parent_run_id"])
        recipe = {"002_gaussian": ("cluster_followup", "CREST"), "007_nqcc": ("nqcc_followup", "ORCA")}
        require(parent in recipe and (data["step_id"], data["stage"]) == recipe[parent], "此试用入口只开放预设接续步骤。")
        snapshot, artifact = self.snapshots[parent]
        extra = {"inputs/partner.xyz": XYZ} if parent == "002_gaussian" else {}
        return self.work.advance_stage(parent, data["step_id"], data["stage"], {SCRIPT: CREST_SCRIPT, **extra},
                                       {"inputs/seed.xyz": artifact}, snapshot=snapshot)
