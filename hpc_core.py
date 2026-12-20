"""Local ledger and approvals shared by the workbench and Agent CLI."""

import contextlib
import copy
import difflib
import hashlib
import json
import os
import re
import shlex
import tempfile
import time
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path, PurePosixPath

from hpc_slurm import BitviseSlurm, RemoteError, Rejected, relpath, remote_path
from hpc_science_edit import scientific_preview
from hpc_trial_protocol import calculation_view, declared_flow, log_failure_reason, ui_locale

SCRIPT = "scripts/submit.slurm"
AGENTS = {"agent", "codex", "gemini"}
STAGE_PROGRAM = {"CREST": "CREST", "Gaussian": "Gaussian", "ORCA": "ORCA", "NQCC": "ORCA"}
QUICK_FIELDS = {"--cpus-per-task": r"[1-9]\d*", "--mem": r"[1-9]\d*[KMGTP]?",
                "--time": r"(?:\d+-)?\d+:[0-5]\d:[0-5]\d",
                "--partition": r"[A-Za-z0-9_.-]+(?:,[A-Za-z0-9_.-]+)*"}
EDITABLE = {"DRAFT", "PENDING_REVIEW", "NEEDS_INPUT", "REVISION_REQ", "SUBMIT_FAILED"}
ACTIVE = {"QUEUED", "RUNNING", "PARTIAL_FAIL", "CANCEL_REQUESTED"}
TERMINAL = {"COMPLETED", "FAILED", "CANCELLED", "TIMEOUT", "OUT_OF_MEMORY", "NODE_FAIL",
            "BOOT_FAIL", "PREEMPTED", "DEADLINE", "REVOKED", "SPECIAL_EXIT"}
HINTS = dict(DRAFT="草稿", PENDING_REVIEW="待审阅", NEEDS_INPUT="待我决定", REVISION_REQ="退回修改",
             SUBMITTING="正在提交", SUBMIT_UNKNOWN="提交待确认", SUBMIT_FAILED="预检失败",
             QUEUED="排队中", RUNNING="运行中", PARTIAL_FAIL="有异常", ARCHIVED="已结束",
             CANCEL_REQUESTED="已请求取消", VOIDED="已作废", SUPERSEDED="已有修订")


