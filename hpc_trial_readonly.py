"""Read-only browser projection of one explicitly selected Workbench project."""

import re
import threading
from pathlib import Path, PurePosixPath

from hpc_core import HINTS, TERMINAL, Workbench, WorkbenchError, now, program_evidence, read
from hpc_slurm import RemoteError, relpath, remote_path
from hpc_trial_integration import run_id, workflows
from hpc_trial_protocol import calculation_view

LOG_BYTES = 65536
LOG_LINES = 80
TASK_ID = re.compile(r"[0-9]{1,8}")
JOB_ID = re.compile(r"[1-9][0-9]{0,18}")
SLURM_STATE = re.compile(r"[A-Z_]{1,32}")
EXIT_CODE = re.compile(r"[0-9]{1,5}:[0-9]{1,5}")


def confined(path, parent):
    """Reject links and Windows directory redirects, even when they resolve inside the project."""
    return path.resolve() == path and path.is_relative_to(parent)


class ReadOnlyTrialService:
    read_only = True

    def __init__(self, folder, transport=None):
        root = Path(folder).resolve()
        config = root / "project.json"
        if not confined(config, root) or not config.is_file():
            raise WorkbenchError("请选择一个已有工作台课题。")
        self.work = Workbench(root, transport=transport)
        if transport is None and (self.work.transport.sexec.name.lower() not in {"sexec", "sexec.exe"}
                                  or self.work.transport.profile.suffix.lower() != ".tlp"):
            raise WorkbenchError("课题未配置受支持的 Bitvise 查询程序。")
        self.lock = threading.RLock()
        self.transport = self.work.transport
        private = [str(root), self.work.remote_root]
        private.extend(str(self.work.config.get(name) or "") for name in ("sexec", "sftpc", "bitvise_profile"))
        private += [path.replace("\\", "/") for path in private]
        self.redact = re.compile("|".join(re.escape(path) for path in sorted(set(private) - {""}, key=len, reverse=True)),
                                 re.IGNORECASE)

    def _text(self, value, limit=4096):
        if not isinstance(value, str):
            return ""
        # Display record text and logs, but never expose connector configuration or absolute storage paths.
        value = self.redact.sub("[…]", value)
        value = re.sub(r"(?i)(?:[A-Z]:[\\/]|(?:^|(?<=[\s=\"'(:]))/)[^\r\n\"'<>|\s]+", "[…]", value)
        return value[:limit]

    def _read_run(self, key):
        folder = self.work.runs / run_id(key)
        record = folder / "run.json"
        if not confined(record, self.work.root) or not record.is_file():
            raise FileNotFoundError
        run = read(record)
        if run.get("run_id") != key:
            raise WorkbenchError("轮次记录标识与目录不一致。")
        return run

    def _cache(self, key, task):
        if not TASK_ID.fullmatch(task):
            return ""
        folder = self.work.runs / key
        log = folder / "logs" / (task + ".txt")
        if not confined(log, folder) or not log.is_file():
            return ""
        with log.open("rb") as stream:
            end = stream.seek(0, 2)
            stream.seek(max(0, end - LOG_BYTES))
            data = stream.read(LOG_BYTES).decode("utf-8", errors="replace")
        return self._text("\n".join(data.splitlines()[-LOG_LINES:]), LOG_BYTES)

    def _record(self, run, detail=False):
        key, code = run["run_id"], run["workflow_code"]
        tasks = [{k: self._text(task.get(k)) for k in
                  ("task_id", "label", "scheduler", "program", "verification", "input_rel", "sha")}
                 for task in run["tasks"]]
        jid = str(run.get("slurm_job_id") or "")
        jid = jid if JOB_ID.fullmatch(jid) else None
        calc = calculation_view(run, TERMINAL)
        states = {t.get("slurm_state") for t in run["tasks"]} - {None, ""}
        slurm = self._text(next(iter(states))) if len(states) == 1 else "PARTIAL_FAIL" if states else {
            "QUEUED": "PENDING", "RUNNING": "RUNNING",
        }.get(code, "NOT_SUBMITTED")
        terminal = bool(tasks) and states <= TERMINAL and all(t.get("slurm_state") for t in run["tasks"])
        stage = self._text(run["stage"])
        flow = run.get("flow")
        if flow:
            flow = dict(flow_id=self._text(flow["flow_id"]), step_id=self._text(flow["step_id"]),
                        steps=[{k: self._text(step.get(k)) for k in ("id", "label", "program")} for step in flow["steps"]])
        current = self._text(run["current_rev"])
        submitted = self._text(run.get("submitted_rev"))
        review_hash = self._text(run["review_hash"])
        submitted_hash = next((r["manifest_sha256"] for r in run["revisions"] if r["rev_id"] == submitted), "")
        if run.get("input_origin") == "observed_at_adoption":
            submitted_hash = ""
        upstream = run.get("handoff") or {}
        artifact_sources = {self._text(path): {"source": self._text(meta.get("source"))}
                            for path, meta in upstream.get("artifacts", {}).items()}
        result = dict(run_id=key, stage=stage, software="ORCA" if stage == "NQCC" else stage,
                      note=self._text(run.get("note")), source=self._text(run.get("source")),
                      workflow_code=code, workflow_hint=HINTS.get(code, code),
                      detail_summary=self._text(run.get("detail_summary")),
                      visibility=run.get("visibility", "visible"), terminal=terminal,
                      slurm_job_id=jid, job_id=jid or "—", job_id_full=jid or "—",
                      scheduler_state=self._text(run["scheduler_state"]), slurm_state_code=slurm,
                      slurm_summary=self._text(run["scheduler_state"]), program_state=self._text(run["program_state"]),
                      verification_state=self._text(run["verification_state"]), tasks=tasks,
                      current_rev=current, submitted_rev=submitted, review_hash=review_hash,
                      submitted_hash=self._text(submitted_hash), manifest_hash="sha256:" + review_hash[:12],
                      calc_status=calc["status"], calc_summary=calc["reason"] or calc["label"],
                      failure_reason=calc["reason"], calculation={k: calc[k] for k in ("status", "label_key", "reason")},
                      flow=flow,
                      step_result=dict(structures=sorted({t["input_rel"] for t in tasks if t["input_rel"]}),
                                       upstream={"artifacts": artifact_sources},
                                       progress=dict(total=len(tasks), terminal=sum(t.get("slurm_state") in TERMINAL
                                                                                   for t in run["tasks"]))),
                      editable=False, can_trash=False, can_cancel=False, can_archive=False, can_restore=False,
                      can_verify=False, actions=dict(trash=False, cancel=False, archive=False, restore=False))
        if detail:
            result["logs"] = {t["task_id"]: self._cache(key, t["task_id"]) for t in tasks}
            result["questions"] = [self._text(q) for q in run.get("questions", [])]
            result["event_evidence"] = [{name: self._text(event.get(name))
                                        for name in ("at", "actor", "event", "detail", "manifest_sha256")}
                                       for event in run["events"]]
        return result

    def iter_runs(self):
        """Read each validated local record once, without collecting logs or taking write locks."""
        if confined(self.work.runs, self.work.root) and self.work.runs.is_dir():
            for folder in self.work.runs.iterdir():
                if not re.fullmatch(r"[0-9]{3,8}_[a-z]{1,16}", folder.name):
                    continue
                try:
                    yield self._read_run(folder.name)
                except FileNotFoundError:
                    continue

    def project(self):
        records = [self._record(run) for run in self.iter_runs()]
        records.sort(key=lambda run: int(run["run_id"].split("_")[0]), reverse=True)
        steps = workflows(records)
        for workflow in steps:
            for item in workflow["steps"]:
                item["approvable"] = False
        return {"project": {"project_name": self._text(self.work.config.get("project_name")),
                            "read_only": True, "locale": "zh-CN", "workflows": steps}, "runs": records}

    def run(self, key):
        return self._record(self._read_run(key), detail=True)

    @staticmethod
    def _observation(status, **evidence):
        return dict(status=status, checked_at=now(), **evidence)

    def _known_job(self, run):
        jid = str(run.get("slurm_job_id") or "")
        if not JOB_ID.fullmatch(jid):
            return None
        directory = remote_path(run.get("submitted_dir"))
        if not directory.startswith(self.work.remote_root + "/"):
            return None
        return jid, directory

    def _query(self, run):
        try:
            known = self._known_job(run)
        except ValueError:
            known = None
        if not known:
            return "unverified", None, {}
        jid, directory = known
        try:
            jobs = self.transport.known_status(jid)
        except (OSError, RemoteError, ValueError):
            return "unavailable", None, {}
        if not jobs:
            return "not_found", None, {}
        scoped = {key: row for key, row in jobs.items() if row.get("workdir") == directory and
                  (key == jid or re.fullmatch(re.escape(jid) + r"_[0-9]+", key))}
        return ("ok", known, scoped) if scoped else ("unverified", None, {})

    def live_status(self, key):
        run = self._read_run(key)
        status, known, jobs = self._query(run)
        if not known:
            return self._observation(status, rows=[])
        jid, _ = known
        rows = []
        for task in run["tasks"]:
            identifier = task["task_id"]
            row = jobs.get(f"{jid}_{identifier}" if run["is_array"] else jid)
            if row and SLURM_STATE.fullmatch(row.get("state", "")):
                exit_code = row.get("exit", "")
                rows.append(dict(task_id=identifier, state=row["state"], exit=exit_code if EXIT_CODE.fullmatch(exit_code) else ""))
        return self._observation("ok" if rows else "not_found", rows=rows)

    def live_log(self, key, identifier, *, expected_job=None):
        if not TASK_ID.fullmatch(identifier):
            raise WorkbenchError("无效的子任务编号。")
        run = self._read_run(key)
        task = next((t for t in run["tasks"] if t["task_id"] == identifier), None)
        if task is None:
            raise FileNotFoundError
        if expected_job is not None and self._known_job(run) != expected_job:
            return self._observation("unverified")
        status, known, jobs = self._query(run)
        if not known:
            return self._observation(status)
        jid, directory = known
        if (f"{jid}_{identifier}" if run["is_array"] else jid) not in jobs:
            return self._observation("unverified")
        choices = []
        for path in Workbench._task_log_candidates(run, task):
            try:
                name = PurePosixPath(relpath(path))
            except ValueError:
                continue
            if name.suffix.lower() in {".log", ".out", ".err"} and not any(part.startswith(".") for part in name.parts):
                choices.append(name.as_posix())
        if not choices:
            return self._observation("unverified")
        try:
            found = self.transport.log_tails(directory, {identifier: choices}, LOG_LINES,
                                             project_root=self.work.remote_root).get(identifier)
            if not found or found[0] not in choices:
                return self._observation("not_found")
            text = found[1]
            program, _, _ = program_evidence(run["stage"], text)
            return self._observation("ok", text=self._text(text, LOG_BYTES), program=self._text(program))
        except (OSError, RemoteError, ValueError):
            return self._observation("unavailable")