class WorkbenchError(ValueError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def je(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2).encode()


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=".writing-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, path)
    finally:
        Path(temp).unlink(missing_ok=True)


@contextlib.contextmanager
def locked(path, wait=5):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        if handle.tell() == 0:
            handle.write(b"0")
            handle.flush()
        deadline = time.monotonic() + wait
        while True:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise WorkbenchError("另一操作正在使用此记录。") from exc
                time.sleep(0.05)
        yield  # Closing the handle releases the OS lock, including on process exit.


def validate_files(files):
    result = {}
    seen = set()
    for name, content in files.items():
        name = relpath(name)
        if name.casefold() in seen or name.casefold().startswith(".hpcwb"):
            raise WorkbenchError(f"文件名冲突：{name}")
        seen.add(name.casefold())
        result[name] = content.encode() if isinstance(content, str) else bytes(content)
    if SCRIPT not in result:
        raise WorkbenchError(f"缺少 {SCRIPT}")
    return result


def manifest(files):
    return {name: {"bytes": len(data), "sha256": sha(data)} for name, data in sorted(files.items())}


def save_bundle(folder, files):
    folder.mkdir(parents=True)
    for name, content in files.items():
        write(folder / "files" / name, content)
    value = je(manifest(files))
    write(folder / "manifest.json", value)
    return sha(value)


def load_bundle(folder):
    mapping = read(folder / "manifest.json")
    files = {}
    root = (folder / "files").resolve()
    for name, meta in mapping.items():
        path = root / relpath(name)
        if not path.resolve().is_relative_to(root):
            raise WorkbenchError(f"输入路径超出快照：{name}")
        data = path.read_bytes()
        if sha(data) != meta["sha256"]:
            raise WorkbenchError(f"输入快照校验失败：{name}")
        files[name] = data
    return files


def text_files(files):
    return {key: value.decode("utf-8", errors="replace") for key, value in files.items()}


def directives(script):
    if b"\r" in script or script.startswith(b"\xef\xbb\xbf"):
        raise WorkbenchError("提交脚本须保存为 UTF-8 无 BOM、LF 换行。")
    lines = script.decode("utf-8").splitlines()
    if not lines or lines[0].strip() not in {"#!/bin/bash", "#!/usr/bin/bash", "#!/usr/bin/env bash"}:
        raise WorkbenchError("提交脚本须使用 Bash shebang，例如 #!/bin/bash。")
    rows = []
    for line in lines[1:]:
        if line.strip() and not line.lstrip().startswith("#"):
            break
        if line.lstrip().startswith("#SBATCH "):
            rows.append(line.lstrip())
    return rows


def options(script):
    output = {}
    short = {"-a": "--array", "-t": "--time", "-N": "--nodes", "-n": "--ntasks", "-c": "--cpus-per-task",
             "-J": "--job-name", "-o": "--output", "-e": "--error", "-p": "--partition", "-D": "--chdir"}
    for line in directives(script):
        parts = shlex.split(line[len("#SBATCH "):])
        if not parts:
            continue
        key, sep, value = parts[0].partition("=")
        if not sep and key.startswith("-") and not key.startswith("--") and len(key) > 2:
            key, value = key[:2], key[2:]
        key = short.get(key, key)
        output[key] = value or (parts[1] if len(parts) > 1 else "")
    forbidden = {"--chdir", "--wrap", "--export-file", "--input", "-i", "--clusters", "-M"}
    if forbidden & output.keys():
        raise WorkbenchError("脚本含会改变已核查运行路径或输入的 Slurm 选项。")
    for key in ("--output", "--error"):
        if key in output:
            relpath(output[key].replace("%", "_"))
    return output


def task_ids(spec):
    if not spec:
        return []
    if not re.fullmatch(r"\d+(?:-\d+(?::\d+)?)?(?:,\d+(?:-\d+(?::\d+)?)?)*(?:%[1-9]\d*)?", spec):
        raise WorkbenchError("Slurm 数组范围无效。")
    ids = set()
    for piece in spec.split("%")[0].split(","):
        interval, _, increment = piece.partition(":")
        first, _, last = interval.partition("-")
        low, high, step = int(first), int(last or first), int(increment or 1)
        if high < low or step == 0 or high > 9999999 or len(range(low, high + 1, step)) > 100000:
            raise WorkbenchError("Slurm 数组范围过大或无效。")
        ids.update(range(low, high + 1, step))
        if len(ids) > 100000:
            raise WorkbenchError("Slurm 数组范围过大。")
    return [str(i) for i in sorted(ids)]


def plan_tasks(files, mapping=None):
    ids = task_ids(options(files[SCRIPT]).get("--array"))
    input_paths = [name for name in files if PurePosixPath(name).suffix.lower() in {".inp", ".xyz", ".gjf", ".com"}]
    result = []
    if set(mapping or {}) - set(ids or ["0"]):
        raise WorkbenchError("映射的编号超出提交脚本的数组范围。")
    for identifier in ids or ["0"]:
        explicit = (mapping or {}).get(identifier, {})
        match = input_paths[0] if not ids and len(input_paths) == 1 else ""
        input_name = explicit.get("input_rel") or match
        output = explicit.get("output_rel", "")
        if input_name and input_name not in files:
            raise WorkbenchError(f"映射的子任务输入缺失：{identifier}")
        result.append(dict(task_id=identifier, label=f"#{int(identifier):02d}", input_rel=input_name,
                           output_rel=relpath(output) if output else "", sha=sha(files[input_name])[:8] if input_name else "",
                           scheduler="未提交", program="未运行", verification="未核查", retry=False, default_retry=False))
    return result


def job_number(raw):
    if not re.fullmatch(r"[1-9]\d*(?:;[A-Za-z0-9_.-]+)?", str(raw)):
        raise WorkbenchError("作业号回执格式无效。")
    return str(raw).partition(";")[0]


def grant_bounds(files):
    opts = options(files[SCRIPT])
    approved = {"--job-name", "--partition", "--cpus-per-task", "--mem", "--time", "--array",
                "--nodes", "--ntasks", "--ntasks-per-node", "--output", "--error"}
    if set(opts) - approved or any(opts.get(k, "1") != "1" for k in ("--nodes", "--ntasks", "--ntasks-per-node")):
        raise WorkbenchError("此脚本资源参数需要逐次人工确认。")
    cpu = re.fullmatch(r"[1-9]\d*", opts.get("--cpus-per-task", ""))
    mem = re.fullmatch(r"([1-9]\d*)([KMGTP]?)B?", opts.get("--mem", ""), re.I)
    wall = re.fullmatch(r"(?:(\d+)-)?(\d+):([0-5]\d):([0-5]\d)", opts.get("--time", ""))
    if not cpu or not mem or not wall:
        raise WorkbenchError("批次授权须明确指定任务核数、内存和时限。")
    day, h, m, s = (int(value or 0) for value in wall.groups())
    units = {"": 1/1024, "K": 1/1024**2, "M": 1/1024, "G": 1, "T": 1024, "P": 1024**2}
    return dict(max_cpus_per_task=int(cpu[0]), max_mem_gb=int(mem[1])*units[mem[2].upper()],
                max_walltime_hours=day*24+h+m/60+s/3600, max_array_tasks=len(task_ids(opts.get("--array"))) or 1)


def xyz_coordinates(data):
    lines = data.splitlines()
    if len(lines) < 3 or not re.fullmatch(rb"[1-9][0-9]{0,5}", lines[0]) or lines[1]:
        return False
    number = rb"[+-]?(?:\d{1,8}(?:\.\d{0,12})?|\.\d{1,12})"
    atom = rb"[A-Z][a-z]?" + (rb"[ \t]+" + number) * 3
    return len(lines) == int(lines[0]) + 2 and all(re.fullmatch(atom, row) for row in lines[2:])


def quick_fields(script):
    fields, seen = {}, set()
    lines = script.decode().splitlines(keepends=True)
    if not directives(script):
        return lines, fields
    for index, line in enumerate(lines[1:], 1):
        if line.strip() and not line.lstrip().startswith("#"):
            break
        if not line.lstrip().startswith("#SBATCH"):
            continue
        match = re.fullmatch(r"([ \t]*#SBATCH +(--[a-z-]+)[= ])([^ \t\n]+)([ \t]*\n?)", line)
        if not match or match[2] in seen:
            return lines, {}
        seen.add(match[2])
        if match[2] in QUICK_FIELDS and re.fullmatch(QUICK_FIELDS[match[2]], match[3], re.I):
            fields[match[2]] = (index, match)
    return lines, fields
class Workbench:
    def __init__(self, folder, transport=None):
        self.root = Path(folder).resolve()
        if not (self.root / "project.json").is_file():
            raise WorkbenchError("请选择已初始化的课题。")
        self.config = read(self.root / "project.json")
        if self.config.get("schema_version") != 1:
            raise WorkbenchError("无法识别课题格式。")
        self.remote_root = remote_path(self.config["remote_root"])
        self.runs = self.root / "runs"
        self.lock = self.root / ".hpcwb.lock"
        self.transport = transport or BitviseSlurm(self.config["sexec"], self.config["sftpc"], self.config["bitvise_profile"])

    @staticmethod
    def init(folder, remote_root, name=None, sexec=None, sftpc=None, profile=None):
        root = Path(folder).resolve()
        with locked(root / ".hpcwb.lock"):
            path = root / "project.json"
            if path.exists():
                raise WorkbenchError("课题已经初始化。")
            write(path, je(dict(schema_version=1, project_name=name or root.name, remote_root=remote_path(remote_root),
                                sexec=sexec or r"sexec.exe", sftpc=sftpc or r"sftpc.exe",
                                bitvise_profile=profile or r"unconfigured.tlp")))
        return root

    def _dir(self, run_id):
        if not re.fullmatch(r"\d{3,}_[a-z]+", str(run_id)):
            raise WorkbenchError("无效轮次编号。")
        folder = self.runs / run_id
        if folder.is_symlink():
            raise WorkbenchError("轮次目录不能是符号链接。")
        return folder

    def _load(self, run_id):
        return read(self._dir(run_id) / "run.json")

    def _runs(self):
        return sorted((read(p) for p in self.runs.glob("*/run.json") if not p.parent.name.startswith(".")),
                      key=lambda r: int(r["run_id"].split("_")[0]), reverse=True)

    def _persist(self, run):
        folder = self._dir(run["run_id"])
        write(folder / "run.json", je(run))
        # run.json commits the event and state together. The JSONL is its readable projection.
        with contextlib.suppress(OSError):
            write(folder / "events.jsonl", ("\n".join(json.dumps(e, ensure_ascii=False) for e in run["events"]) + "\n").encode())

    def _event(self, run, actor, event, detail, **evidence):
        run["updated_at"] = now()
        run["events"].append(dict(at=run["updated_at"], actor=actor, event=event, detail=detail, **evidence))
        self._persist(run)

    def _files(self, run, rev=None):
        folder = self._dir(run["run_id"])
        ref = folder / "revisions" / rev if rev else folder / "working" / run["working_ref"]
        return load_bundle(ref)

    def _view(self, run, detail):
        view = copy.deepcopy(run)
        view.setdefault("visibility", "visible")
        submitted = next((rev["manifest_sha256"] for rev in view["revisions"]
                          if rev["rev_id"] == view.get("submitted_rev")), None)
        view["submitted_hash"] = None if view.get("input_origin") == "observed_at_adoption" else submitted
        view.setdefault("flow", None)
        view["calculation"] = calculation_view(run, TERMINAL)
        snapshots = [e["result_snapshot"] for e in run["events"] if "result_snapshot" in e]
        view["step_result"] = dict(
            structures=run.get("input_structures") or sorted({t["input_rel"] for t in run["tasks"] if t["input_rel"]}),
            progress=dict(terminal=sum(t.get("slurm_state") in TERMINAL for t in run["tasks"]),
                          total=len(run["tasks"])),
            upstream=run.get("handoff"), result_snapshots=snapshots,
        )
        view["notifications"] = [
            {key: value for key, value in notice.items() if key != "destination"}
            for notice in view.get("notifications", [])
        ]
        view.pop("agent_session", None)
        visible = view["visibility"] == "visible"
        terminal = bool(run["tasks"]) and all(t.get("slurm_state") in TERMINAL for t in run["tasks"])
        view["actions"] = dict(trash=visible and run["source"] in AGENTS and self.can_void_draft(run),
                               archive=visible and bool(run["slurm_job_id"]) and terminal,
                               restore=view["visibility"] in {"trashed", "archived"},
                               cancel=visible and bool(run["slurm_job_id"]) and not terminal
                               and run["workflow_code"] in ACTIVE - {"CANCEL_REQUESTED"})
        view["workflow_hint"] = HINTS[view["workflow_code"]]
        view["job_id"] = view.get("slurm_job_id") or ("待对账" if view["workflow_code"] == "SUBMIT_UNKNOWN" else "—")
        view["job_id_full"] = view.get("job_id_raw") or view["job_id"]
        view["manifest_hash"] = f"sha256:{view['review_hash'][:12]}"
        view["home_summary"] = view.get("detail_summary") or view["note"] or view["workflow_hint"]
        if run.get("submitted_rev") and run.get("submitted_dir"):
            view["remote_dir"] = run["submitted_dir"]
        if detail:
            view["event_evidence"] = view["events"]
            view["working_files"] = text_files(self._files(run, run.get("submitted_rev")))
            view["revisions"] = [{**r, "files": text_files(self._files(run, r["rev_id"]))} for r in run["revisions"]]
            view["logs"] = {}
            for task in view["tasks"]:
                path = self._dir(view["run_id"]) / "logs" / f"{task['task_id']}.txt"
                if path.is_file():
                    view["logs"][task["task_id"]] = path.read_text(encoding="utf-8")
        view["events"] = [(e["at"], e["actor"], e["event"], e["detail"]) for e in run["events"]]
        return view

    def get(self, run_id):
        with locked(self.lock):
            return self._view(self._load(run_id), True)

    def load_project(self):
        with locked(self.lock):
            records = self._runs()
            path = self.root / "connection.json"
            status = read(path) if path.is_file() else dict(last_synced_at=None, is_offline=True)
            ctx = {**self.config, **status, "project_dir": str(self.root),
                   "active_grants": [g for g in self._grants(records) if self._active_grant(g)],
                   "auto_policy": self._policy_view(records)}
            return ctx, [self._view(r, False) for r in records]

    def _create(self, files, stage, note, actor, parent=None, questions=(), mapping=None, handoff=None,
                flow=None, agent_session=None, revises_event=None, batch=None):
        if stage not in {*STAGE_PROGRAM, "Other"}:
            raise WorkbenchError("阶段应为 CREST、Gaussian、ORCA、NQCC 或 Other。")
        previous = self._load(parent) if parent else None
        if revises_event:
            notice = next((n for n in (previous or {}).get("notifications", []) if n["event_id"] == revises_event), None)
            if not notice or actor not in AGENTS or (notice.get("destination") and agent_session != notice["destination"]):
                raise WorkbenchError("请绑定原轮次的通知事件和原 Agent 会话。")
            if previous.get("flow"):
                flow = previous["flow"]
                step = next(row for row in flow["steps"] if row["id"] == flow["step_id"])
                if stage != step["program"]:
                    raise WorkbenchError("修订草稿应保留原计算步骤。")
            for child in self._runs():
                if child.get("revises_event") == revises_event:
                    raise WorkbenchError(f"该通知已生成修订草稿：{child['run_id']}")
        files = validate_files(files)
        tasks = plan_tasks(files, mapping)
        seq = max((int(path.name.split("_")[0]) for path in self.runs.glob("*") if re.fullmatch(r"\d+_[a-z]+", path.name)), default=0)+1
        run_id = f"{seq:03d}_{stage.lower()}"
        folder = self._dir(run_id)
        working = uuid.uuid4().hex
        save_bundle(folder / "working" / working, files)
        snap = save_bundle(folder / "revisions" / "rev_001", files)
        run = dict(run_id=run_id, stage=stage, note=note, source="人工" if actor == "human" else actor,
                   grant="", parent_run=parent or "", remote_dir=f"{self.remote_root}/{run_id}",
                   workflow_code="NEEDS_INPUT" if questions else "DRAFT" if actor == "human" else "PENDING_REVIEW", detail_summary="",
                   scheduler_state="未提交", program_state="未运行", verification_state="未核查",
                   current_rev="rev_001", submitted_rev=None, submit_token=None, slurm_job_id=None,
                   review_hash=snap, working_hash=snap, working_ref=working,
                   questions=list(questions), human_reply="", tasks=tasks, is_array=bool(options(files[SCRIPT]).get("--array")), attempts=[], events=[],
                   input_structures=sorted({name for name in files if PurePosixPath(name).suffix.lower() in
                                            {".xyz", ".gjf", ".com", ".inp"}}),
                   revisions=[dict(rev_id="rev_001", label="rev_001", created_at=now(), manifest_sha256=snap)])
        if handoff:
            run["handoff"] = handoff
        if batch:
            run["batch"] = batch
        if flow:
            run["flow"] = {"flow_id": run_id, **flow}
        if agent_session:
            run["agent_session"] = agent_session
        if revises_event:
            run["revises_event"] = revises_event
        if handoff or revises_event:
            run["manual_review_required"] = True
        self._event(run, actor, "阶段接续" if handoff else "创建草稿", note or run_id,
                    manifest_sha256=snap, **({"handoff": handoff} if handoff else {}))
        if previous and previous["workflow_code"] == "REVISION_REQ":
            previous["workflow_code"] = "SUPERSEDED"
            self._event(previous, actor, "已有修订草稿", run_id, child_run=run_id)
        return run

    @staticmethod
    def _agent_session(actor, session):
        if session is None:
            return None
        if (actor not in AGENTS or type(session) is not dict or set(session) != {"provider", "conversation_id"}
                or session["provider"] not in ("codex", "antigravity")
                or not isinstance(session["conversation_id"], str)
                or not re.fullmatch(r"[a-zA-Z0-9_-]{8,128}", session["conversation_id"])
                or (actor in {"codex", "gemini"} and session["provider"] != {"codex": "codex", "gemini": "antigravity"}[actor])):
            raise WorkbenchError("原 Agent 会话登记无效。")
        return dict(session)

    def create_draft(self, files, stage, note="", actor="human", parent=None, questions=(), mapping=None, *,
                     steps=None, agent_session=None, revises_event=None, batch_id=None, purpose=None):
        flow = None
        batch = None
        if batch_id is not None or purpose is not None:
            if (not isinstance(batch_id, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", batch_id)
                    or not isinstance(purpose, str) or not purpose.isprintable() or not 1 <= len(purpose.strip()) <= 80):
                raise WorkbenchError("请同时声明批次编号和计算目的。")
            batch = dict(id=batch_id, purpose=purpose.strip())
        if steps is not None:
            if revises_event:
                raise WorkbenchError("修订草稿由原任务继承流程。")
            steps = declared_flow(steps, None, stage)
            flow = dict(step_id=steps[0]["id"], steps=steps)
        session = self._agent_session(actor, agent_session)
        with locked(self.lock):
            return self._view(self._create(files, stage, note, actor, parent, questions, mapping,
                                           flow=flow, agent_session=session, revises_event=revises_event, batch=batch), True)

    @staticmethod
    def _editable(run):
        if run["workflow_code"] not in EDITABLE:
            raise WorkbenchError("此轮工作副本已锁定，请从历史结果另建草稿。")

    @staticmethod
    def _mapping(run):
        return {task["task_id"]: {k: task[k] for k in ("input_rel", "output_rel")}
                for task in run["tasks"] if task["input_rel"]}

    def save_draft_working(self, run_id, working_files, remote_dir, note, expected_hash=None):
        with locked(self.lock):
            run = self._load(run_id)
            self._editable(run)
            if expected_hash is not None and run["working_hash"] != expected_hash:
                raise WorkbenchError("工作副本已被另一操作更新，请重新载入后比较。")
            where = remote_path(remote_dir)
            if not where.startswith(self.remote_root + "/"):
                raise WorkbenchError("提交目录须在当前课题远端根目录内。")
            old = self._files(run)
            files = validate_files({name: old[name] if name in old and isinstance(content, str)
                                    and old[name].decode("utf-8", errors="replace") == content else content
                                    for name, content in working_files.items()})
            mapping = {k: v for k, v in self._mapping(run).items() if v["input_rel"] in files}
            active_ids = set(task_ids(options(files[SCRIPT]).get("--array")) or ["0"])
            tasks = plan_tasks(files, {k: v for k, v in mapping.items() if k in active_ids})
            h = sha(je(manifest(files)))
            if h != run["working_hash"]:
                working = uuid.uuid4().hex
                save_bundle(self._dir(run_id) / "working" / working, files)
                run.update(working_ref=working, working_hash=h)
            run.update(tasks=tasks, is_array=bool(options(files[SCRIPT]).get("--array")), remote_dir=where, note=note)
            run["input_structures"] = sorted({name for name in files if PurePosixPath(name).suffix.lower() in
                                              {".xyz", ".gjf", ".com", ".inp"}})
            self._event(run, "human", "保存工作副本", note or run_id, manifest_sha256=h)
            return self._view(run, True)

    def freeze_revision(self, run_id, note="", expected_hash=None):
        with locked(self.lock):
            run = self._load(run_id)
            self._editable(run)
            if expected_hash is not None and run["working_hash"] != expected_hash:
                raise WorkbenchError("工作副本已变更，需重新载入后保存。")
            self._snapshot(run, self._files(run), note)
            self._event(run, "human", "冻结版本", note or run["current_rev"],
                        revision=run["current_rev"], manifest_sha256=run["review_hash"])
            return self._view(run, True)

    def _snapshot(self, run, files, note):
        directory = self._dir(run["run_id"]) / "revisions"
        seq = max((int(p.name[4:]) for p in directory.glob("rev_*") if p.name[4:].isdigit()), default=0) + 1
        rid = f"rev_{seq:03d}"
        h = save_bundle(directory / rid, files)
        run.update(current_rev=rid, review_hash=h)
        if run["workflow_code"] == "REVISION_REQ":
            run["workflow_code"] = "NEEDS_INPUT" if run["questions"] else "PENDING_REVIEW"
        run["revisions"].append(dict(rev_id=rid, label=f"{rid}（{note}）" if note else rid,
                                     created_at=now(), manifest_sha256=h))

    def _quick_edit(self, run_id, revision, expected_hash, changes):
        run = self._load(run_id)
        self._editable(run)
        if (run["current_rev"] != revision or run["review_hash"] != expected_hash or
                run["working_hash"] != expected_hash):
            raise WorkbenchError("版本已变化，请重新打开。")
        files = self._files(run, revision)
        before = files[SCRIPT]
        try:
            lines, fields = quick_fields(before)
        except (ValueError, UnicodeError):
            lines, fields = [], {}
        values = {key: match[3] for key, (_, match) in fields.items()}
        if not fields or set(changes) - fields.keys():
            return run, files, dict(status="full_edit", fields=values, diff="")
        for key, value in changes.items():
            if not isinstance(value, str) or not re.fullmatch(QUICK_FIELDS[key], value, re.I):
                raise WorkbenchError(f"快捷编辑值无效：{key}")
            index, match = fields[key]
            lines[index] = match[1] + value + match[4]
        after = "".join(lines)
        files[SCRIPT] = after.encode()
        if changes:
            options(files[SCRIPT])
        rows = difflib.unified_diff(before.decode().splitlines(keepends=True), lines, fromfile=SCRIPT, tofile=SCRIPT)
        diff = "".join(row if row.endswith("\n") else row + "\n\\ No newline at end of file\n" for row in rows)
        return run, files, dict(status="ready", fields=values, diff=diff,
                                candidate_hash=sha(je(manifest(files))))

    def preview_edit(self, run_id, revision, expected_hash, changes=None):
        with locked(self.lock):
            return self._quick_edit(run_id, revision, expected_hash, changes or {})[2]

    def apply_edit(self, run_id, revision, expected_hash, changes, candidate_hash):
        with locked(self.lock):
            run, files, preview = self._quick_edit(run_id, revision, expected_hash, changes)
            if preview["status"] != "ready":
                return preview
            if preview["candidate_hash"] != candidate_hash:
                raise WorkbenchError("快捷修改与预览不一致，请重新审阅。")
            if candidate_hash == expected_hash:
                return dict(**preview, record=self._view(run, True))
            working = uuid.uuid4().hex
            save_bundle(self._dir(run_id) / "working" / working, files)
            run.update(working_ref=working, working_hash=candidate_hash)
            self._snapshot(run, files, "快捷编辑")
            self._event(run, "human", "快捷编辑", SCRIPT, revision=run["current_rev"],
                        manifest_sha256=candidate_hash, diff=preview["diff"])
            return dict(**preview, record=self._view(run, True))

    def _science_preview(self, run_id, revision, expected_hash, path, changes):
        run = self._load(run_id)
        self._editable(run)
        if (run["current_rev"] != revision or run["review_hash"] != expected_hash or
                run["working_hash"] != expected_hash):
            raise WorkbenchError("版本已变化，请重新打开。")
        if path is not None:
            path = relpath(path)
        if changes and path is None:
            raise WorkbenchError("请明确选择科学输入文件。")
        if changes and any(not isinstance(value, str) for value in changes.values()):
            raise WorkbenchError("科学参数须以文本传入。")
        result, files = scientific_preview(self._files(run, revision), run["stage"], path, changes)
        if result["status"] == "ready" and path is not None:
            result["candidate_hash"] = sha(je(manifest(files)))
        elif result["status"] == "full_edit":
            result["reason_key"] = "editor.unrecognized"
        return run, files, result

    def preview_science_edit(self, run_id, revision, expected_hash, path=None, changes=None):
        with locked(self.lock):
            return self._science_preview(run_id, revision, expected_hash, path, changes)[2]

    def apply_science_edit(self, run_id, revision, expected_hash, path, changes, candidate_hash):
        with locked(self.lock):
            run, files, preview = self._science_preview(run_id, revision, expected_hash, path, changes)
            if preview["status"] != "ready" or path is None:
                return preview
            if candidate_hash != preview["candidate_hash"]:
                raise WorkbenchError("科学参数修改与预览不一致，请重新审阅。")
            if candidate_hash != expected_hash:
                working = uuid.uuid4().hex
                save_bundle(self._dir(run_id) / "working" / working, files)
                run.update(working_ref=working, working_hash=candidate_hash, manual_review_required=True)
                for task in run["tasks"]:
                    if task["input_rel"] == path:
                        task["sha"] = sha(files[path])[:8]
                self._snapshot(run, files, "科学参数编辑")
                self._event(run, "human", "科学参数编辑", path, revision=run["current_rev"],
                            manifest_sha256=candidate_hash, diff=preview["diff"])
            return dict(**preview, record=self._view(run, True))

    def fork_run_as_draft(self, source_run_id, selected_task_ids=None):
        with locked(self.lock):
            src = self._load(source_run_id)
            if src["workflow_code"] in {"SUBMITTING", "SUBMIT_UNKNOWN"}:
                raise WorkbenchError("请先核对该轮提交结果。")
            files = self._files(src, src["submitted_rev"] or src["current_rev"])
            mapping = self._mapping(src)
            note = f"接手自 {source_run_id}"
            if selected_task_ids is not None:
                old = options(files[SCRIPT]).get("--array")
                ids = list(dict.fromkeys(str(v) for v in selected_task_ids))
                if not old or not ids or any(v not in mapping for v in ids):
                    raise WorkbenchError("请从已有明确输入映射的数组中选择子任务。")
                throttle = old.partition("%")[2]
                array = ",".join(ids) + (f"%{min(int(throttle), len(ids))}" if throttle else "")
                files = {p: content for p, content in files.items() if p not in
                         ({m["input_rel"] for m in mapping.values()} - {mapping[k]["input_rel"] for k in ids})}
                lines = files[SCRIPT].decode("utf-8-sig").splitlines()
                old_lines = set(directives(files[SCRIPT]))
                lines = [line for line in lines if not (line.lstrip() in old_lines and
                         re.match(r"^\s*#SBATCH\s+(?:--array[=\s]|-a[=\s\d])", line))]
                lines.insert(1, "#SBATCH --array=" + array)
                files[SCRIPT] = ("\n".join(lines) + "\n").encode()
                mapping = {k: mapping[k] for k in ids}
                note += f"（数组 {array}）"
            if src.get("input_origin") == "observed_at_adoption":
                note += "；原始文件采自手动作业登记时"
            run = self._create(files, src["stage"], note, "human", source_run_id, mapping=mapping)
            return self._view(run, True)

    @staticmethod
    def can_void_draft(run):
        return run["workflow_code"] in EDITABLE and not (run.get("slurm_job_id") or run.get("submitted_rev"))

    def void_draft(self, run_id):
        with locked(self.lock):
            run = self._load(run_id)
            if not self.can_void_draft(run):
                raise WorkbenchError("只能作废尚未提交的草稿。请先核对作业状态。")
            run.update(workflow_code="VOIDED", detail_summary="研究者作废了这份草稿。")
            self._event(run, "human", "作废草稿", run["detail_summary"],
                        revision=run["current_rev"], manifest_sha256=run["review_hash"])

    def batch_visibility(self, action, run_ids):
        if action not in {"trash", "archive", "restore"}:
            raise WorkbenchError("无法识别列表操作。")
        results = []
        for run_id in dict.fromkeys(run_ids):
            try:
                with locked(self.lock):
                    run = self._load(run_id)
                    visibility = run.get("visibility", "visible")
                    if action == "trash" and visibility == "visible" and self.can_void_draft(run) and run["source"] in AGENTS:
                        run.update(visibility="trashed", previous_workflow=run["workflow_code"], workflow_code="VOIDED")
                    elif (action == "archive" and visibility == "visible" and run["slurm_job_id"] and run["tasks"]
                          and all(t.get("slurm_state") in TERMINAL for t in run["tasks"])):
                        run["visibility"] = "archived"
                    elif action == "restore" and visibility in {"trashed", "archived"}:
                        if visibility == "trashed":
                            previous = run.pop("previous_workflow")
                            self._snapshot(run, self._files(run), "恢复草稿")
                            run["workflow_code"] = previous
                        run["visibility"] = "visible"
                    else:
                        raise WorkbenchError("此任务当前不能执行所选列表操作。")
                    label = {"trash": "移入回收站", "archive": "归档记录", "restore": "恢复到列表"}[action]
                    self._event(run, "human", label, run_id, visibility=run["visibility"], revision=run["current_rev"])
                    results.append(dict(run_id=run_id, record=self._view(run, False)))
            except (ValueError, OSError) as exc:
                results.append(dict(run_id=run_id, error=str(exc)))
        return results

    def return_for_revision(self, run_id, human_reply, *, expected=None):
        if not human_reply.strip():
            raise WorkbenchError("请填写给 Agent 的批示。")
        with locked(self.lock):
            run = self._load(run_id)
            self._editable(run)
            if expected is not None and (expected != (run["current_rev"], run["review_hash"])
                                         or run.get("visibility", "visible") != "visible"
                                         or run["working_hash"] != run["review_hash"]):
                raise WorkbenchError("退回的草稿版本已变化，请刷新后重试。")
            notice, fresh = self._notice(run, "revision_requested", human_reply.strip())
            if not fresh and run["workflow_code"] == "REVISION_REQ" and run["human_reply"] == human_reply:
                return self._view(run, True)
            run.update(human_reply=human_reply, workflow_code="REVISION_REQ")
            run["manual_review_required"] = True
            self._event(run, "human", "退回 Agent", human_reply, notification_id=notice["event_id"],
                        decision="returned", revision=run["current_rev"], manifest_sha256=run["review_hash"])
            return self._view(run, True)

    def _notice(self, run, kind, reason, logs=()):
        failed = kind == "calculation_failed"
        revision = run["submitted_rev"] if failed else run["current_rev"]
        revision_hash = next((r["manifest_sha256"] for r in run["revisions"] if r["rev_id"] == revision), None)
        if failed and run.get("input_origin") == "observed_at_adoption":
            revision, revision_hash = None, None
        event_id = sha(je([run["run_id"], kind, revision, revision_hash,
                          run.get("slurm_job_id") if failed else reason]))
        notices = run.setdefault("notifications", [])
        for item in notices:
            if item["event_id"] == event_id:
                if item["receipt"] is None:
                    item["reason"] = reason
                    known = {row["task_id"]: row for row in item["logs"]}
                    known.update((row["task_id"], row) for row in logs if row.get("log"))
                    item["logs"] = list(known.values())
                return item, False
        session = run.get("agent_session")
        delivery_key = "notice.channel_pending" if session else "notice.no_origin"
        notice = dict(event_id=event_id, kind=kind, run_id=run["run_id"], revision=revision, hash=revision_hash,
                      reason=reason, logs=list(logs), provider=session["provider"] if session else None,
                      status="pending" if session else "unavailable",
                      delivery_reason_key=delivery_key, delivery_reason=ui_locale()[delivery_key],
                      receipt=None, agent_ack=None, created_at=now(), destination=session)
        notices.append(notice)
        return notice, True

    def _observe_failure(self, run):
        calculation = calculation_view(run, TERMINAL)
        if calculation["status"] == "failed" and (run["source"] in AGENTS or run.get("agent_session")):
            failures = calculation["failures"]
            notice, _ = self._notice(run, "calculation_failed", calculation["reason"], failures)
            return notice["event_id"]
        return None

    def mark_verified(self, run_id, note):
        if not note.strip():
            raise WorkbenchError("请填写核查依据。")
        with locked(self.lock):
            run = self._load(run_id)
            if not run.get("slurm_job_id") or not all(t.get("slurm_state") in TERMINAL for t in run["tasks"]):
                raise WorkbenchError("请先刷新调度状态，确认所有子任务已结束。")
            run.update(verified_by_human=True, verification_state="已人工核查")
            self._event(run, "human", "人工核查", note)
            return self._view(run, True)

    def _grants(self, runs):
        result = []
        for path in sorted((self.root / "grants").glob("G*.json")):
            grant = read(path)
            used = sum(a["grant_id"] == grant["grant_id"] and a["outcome"] in ("reserved", "unknown", "accepted")
                       for run in runs for a in run["attempts"])
            result.append(dict(grant, remaining_submissions=max(0, grant["max_submissions"]-used)))
        return result

    @staticmethod
    def _active_grant(grant):
        return not grant.get("revoked") and datetime.fromisoformat(grant["expires_at"]) > datetime.now(timezone.utc)

    def manage_grants(self, action, payload=None):
        payload = payload or {}
        with locked(self.lock):
            grants = self._grants(self._runs())
            if action == "list":
                return grants
            if action == "revoke":
                old = next((g for g in grants if g["grant_id"] == payload["grant_id"]), None)
                if old is None:
                    raise WorkbenchError("找不到授权单。")
                old["revoked"] = now()
                write(self.root / "grants" / f"{old['grant_id']}.json", je(old))
                return old
            if action != "create":
                raise WorkbenchError("无法识别授权操作。")
            run_ids = list(dict.fromkeys(payload["run_ids"]))
            count, valid = int(payload["max_submissions"]), float(payload["valid_hours"])
            if not run_ids or not 0 < count <= len(run_ids) or not 0 < valid < float("inf"):
                raise WorkbenchError("请输入待授权轮次、提交次数和有效小时数。")
            scope, stages, caps = {}, set(), []
            for run_id in run_ids:
                run = self._load(run_id)
                self._editable(run)
                if run["questions"] or run["workflow_code"] == "REVISION_REQ" or run["working_hash"] != run["review_hash"]:
                    raise WorkbenchError(f"{run_id} 仍有待决事项、已退回或工作副本尚未冻结。")
                caps.append(grant_bounds(self._files(run, run["current_rev"])))
                scope[run_id] = dict(rev=run["current_rev"], hash=run["review_hash"])
                stages.add(run["stage"])
            if payload.get("expected_scope") != scope:
                raise WorkbenchError("实际授权版本与确认版本不一致。")
            limits = {k: max(r[k] for r in caps) for k in caps[0]}
            gid = "G" + uuid.uuid4().hex[:10]
            grant = dict(grant_id=gid, label=payload.get("label") or "已审阅批次", allowed_stages=sorted(stages),
                         method_fingerprint=sha(je(scope)), scope=scope, max_submissions=count,
                         expires_at=(datetime.now(timezone.utc)+timedelta(hours=valid)).isoformat(), **limits)
            write(self.root / "grants" / f"{gid}.json", je(grant))
            for run_id in run_ids:
                self._event(self._load(run_id), "human", "批准批次范围", gid, approved=scope[run_id])
            return dict(grant, remaining_submissions=count)

    def _check_grant(self, run, gid, files):
        grant = next((g for g in self._grants(self._runs()) if g["grant_id"] == gid), None)
        if not grant or not self._active_grant(grant) or not grant["remaining_submissions"]:
            raise WorkbenchError("授权已撤销、过期、用尽或不存在。")
        if run["questions"] or grant["scope"].get(run["run_id"]) != dict(rev=run["current_rev"], hash=run["review_hash"]):
            raise WorkbenchError("本轮存在待决问题或版本超出授权范围。")
        if run["parent_run"] and not self._load(run["parent_run"]).get("verified_by_human"):
            raise WorkbenchError("父轮次的结果尚未人工核查。")
        if any(v > grant[k] for k, v in grant_bounds(files).items()):
            raise WorkbenchError("本轮资源超过批次授权上限。")

    def _read_policy(self):
        path = self.root / "auto_policy.json"
        return read(path) if path.is_file() else dict(status="disabled")

    def _policy_view(self, runs):
        policy = self._read_policy()
        if policy["status"] in {"disabled", "revoked"}:
            return policy
        used = sum(a.get("policy_id") == policy["policy_id"] and a["outcome"] in {"reserved", "unknown", "accepted"}
                   for run in runs for a in run["attempts"])
        remaining = max(0, policy["max_submissions"] - used)
        if datetime.fromisoformat(policy["expires_at"]) <= datetime.now(timezone.utc):
            policy["status"] = "expired"
        policy["remaining_submissions"] = remaining
        return policy

    def auto_policy(self, action="view", payload=None):
        """Researcher-controlled policy. Agent CLI only reads or uses it."""
        with locked(self.lock):
            policy = self._policy_view(self._runs())
            if action == "view":
                return policy
            if action == "enable":
                data = payload or {}
                if "rules" in data:
                    raise WorkbenchError("多模板授权仅在离线演示版可用。")
                if policy["status"] not in {"disabled", "revoked", "expired"}:
                    raise WorkbenchError("已有自动提交授权，请先撤销再设置新范围。")
                rule = self._compile_auto_rule(data)
                count, hours = data["max_submissions"], data["valid_hours"]
                if (type(count) != int or count < 1 or type(hours) not in {int, float} or
                        not 0 < hours < float("inf")):
                    raise WorkbenchError("请指定正的提交次数和授权期限。")
                policy = dict(rule, status="enabled", policy_id="A" + uuid.uuid4().hex[:12],
                              max_submissions=count, pause_epoch=0,
                              expires_at=(datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat())
                self._event(self._load(rule["template_run_id"]), "human", "批准自动提交模板", policy["policy_id"],
                            revision=rule["revision"], manifest_sha256=rule["hash"],
                            coordinate_paths=rule["coordinate_paths"])
            else:
                transitions = {"pause": ("enabled", "paused"), "resume": ("paused", "enabled"),
                               "revoke": (policy["status"], "revoked")}
                if (action not in transitions or policy["status"] in {"disabled", "revoked"} or
                        policy["status"] != transitions[action][0]):
                    raise WorkbenchError("自动提交授权当前不能执行此操作。")
                policy["status"] = transitions[action][1]
                if action == "pause":
                    policy["pause_epoch"] += 1
            policy.pop("remaining_submissions", None)
            policy["events"] = [*policy.get("events", []), dict(at=now(), action=action, policy_id=policy["policy_id"])]
            write(self.root / "auto_policy.json", je(policy))
            return self._policy_view(self._runs())

    def _compile_auto_rule(self, data):
        run = self._load(data["template_run_id"])
        if (run["current_rev"] != data["revision"] or run["review_hash"] != data["hash"] or
                run["working_hash"] != data["hash"] or run.get("visibility", "visible") != "visible" or
                run["questions"] or run["workflow_code"] not in EDITABLE - {"REVISION_REQ"}):
            raise WorkbenchError("模板与当前冻结并可审阅的版本不一致。")
        files = self._files(run, data["revision"])
        if sha(je(manifest(files))) != data["hash"]:
            raise WorkbenchError("模板快照校验失败。")
        paths = sorted({relpath(path) for path in data.get("coordinate_paths", [])})
        if any(not name.startswith("inputs/") or not name.lower().endswith(".xyz") or
               name not in files or not xyz_coordinates(files[name]) for name in paths):
            raise WorkbenchError("可变输入须为模板中注释行为空的纯坐标 XYZ 文件。")
        stages = sorted(set(data["stages"]))
        partitions = sorted(set(data["partitions"]))
        if (not stages or set(stages) - ({*STAGE_PROGRAM, "Other"}) or run["stage"] not in stages or
                not partitions or any(not re.fullmatch(r"[A-Za-z0-9_.-]+", p) for p in partitions)):
            raise WorkbenchError("请指定有效的授权阶段和 Slurm 分区。")
        bounds = grant_bounds(files)
        caps = data["limits"]
        if (caps.keys() != bounds.keys() or any(type(v) not in {int, float} or not 0 < v < float("inf")
                                               for v in caps.values()) or
                any(type(caps[key]) != int for key in {"max_array_tasks", "max_cpus_per_task"})):
            raise WorkbenchError("请指定有效的核数、内存、时限和数组上限。")
        rule = dict(template_run_id=run["run_id"], revision=data["revision"], hash=data["hash"],
                    stages=stages, partitions=partitions, limits=dict(caps), coordinate_paths=paths,
                    template={name: sha(content) for name, content in files.items()})
        self._check_policy_files(rule, run, files)
        return rule

    def _select_auto_rule(self, policy, run, files):
        if "rules" in policy:
            raise WorkbenchError("多模板授权仅在离线演示版可用。")
        self._check_policy_files(policy, run, files)
        return None

    def _auto_policy_current(self, policy, policy_id, epoch, selected_rule):
        return (policy.get("policy_id") == policy_id and policy["status"] == "enabled" and
                policy["pause_epoch"] == epoch)

    @staticmethod
    def _check_policy_files(policy, run, files):
        if run["stage"] not in policy["stages"]:
            raise WorkbenchError("阶段超出自动提交授权范围。")
        if files.keys() != policy["template"].keys():
            raise WorkbenchError("作业文件清单与可信模板不一致。")
        for name, data in files.items():
            if name in policy["coordinate_paths"] and xyz_coordinates(data):
                continue
            if name in policy["coordinate_paths"] or sha(data) != policy["template"][name]:
                raise WorkbenchError(f"文件超出可信模板授权范围：{name}")
        # An exact, explicitly approved script supplies the only executable body.
        rows = directives(files[SCRIPT])
        parsed = options(files[SCRIPT])
        if (len(rows) != len(parsed) or any(not re.fullmatch(r"#SBATCH --[a-z-]+=[A-Za-z0-9_./%,:-]+", r) for r in rows)
                or parsed.get("--partition") not in policy["partitions"]):
            raise WorkbenchError("自动提交需要无歧义的长格式资源参数及明确授权的 Slurm 分区。")
        if any(value > policy["limits"][key] for key, value in grant_bounds(files).items()):
            raise WorkbenchError("本轮资源超过自动提交授权上限。")

    def batch_approve(self, items):
        results = []
        for item in items:
            run_id = item["run_id"]
            try:
                record = self.approve_and_submit(run_id, item["revision"], item["hash"])
                results.append(dict(run_id=run_id, record=record))
            except (OSError, ValueError, RemoteError) as exc:
                results.append(dict(run_id=run_id, error=str(exc)))
        return results

    def submit_auto(self, run_id, revision, expected_hash, actor="agent"):
        return self.approve_and_submit(run_id, revision, expected_hash, actor=actor, automatic=True)

    def _submission_preflight(self):
        pass

    def approve_and_submit(self, run_id, expected_rev, expected_hash, human_reply="", *,
                           grant_id=None, actor="human", accept_current=False, automatic=False, batch_check=None):
        with locked(self._dir(run_id) / ".submit.lock", wait=0):
            with locked(self.lock):
                run = self._load(run_id)
                self._editable(run)
                if run["workflow_code"] == "REVISION_REQ":
                    raise WorkbenchError("这轮已退回，请先提交修订草稿。")
                if (not expected_rev or run["current_rev"] != expected_rev or
                        run["review_hash"] != expected_hash or run["working_hash"] != expected_hash):
                    raise WorkbenchError("审批版本与当前工作副本不一致，请先冻结并重新审阅。")
                files = self._files(run, expected_rev)
                if sha(je(manifest(files))) != expected_hash:
                    raise WorkbenchError("批准的快照校验失败。")
                options(files[SCRIPT])
                approval_group = batch_check(run, files) if batch_check else None
                policy_id = None
                pause_epoch = None
                selected_rule = None
                if run.get("manual_review_required") and (automatic or grant_id):
                    raise WorkbenchError("该草稿须由研究者审阅后提交。")
                if automatic:
                    policy = self._policy_view(self._runs())
                    if actor not in AGENTS or run["source"] not in AGENTS or run["questions"]:
                        raise WorkbenchError("此轮有待人工确认事项。")
                    if policy["status"] != "enabled":
                        reasons = {"disabled": "尚未启用自动授权", "paused": "批次已暂停",
                                   "expired": "批次已到期", "revoked": "批次已撤销"}
                        raise WorkbenchError(reasons[policy["status"]] + "，请人工审批。")
                    if not policy["remaining_submissions"]:
                        raise WorkbenchError("批次额度已用尽，请人工审批。")
                    if run["parent_run"] and not self._load(run["parent_run"]).get("verified_by_human"):
                        raise WorkbenchError("父轮次的结果尚未人工核查。")
                    selected_rule = self._select_auto_rule(policy, run, files)
                    policy_id = policy["policy_id"]
                    pause_epoch = policy["pause_epoch"]
                elif grant_id:
                    self._check_grant(run, grant_id, files)
                elif actor != "human" or (run["questions"] and not accept_current):
                    raise WorkbenchError("请选择已授权批次，或由研究者确认采用当前版本。")
                if run["questions"] and human_reply.strip():
                    raise WorkbenchError("请先把批示落实到输入，再审阅新版本。")
                self._submission_preflight()
                token = uuid.uuid4().hex
                where = remote_path(f"{run['remote_dir']}-{token[:10]}")
                if not where.startswith(self.remote_root + "/"):
                    raise WorkbenchError("作业目录超出当前课题。")
                attempt = dict(token=token, grant_id=grant_id, policy_id=policy_id, outcome="reserved", remote_dir=where,
                               revision=expected_rev, started_at=now(), phase="staging")
                if selected_rule:
                    attempt["policy_rule_id"] = selected_rule["rule_id"]
                if approval_group:
                    attempt["approval_group"] = approval_group
                attempt["decision"] = "batch" if approval_group else "auto" if policy_id or grant_id else "manual"
                run["attempts"].append(attempt)
                source = f"自动授权 {policy_id}" if policy_id else f"批次授权 {grant_id}" if grant_id else "人工确认"
                run.update(workflow_code="SUBMITTING", submit_token=token, submitted_rev=expected_rev, submitted_dir=where,
                           grant=source,
                           detail_summary="已记录提交意图，正在准备远端文件。")
                self._event(run, actor, "记录提交意图", where, revision=expected_rev, manifest_sha256=expected_hash,
                            token=token, grant_id=grant_id, policy_id=policy_id,
                            **({"policy_rule_id": selected_rule["rule_id"]} if selected_rule else {}))
            try:
                seal = self.transport.stage(where, files, directives(files[SCRIPT]))
            except (OSError, ValueError, RemoteError) as exc:
                return self._rejected(run_id, f"上传／准备未通过：{exc}", actor)
            with locked(self.lock):
                run = self._load(run_id)
                grant = next((g for g in self._grants([]) if g["grant_id"] == grant_id), None) if grant_id else None
                eligible = not grant_id or (grant and self._active_grant(grant))
                if policy_id:
                    policy = self._policy_view([])
                    eligible = self._auto_policy_current(policy, policy_id, pause_epoch, selected_rule)
                if eligible:
                    run["attempts"][-1]["phase"] = "requesting"
                    self._event(run, actor, "上传完成，等待校验后提交", where, files=manifest(files), upload_seal=seal)
            if not eligible:
                return self._rejected(run_id, "提交授权在准备期间已暂停、撤销或到期。", actor)
            try:
                receipt = self.transport.submit(where, token, seal)
                job_number(receipt)
            except Rejected as exc:
                return self._rejected(run_id, str(exc), actor)
            except (OSError, ValueError, RemoteError) as exc:
                with locked(self.lock):
                    run = self._load(run_id)
                    run["attempts"][-1]["outcome"] = "unknown"
                    run.update(workflow_code="SUBMIT_UNKNOWN", scheduler_state="等待对账",
                               detail_summary=f"提交结果待确认：{exc}")
                    self._event(run, actor, "提交回执待确认", run["detail_summary"], token=token)
                    return self._view(run, True)
            return self._accept(run_id, receipt, actor, "调度器回执")

    def _rejected(self, run_id, reason, actor):
        with locked(self.lock):
            run = self._load(run_id)
            run["attempts"][-1]["outcome"] = "not_submitted"
            run.update(workflow_code="SUBMIT_FAILED", scheduler_state="未提交", submitted_rev=None, detail_summary=reason)
            self._event(run, actor, "提交前拒绝", reason)
            return self._view(run, True)

    def _accept(self, run_id, receipt, actor, why):
        jid = job_number(receipt)
        with locked(self.lock):
            run = self._load(run_id)
            run["attempts"][-1].update(outcome="accepted", receipt=receipt)
            run.update(workflow_code="QUEUED", scheduler_state="Slurm 已接收", slurm_job_id=jid,
                       job_id_raw=receipt, remote_dir=run["submitted_dir"], detail_summary=f"{why}：{receipt}")
            self._event(run, actor, why, receipt, token=run["submit_token"], job_id=receipt)
            return self._view(run, True)

    def reconcile_submit(self, run_id):
        with locked(self._dir(run_id) / ".submit.lock", wait=0):
            with locked(self.lock):
                run = self._load(run_id)
                if run["workflow_code"] not in {"SUBMITTING", "SUBMIT_UNKNOWN"}:
                    return self._view(run, True)
                attempt = run["attempts"][-1]
                if attempt.get("phase") == "staging":
                    attempt["outcome"] = "not_submitted"
                    run.update(workflow_code="SUBMIT_FAILED", scheduler_state="未提交", submitted_rev=None,
                               detail_summary="本地进程在上传阶段退出，尚未进入提交阶段。")
                    self._event(run, "workbench", "恢复中断的准备步骤", run["detail_summary"])
                    return self._view(run, True)
                attempt["outcome"] = "unknown"
                run.update(workflow_code="SUBMIT_UNKNOWN", scheduler_state="等待对账")
                self._persist(run)
            try:
                found = self.transport.reconcile(attempt["remote_dir"], attempt["token"], attempt["started_at"])
                by_id = {job_number(raw): raw for raw in sorted(found, key=len)}
            except (OSError, ValueError, RemoteError) as exc:
                by_id = {}
                info = f"对账暂未确认：{exc}"
            else:
                info = ("发现多个相符作业，待人工核对。" if len(by_id) > 1
                        else "暂未找到明确回执，继续保留待确认。")
            if len(by_id) == 1:
                return self._accept(run_id, next(iter(by_id.values())), "workbench", "断线对账")
            with locked(self.lock):
                run = self._load(run_id)
                run["detail_summary"] = info
                self._event(run, "workbench", "提交仍待确认", info, candidates=sorted(by_id))
                return self._view(run, True)

    def _connection(self, offline):
        path = self.root / "connection.json"
        prior = read(path) if path.is_file() else {}
        write(path, je(dict(is_offline=offline, last_synced_at=prior.get("last_synced_at") if offline else now())))

    def test_connection(self):
        try:
            result = self.transport.test_connection()
        except RemoteError:
            with locked(self.lock):
                self._connection(True)
            raise
        with locked(self.lock):
            self._connection(False)
        return result

    def refresh_status(self, run_ids=None):
        with locked(self.lock):
            tracking = [r for r in self._runs() if r["slurm_job_id"] and r["workflow_code"] in ACTIVE
                        and (run_ids is None or r["run_id"] in run_ids)]
        if not tracking:
            self.test_connection()
            return self.load_project()
        try:
            statuses = self.transport.status(sorted({r["slurm_job_id"] for r in tracking}))
        except RemoteError:
            with locked(self.lock):
                self._connection(True)
            return self.load_project()
        with locked(self.lock):
            self._connection(False)
            for prior in tracking:
                run = self._load(prior["run_id"])
                jid = run["slurm_job_id"]
                if jid != prior["slurm_job_id"] or run["workflow_code"] not in ACTIVE:
                    continue
                tasks = run["tasks"]
                old = [(t.get("slurm_state"), t["scheduler"]) for t in tasks]
                for task in tasks:
                    row = statuses.get(f"{jid}_{task['task_id']}" if run["is_array"] else jid)
                    if row:
                        task["slurm_state"] = row["state"]
                        task["scheduler"] = row["state"] + (f" ({row['exit']})" if row.get("exit") else "")
                        if row["state"] in TERMINAL - {"COMPLETED"}:
                            task["default_retry"] = task["retry"] = bool(task["input_rel"])
                states = [t.get("slurm_state", "") for t in tasks]
                if not any(states):
                    continue
                finished = sum(s in TERMINAL for s in states)
                errors = sum(s in TERMINAL - {"COMPLETED"} for s in states)
                running = sum(s in {"RUNNING", "COMPLETING", "CONFIGURING"} for s in states)
                program_errors = any(t.get("program_failed") for t in tasks)
                summary = f"{finished}/{len(tasks)} 结束 · {running} 运行 · {errors} 调度异常"
                workflow = run["workflow_code"]
                if finished == len(tasks):
                    workflow = "PARTIAL_FAIL" if errors or program_errors else "ARCHIVED"
                elif workflow != "CANCEL_REQUESTED":
                    workflow = "PARTIAL_FAIL" if errors or program_errors else "RUNNING" if running else "QUEUED"
                new = [(t.get("slurm_state"), t["scheduler"]) for t in tasks]
                if (old, run["scheduler_state"], run["workflow_code"]) != (new, summary, workflow):
                    run.update(workflow_code=workflow, scheduler_state=summary)
                    notification_id = self._observe_failure(run)
                    self._event(run, "workbench", "调度状态更新", summary, job_id=jid,
                                **({"notification_id": notification_id} if notification_id else {}))
        return self.load_project()

    @staticmethod
    def _task_log_candidates(run, task):
        input_path = task["input_rel"]
        stem = PurePosixPath(input_path).with_suffix("").as_posix() if input_path else ""
        jid = run["slurm_job_id"]
        default = f"slurm-{jid}_{task['task_id']}.out" if run["is_array"] else f"slurm-{jid}.out"
        return list(dict.fromkeys(n for n in (task["output_rel"], stem + ".log" if stem else "",
                                             stem + ".out" if stem else "", default) if n))

    def _log_requests(self, run_id, lines, task_id=None):
        if not 1 <= lines <= 2000:
            raise WorkbenchError("日志行数无效。")
        with locked(self.lock):
            run = self._load(run_id)
            selected = [t for t in run["tasks"] if task_id is None or t["task_id"] == task_id]
            if not run["slurm_job_id"] or not selected:
                raise WorkbenchError("此轮次或子任务尚无可核查的作业。")
            return (run["slurm_job_id"], run["submitted_dir"],
                    {t["task_id"]: self._task_log_candidates(run, t) for t in selected})

    def _store_log_tails(self, run_id, job_id, requested, found, lines):
        with locked(self.lock):
            run = self._load(run_id)
            if run["slurm_job_id"] != job_id:
                raise WorkbenchError("本轮作业号已变化，请重新打开。")
            by_id = {t["task_id"]: t for t in run["tasks"]}
            evidence = {}
            for key, (name, log) in found.items():
                if key not in by_id or name not in requested.get(key, ()):
                    continue
                write(self._dir(run_id) / "logs" / f"{key}.txt", log.encode())
                task = by_id[key]
                task["log_evidence"] = dict(job_id=job_id, path=name, sha256=sha(log.encode()))
                program, verification, failed = program_evidence(run["stage"], log)
                if program:
                    task.update(program=program, program_failed=failed)
                    if failed:
                        run["workflow_code"] = "PARTIAL_FAIL"
                        task["retry"] = task["default_retry"] = bool(task["input_rel"])
                        task["failure_reason_key"] = log_failure_reason(log)
                if verification:
                    task["verification"] = verification
                    if not run.get("verified_by_human"):
                        run["verification_state"] = verification if len(by_id) == 1 else "已有部分频率证据，待核查"
                evidence[key] = name
            read = [t for t in by_id.values() if t["program"] != "未运行"]
            if read:
                run["program_state"] = read[0]["program"] if len(by_id) == 1 else f"已核对 {len(read)}/{len(by_id)} 项程序日志"
            label = f"读取 {len(evidence)}/{len(requested)} 项日志"
            notice = self._observe_failure(run)
            notification = {"notification_id": notice} if notice else {}
            if len(requested) == 1 and evidence:
                task, name = next(iter(evidence.items()))
                self._event(run, "workbench", "核对远端日志", name, job_id=job_id, task_id=task, lines=lines, **notification)
            else:
                self._event(run, "workbench", "刷新本轮日志", label, job_id=job_id, files=evidence, lines=lines, **notification)
            return dict(found=len(evidence), requested=len(requested), missing=list(requested.keys() - evidence.keys()))

    def fetch_log_tail(self, run_id, task_id, lines=80):
        key, number = str(task_id), int(lines)
        if not re.fullmatch(r"\d+", key):
            raise WorkbenchError("子任务编号无效。")
        jid, directory, candidates = self._log_requests(run_id, number, key)
        name, log = self.transport.tail(directory, candidates[key], number)
        self._store_log_tails(run_id, jid, candidates, {key: (name, log)}, number)
        return log

    def fetch_run_logs(self, run_id, lines=80):
        number = int(lines)
        jid, directory, candidates = self._log_requests(run_id, number)
        logs = self.transport.log_tails(directory, candidates, number)
        return self._store_log_tails(run_id, jid, candidates, logs, number)

    def cancel_job(self, run_id, task_ids=None):
        with locked(self._dir(run_id) / ".submit.lock", wait=0):
            with locked(self.lock):
                run = self._load(run_id)
                if not run["slurm_job_id"] or run["workflow_code"] not in ACTIVE or all(
                        t.get("slurm_state") in TERMINAL for t in run["tasks"]):
                    raise WorkbenchError("此轮没有可取消的活跃作业。")
                ids = list(dict.fromkeys(str(i) for i in (task_ids or [])))
                if any(i not in {t["task_id"] for t in run["tasks"]} for i in ids):
                    raise WorkbenchError("取消请求包含不属于此轮的子任务。")
                jid = run["slurm_job_id"]
                self._event(run, "human", "请求取消", jid, task_ids=ids)
            self.transport.cancel(jid, ids)
            with locked(self.lock):
                run = self._load(run_id)
                run["workflow_code"] = "CANCEL_REQUESTED"
                self._event(run, "human", "调度器已收到取消请求", jid, task_ids=ids)
                return self._view(run, True)

    def _receive(self, where, entries):
        with tempfile.TemporaryDirectory(prefix="hpcwb-") as name:
            folder = Path(name)
            self.transport.download(where, entries, folder)
            files = {}
            for filename, meta in entries.items():
                path = folder / relpath(filename)
                files[filename] = path.read_bytes()
                if len(files[filename]) != meta["bytes"] or sha(files[filename]) != meta["sha256"]:
                    raise RemoteError(f"文件在传输期间变化：{filename}")
            return files

    def download_results(self, run_id, include_large=False, include_binary=False):
        with locked(self._dir(run_id) / ".download.lock", wait=0):
            with locked(self.lock):
                run = self._load(run_id)
                if not run["slurm_job_id"]:
                    raise WorkbenchError("此轮没有可定位的远端作业。")
                where = run["submitted_dir"]
            entries, skipped = self.transport.inventory(where, include_large=include_large, include_binary=include_binary, results=True)
            if not entries:
                return dict(downloaded=0, skipped=skipped, folder=None)
            # Stage and verify all files before publishing an independent result snapshot.
            snapshot = self._dir(run_id) / "results" / ("download-" + uuid.uuid4().hex[:12])
            with tempfile.TemporaryDirectory(prefix="hpcwb-download-") as tmp:
                folder = Path(tmp)
                self.transport.download(where, entries, folder)
                for name, meta in entries.items():
                    path = folder / relpath(name)
                    with path.open("rb") as stream:

                        actual = hashlib.file_digest(stream, "sha256").hexdigest() if hasattr(hashlib, "file_digest") else sha(stream.read())
                    if actual != meta["sha256"] or path.stat().st_size != meta["bytes"]:
                        raise RemoteError(f"结果文件在下载期间变化：{name}")
                snapshot.mkdir(parents=True)
                for name in entries:
                    target = snapshot / "files" / name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    import shutil
                    shutil.copyfile(folder / name, target)
                result_manifest = je(dict(files=entries, skipped=skipped, time=now()))
                write(snapshot / "result_manifest.json", result_manifest)
            with locked(self.lock):
                run = self._load(run_id)
                self._event(run, "workbench", "下载并核验结果", f"{len(entries)} 项；保存于 {snapshot.name}",
                            result_snapshot=snapshot.name, result_manifest_sha256=sha(result_manifest), skipped=skipped)
            return dict(downloaded=len(entries), skipped=skipped, folder=str(snapshot), snapshot=snapshot.name)

    def advance_stage(self, parent_run_id, step_id, stage, files, artifacts, *, snapshot,
                      mapping=None, actor="agent", steps=None, agent_session=None):
        """Create one next-stage draft from local, verified results of a successful parent."""
        if (not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", step_id) or not artifacts or
                not re.fullmatch(r"download-[0-9a-f]{12}", snapshot)):
            raise WorkbenchError("请指定阶段标识、产物映射与结果快照编号。")
        incoming = validate_files(files)
        inputs = {relpath(target): relpath(name) for target, name in artifacts.items()}
        if any(not target.startswith("inputs/") or target in incoming for target in inputs):
            raise WorkbenchError("产物须映射到新一轮的独立 inputs/ 路径。")
        session = self._agent_session(actor, agent_session)
        requested_flow = declared_flow(steps, step_id, stage) if steps is not None else None
        request_hash = sha(je(dict(stage=stage, files=manifest(incoming), artifacts=inputs,
                                   snapshot=snapshot, mapping=mapping or {},
                                   **({"steps": requested_flow} if requested_flow else {}))))
        with locked(self.lock):
            parent = self._load(parent_run_id)
            for child in self._runs():
                handoff = child.get("handoff", {})
                if child["parent_run"] == parent_run_id and handoff.get("step_id") == step_id:
                    if handoff["request_hash"] != request_hash:
                        raise WorkbenchError("此接续标识已有不同的草稿，请使用新标识。")
                    return dict(status="draft", record=self._view(child, True), evidence=handoff)
            evidence = dict(step_id=step_id, request_hash=request_hash, parent_run_id=parent_run_id,
                            parent_job_id=parent["slurm_job_id"], snapshot=snapshot, tasks=[])
            def blocked(reason_key, artifact=None):
                reason = ui_locale()[reason_key]
                if artifact:
                    reason += f"：{artifact}"
                return dict(status="blocked", reason=reason, reason_key=reason_key, artifact=artifact, evidence=evidence)

            folder = self._dir(parent_run_id)
            expected = STAGE_PROGRAM.get(parent["stage"], "") + " 正常结束"
            for task in parent["tasks"]:
                identifier = task["task_id"]
                log = folder / "logs" / f"{identifier}.txt"
                observed = task.get("log_evidence", {})
                current = log.read_bytes() if log.is_file() else b""
                program, _, failed = program_evidence(parent["stage"], current.decode("utf-8", errors="replace"))
                log_ok = (observed.get("job_id") == parent["slurm_job_id"] and observed.get("sha256") == sha(current)
                          and program == expected and not failed)
                evidence["tasks"].append(dict(task_id=identifier, scheduler=task["scheduler"],
                                              program=program or task["program"], log=observed,
                                              successful=log_ok and task["scheduler"] == "COMPLETED (0:0)"))
            if (not parent["slurm_job_id"] or not evidence["tasks"] or
                    not all(row["successful"] for row in evidence["tasks"])):
                return blocked("flow.reason.upstream_failed")
            flow = None
            if requested_flow:
                flow = dict(step_id=step_id, steps=requested_flow)
            elif parent.get("flow"):
                previous_flow = parent["flow"]
                current_index = next(i for i, row in enumerate(previous_flow["steps"]) if row["id"] == previous_flow["step_id"])
                tail = previous_flow["steps"][current_index + 1:]
                if not tail or (tail[0]["id"], tail[0]["program"]) != (step_id, stage):
                    return blocked("flow.reason.step_order")
                flow = {**previous_flow, "step_id": step_id}
                creator = parent.get("agent_session")
                if creator and creator != session:
                    raise WorkbenchError("请由声明流程的原 Agent 会话推进。")
            anchor = next((event.get("result_manifest_sha256") for event in reversed(parent["events"])
                           if event.get("result_snapshot") == snapshot), None)
            if not anchor:
                return blocked("flow.reason.snapshot")
            result = folder / "results" / snapshot
            result_files = (result / "files").resolve()
            if not result_files.is_relative_to(folder.resolve()):
                raise WorkbenchError("上游快照路径超出任务目录。")
            try:
                result_manifest = (result / "result_manifest.json").read_bytes()
            except FileNotFoundError:
                return blocked("flow.reason.snapshot")
            if sha(result_manifest) != anchor:
                return blocked("flow.reason.snapshot")
            recorded = json.loads(result_manifest)["files"]
            evidence["artifacts"] = {}
            for target, name in inputs.items():
                path = result_files / name
                if (name not in recorded or not path.resolve().is_relative_to(result_files) or not path.is_file()):
                    return blocked("flow.reason.artifact_missing", name)
                content = path.read_bytes()
                if not content or sha(content) != recorded[name]["sha256"] or len(content) != recorded[name]["bytes"]:
                    return blocked("flow.reason.artifact_hash", name)
                incoming[target] = content
                evidence["artifacts"][target] = dict(source=name, sha256=sha(content))
            record = self._create(incoming, stage, f"接续自 {parent_run_id} · {step_id}", actor,
                                  parent_run_id, mapping=mapping, handoff=evidence, flow=flow, agent_session=session)
            return dict(status="draft", record=self._view(record, True), evidence=evidence)

    def import_remote(self, remote_dir, stage, script_name="submit.slurm", note="", actor="agent", parent=None, questions=(), mapping=None):
        where, script_name = remote_path(remote_dir), relpath(script_name)
        entries, _ = self.transport.inventory(where, results=False)
        if script_name not in entries:
            raise WorkbenchError("远端清单未找到提交脚本，请核对文件名。")
        files = self._receive(where, entries)
        files[SCRIPT] = files.pop(script_name)
        with locked(self.lock):
            run = self._create(files, stage, note, actor, parent, questions, mapping)
            run["input_origin"] = "remote_review"
            self._event(run, actor, "导入远端生成输入", where, files=entries)
            return self._view(run, True)

    def adopt_remote_job(self, job_id, remote_dir, script_name="submit.slurm", note="", stage="Other"):
        jid, where, script_name = job_number(job_id), remote_path(remote_dir), relpath(script_name)
        observed = self.transport.status([jid]).get(jid)
        if not observed or observed.get("workdir") != where:
            raise WorkbenchError("Slurm 尚未确认作业号和工作目录的对应关系。")
        entries, _ = self.transport.inventory(where, results=False)
        if script_name not in entries:
            raise WorkbenchError("请指定登记时实际可读的远端脚本。")
        files = self._receive(where, entries)
        files[SCRIPT] = files.pop(script_name)
        with locked(self.lock):
            if any(r["slurm_job_id"] == jid for r in self._runs()):
                raise WorkbenchError("这笔 Slurm 作业已经登记。")
            run = self._create(files, stage, note, "human")
            run.update(source="Bitvise 登记", workflow_code="QUEUED", slurm_job_id=jid, job_id_raw=str(job_id),
                       remote_dir=where, submitted_dir=where, submitted_rev=run["current_rev"],
                       input_origin="observed_at_adoption", scheduler_state=observed["state"],
                       detail_summary="快照采自登记时的远端文件，提交时使用的版本尚未核实。")
            self._event(run, "human", "手动登记作业", run["detail_summary"], job_id=jid, remote_dir=where)
            return self._view(run, True)


def program_evidence(stage, log):
    stage = STAGE_PROGRAM.get(stage, stage)
    if "HPCWB_INPUT_VERIFICATION_FAILED" in log:
        return "作业启动时输入校验失败", "", True
    if stage == "Gaussian":
        endings = list(re.finditer(r"(?im)^.*(?:Normal termination of Gaussian|Error termination).*$", log))
        if not endings:
            return "", "", False
        failed = "error termination" in endings[-1][0].lower()
        if failed:
            scf = "（SCF 未收敛）" if "convergence failure" in log.lower() else ""
            return "Gaussian 异常结束" + scf, "", True
        frequencies = [float(x.replace("D", "E")) for row in re.findall(r"(?m)^\s*Frequencies\s+--\s*(.*)$", log)
                       for x in row.split() if re.fullmatch(r"[-+]?\d+(?:\.\d+)?(?:[EeD][-+]?\d+)?", x)]
        conclusion = ""
        if frequencies:
            count = sum(x < 0 for x in frequencies)
            conclusion = f"所读日志中有 {count} 个负频率，待核查振动模式和计算目标"
        return "Gaussian 正常结束", conclusion, False
    for keyword, ok, bad in (
        ("ORCA", "ORCA TERMINATED NORMALLY", "ORCA FINISHED BY ERROR TERMINATION"),
        ("CREST", "CREST TERMINATED NORMALLY", "CREST TERMINATED ABNORMALLY"),
    ):
        if stage == keyword:
            if bad in log.upper():
                return f"{stage} 异常结束", "", True
            if ok in log.upper():
                return f"{stage} 正常结束", "", False
    return "", "", False
