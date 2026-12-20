"""Windows desktop entry point with a native window and per-window loopback service."""
import argparse
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
from types import SimpleNamespace
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from hpc_core import SCRIPT, TERMINAL, WorkbenchError, grant_bounds, je, locked, manifest, sha, text_files
from hpc_batch import eligible, group_pending, history
from hpc_desktop_status import UNCONFIRMED, history_row, local_overview, pending_rows
from hpc_desktop_queue import JOB, QueueView, read_registered_history
from hpc_slurm import BitviseSlurm, RemoteError, remote_path
from hpc_trial_integration import TrialService, fields, matching, require, review, run_id
from hpc_trial_policy import DesktopSubmissionWorkbench, PolicyReviewRequired
from hpc_trial_readonly import ReadOnlyTrialService

HERE = Path(__file__).resolve().parent
STATIC = {"index.html", "app.js", "styles.css", "locales/zh-CN.json", "locales/en.json"}
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'")


def handler(view, port, token, directory, registry=None):
    host = f"127.0.0.1:{port}"
    prefix = f"/{token}/"

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def setup(self):
            super().setup()
            self.connection.settimeout(10)

        def send_content(self, status, body, mime):
            try:
                self.send_response(status)
                self.send_header("Content-Type", mime)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Security-Policy", CSP)
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                self.wfile.write(body)
            except (ConnectionError, TimeoutError):
                # A closed renderer cannot undo a persisted submission or receive a second response.
                self.close_connection = True

        def send_json(self, status, value):
            self.send_content(status, json.dumps(value, ensure_ascii=False).encode(), "application/json")

        def route(self):
            if (self.headers.get("Host") != host or not self.path.startswith(prefix)
                    or self.headers.get("Sec-Fetch-Site") == "cross-site"):
                raise PermissionError
            url = urlsplit(self.path)
            return url.path[len(prefix):], url.query

        def do_GET(self):
            try:
                name, query = self.route()
                if name == "api/connections" and not query:
                    result = view.connections()
                elif name == "api/jobs" and not query:
                    result = view.jobs()
                elif registry is not None and name == "api/projects" and not query:
                    result = registry.list()
                elif registry is not None and name in {"api/project", "api/approval"}:
                    args = parse_qs(query, max_num_fields=1, strict_parsing=True)
                    if list(args) != ["id"] or len(args["id"]) != 1:
                        raise KeyError
                    key = args["id"][0]
                    result = registry.records(key) if name == "api/project" else registry.approval(key, view)
                elif name == "api/job":
                    args = parse_qs(query, max_num_fields=1, strict_parsing=True)
                    if list(args) != ["id"] or len(args["id"]) != 1:
                        raise KeyError
                    result = view.detail(args["id"][0])
                else:
                    name = name or "index.html"
                    if name not in STATIC:
                        raise KeyError
                    path = directory / name
                    if path.resolve() != path or not path.is_file():
                        raise KeyError
                    mime = mimetypes.guess_type(path)[0] or "application/octet-stream"
                    if path.suffix == ".js":
                        mime = "text/javascript"
                    self.send_content(200, path.read_bytes(), mime)
                    return
                self.send_json(200, result)
            except PermissionError:
                self.send_json(403, dict(error_key="forbidden"))
            except (KeyError, ValueError, FileNotFoundError):
                self.send_json(404, dict(error_key="not_found"))
            except (OSError, WorkbenchError):
                self.send_json(503, dict(error_key="connection_unavailable"))

        def do_POST(self):
            consumed = False
            try:
                name, query = self.route()
                if (self.headers.get("Origin") != f"http://{host}"
                        or name not in {"api/connect", "api/disconnect", "api/projects/pick", "api/approval"} or query):
                    raise PermissionError
                size = int(self.headers.get("Content-Length", "0"))
                limit = 262144 if name == "api/approval" else 512
                if self.headers.get_content_type() != "application/json" or not 0 < size <= limit:
                    raise ValueError
                consumed = True
                payload = json.loads(self.rfile.read(size))
                if name == "api/approval" and registry is not None:
                    fields(payload, ("project_id", "action", "data"))
                    key = matching(payload["project_id"], r"[0-9a-f]{20}")
                    self.send_json(200, registry.approval(key, view, payload["action"], payload["data"]))
                    return
                if name == "api/disconnect":
                    if payload != {}:
                        raise ValueError
                    self.send_json(200, view.disconnect())
                    return
                if name == "api/projects/pick":
                    if registry is None or payload != {}:
                        raise ValueError
                    self.send_json(200, registry.pick(view, pick_directory))
                    return
                if type(payload) is not dict or set(payload) != {"id"} or type(payload["id"]) is not str:
                    raise ValueError
                self.send_json(200, view.connect(payload["id"]))
            except PermissionError:
                # Windows may reset a socket closed with an unread POST, hiding the 403.
                # Discard small rejected bodies without parsing them or invoking a route.
                length = self.headers.get("Content-Length", "")
                if not consumed and re.fullmatch(r"[0-9]{1,3}", length) and int(length) <= 512:
                    self.connection.settimeout(0.2)
                    try:
                        self.rfile.read(int(length))
                    except OSError:
                        pass
                self.send_json(403, dict(error_key="forbidden"))
            except (KeyError, ValueError, TypeError):
                self.send_json(400, dict(error_key="bad_request"))
            except (OSError, RemoteError):
                self.send_json(503, dict(error_key="connection_unavailable"))

    return Handler


def connection_id(transport):
    identity = (transport.sexec.resolve(), transport.profile.resolve())
    return hashlib.sha256(str(identity).encode()).hexdigest()[:12]


def pick_directory():
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.title("项目目录选择")
    root.resizable(False, False)
    tk.Label(root, text="请在系统对话框中选择项目目录", padx=20, pady=16).pack()
    root.update_idletasks()
    try:
        root.attributes("-topmost", True)
        return filedialog.askdirectory(parent=root, title="打开或导入项目", mustexist=True) or None
    finally:
        root.destroy()


class ProjectRegistry:
    """Local catalogue. Renderer requests use opaque IDs; only the native picker supplies a path."""

    def __init__(self, config, legacy, additional=(), simulation=None):
        self.config = config
        self.local_connections = self._load(config.with_name("connections.json"))
        self.local_receipts = []
        self.simulation = simulation
        self.review_nonce = secrets.token_hex(32)
        self.lock = threading.RLock()
        self.picker_lock = threading.Lock()
        saved = self._load(config)
        paths = saved.get("projects", [])
        if not isinstance(paths, list):
            paths = []
        self.paths = list(dict.fromkeys(self._resolve(v) for v in paths if isinstance(v, str)))
        self.entries = {}
        for path in self.paths:
            self._register(path)
        inherited = saved.get("legacy_imported") is not True
        if inherited:
            value = self._load(legacy).get("project")
            if isinstance(value, str) and value:
                path = self._resolve(value)
                if (path / "project.json").is_file():
                    self._register(path)
        for path in additional:
            self._register(self._resolve(path))
        if inherited or additional:
            self._save()

    @staticmethod
    def _load(path):
        try:
            value = json.loads(path.read_text(encoding="utf-8-sig"))
            return value if isinstance(value, dict) else {}
        except (OSError, ValueError):
            return {}

    @staticmethod
    def _resolve(value):
        try:
            return Path(value).resolve()
        except (OSError, ValueError, RuntimeError):
            return Path()

    def _register(self, path):
        if not path.is_absolute() or not path.is_dir() or not path.name:
            return "invalid", None
        key = hashlib.sha256(os.path.normcase(str(path)).encode()).hexdigest()[:20]
        if key in self.entries:
            return "registered", key
        reader = None
        if (path / "project.json").exists():
            try:
                reader = ReadOnlyTrialService(path, transport=object())
            except (OSError, ValueError, KeyError, TypeError, WorkbenchError):
                return "invalid", None
        label = reader._text(reader.work.config.get("project_name")) if reader else path.name
        self.entries[key] = (path, label or path.name, reader)
        if path not in self.paths:
            self.paths.append(path)
        return "added", key

    def _save(self):
        self.config.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf8", dir=self.config.parent,
                                         prefix="projects-", suffix=".tmp", delete=False) as stream:
            temp = Path(stream.name)
        try:
            temp.write_text(json.dumps(dict(projects=list(map(str, self.paths)), legacy_imported=True),
                                       ensure_ascii=False), encoding="utf8")
            temp.replace(self.config)
        finally:
            temp.unlink(missing_ok=True)

    def list(self):
        with self.lock:
            entries = list(self.entries.items())
        projects = []
        for key, (_, label, reader) in entries:
            try:
                count = len(pending_rows(reader.iter_runs(), reader._text)) if reader else 0
            except (ValueError, OSError, KeyError, TypeError):
                count = None
            projects.append(dict(id=key, label=label, kind="workbench" if reader else "folder", pending_count=count))
        return dict(projects=projects)

    def records(self, key):
        with self.lock:
            _, label, reader = self.entries[key]
        records = self._records(reader) if reader else []
        runs = [history_row(record) for record in records]
        ledger_ids = {row["job_id"] for row in runs}
        known = set()
        external = {}
        for receipt in self.receipts():
            identity = (receipt["connection_id"], receipt["id"], receipt["workdir"])
            if receipt["project"]["id"] == key and receipt["id"] not in ledger_ids and identity not in known:
                runs.append(dict(run_id=receipt["project"]["run_id"], software=receipt["software"],
                                 job_id=receipt["id"], slurm_state_code=receipt["saved_state"]))
                known.add(identity)
                # A registered array is one decision, while history retains every original child ID.
                parent, sep, _ = receipt["id"].partition("_")
                group = (receipt["connection_id"], parent, bool(sep), receipt["workdir"], receipt["software"])
                batch = external.setdefault(group, dict(
                    run_id=parent, slurm_job_id=parent, workflow_code="REGISTERED",
                    stage={"gaussian": "Gaussian", "orca": "ORCA", "crest": "CREST"}[receipt["software"]], tasks=[]))
                batch["tasks"].append(dict(task_id=receipt["id"], slurm_state=receipt["saved_state"]))
        records.extend(external.values())
        overview = local_overview(records, reader._text if reader else lambda _: "")
        return dict(source="local", project_id=key, label=label, runs=runs, overview=overview)

    @staticmethod
    def _records(reader):
        return sorted(reader.iter_runs(), key=lambda r: int(r["run_id"].split("_")[0]), reverse=True)

    def receipts(self):
        with self.lock:
            paths = {path: (key, label) for key, (path, label, _) in self.entries.items()}
            # A writer may be replacing the index. Keep the last complete read on parse errors.
            try:
                index = json.loads(self.config.with_name("receipts.json").read_text(encoding="utf-8-sig"))
                if isinstance(index, dict) and isinstance(index.get("jobs"), list):
                    self.local_receipts = index["jobs"]
            except FileNotFoundError:
                self.local_receipts = []
            except (OSError, ValueError):
                pass
            rows = self.local_receipts
        result = {}
        for row in rows:
            try:
                key, label = paths[self._resolve(row["project"])]
                job = row["job_id"]
                if (not isinstance(row["connection_id"], str) or not JOB.fullmatch(job)
                        or row["software"] not in {"crest", "gaussian", "orca"}):
                    continue
                state = row.get("slurm_state", "UNKNOWN")
                if state not in {"COMPLETED", "FAILED", "CANCELLED", "TIMEOUT", "OUT_OF_MEMORY"}:
                    state = "UNKNOWN"
                workdir = remote_path(row["workdir"])
                result[key, row["connection_id"], job, workdir] = dict(
                    connection_id=row["connection_id"], id=job, workdir=workdir,
                    project=dict(id=key, label=label, run_id=job), software=row["software"], saved_state=state)
            except (KeyError, TypeError, ValueError, OSError):
                continue
        return list(result.values())

    def connection_services(self):
        if self.simulation:
            project, transport = self.simulation
            members = [(label, ReadOnlyTrialService(path, transport=transport), key)
                       for key, (path, label, _) in self.entries.items() if path == project]
            return {"simulation": ("Slurm 模拟连接", SimpleNamespace(transport=transport), members)}
        raw = self.local_connections.get("connections", [])
        services = {}
        for row in raw if isinstance(raw, list) else ():
            try:
                transport = BitviseSlurm(row["sexec"], row["sftpc"], row["profile"])
                if (not all(path.is_absolute() for path in (transport.sexec, transport.sftpc, transport.profile))
                        or transport.sexec.name.lower() != "sexec.exe"
                        or transport.sftpc.name.lower() != "sftpc.exe" or transport.profile.suffix.lower() != ".tlp"):
                    continue
                label = row.get("label", "Slurm")
                if not isinstance(label, str) or not label.strip():
                    label = "Slurm"
                services[connection_id(transport)] = (label[:60], SimpleNamespace(transport=transport), [])
            except (KeyError, TypeError, ValueError, OSError):
                continue
        for key, (path, label, reader) in self.entries.items():
            if not reader:
                continue
            try:
                config = reader.work.config
                identity = connection_id(BitviseSlurm(config["sexec"], config["sftpc"], config["bitvise_profile"]))
                if identity in services:
                    service = ReadOnlyTrialService(path, transport=services[identity][1].transport)
                    services[identity][2].append((label, service, key))
            except (AttributeError, KeyError, TypeError, ValueError, OSError, WorkbenchError):
                continue
        return services

    @staticmethod
    def _receipt(record, revision, digest):
        """Only the exact saved version can answer a receipt lookup, even offline."""
        require(record["current_rev"] == revision and record["review_hash"] == digest,
                "作业版本与既有提交记录不一致。")
        code = record["workflow_code"]
        jid = record.get("slurm_job_id")
        if jid or code in UNCONFIRMED:
            require(record.get("submitted_rev") == revision, "作业与提交版本不一致。")
            state = "accepted" if jid else "unconfirmed"
        elif code == "SUBMIT_FAILED":
            state = "not_submitted"
        else:
            state = "no_receipt"
        return dict(status="ok", run_id=record["run_id"], revision=revision, workflow_code=code,
                    job_id=jid, existing=state in {"accepted", "unconfirmed"}, receipt_state=state)

    def approval(self, key, view, action="view", data=None):
        with self.lock:
            path, _, reader = self.entries[key]
        if reader is None:
            return dict(status="unavailable", error_key="project_not_initialized")
        try:
            if action == "return_for_revision":
                fields(data, ("run_id", "revision", "hash", "reason"))
                run, revision, digest = review(data, "hash")
                reason = data["reason"]
                require(isinstance(reason, str) and 0 < len(reason.strip()) <= 1000)
                local = DesktopSubmissionWorkbench(path, transport=object())
                local.return_for_revision(run, reason.strip(), expected=(revision, digest))
                return dict(status="ok", run_id=run, revision=revision, workflow_code="REVISION_REQ")
            if action in {"batch_review", "batch_approve", "enable_coordinates"}:
                return self._batch(key, view, action, data, path, reader)
            # Keep the project controls available while a submission is staging files.
            if action in {"enable", "pause", "resume", "revoke"}:
                if action == "enable":
                    TrialService.validate_policy_rules(data)
                else:
                    fields(data, (), ("rule_id",))
                    if "rule_id" in data:
                        matching(data["rule_id"], r"R[0-9a-f]{10}")
                local = DesktopSubmissionWorkbench(path, transport=object())
                return dict(status="ok", policy=local.auto_policy(action, data))

            if action != "view":
                require(action in {"review", "approve", "submit_auto", "reconcile", "receipt"})
                if action == "reconcile":
                    fields(data, ("run_id",))
                    run = run_id(data["run_id"])
                    record = reader._read_run(run)
                    revision, digest = record["current_rev"], record["review_hash"]
                else:
                    required = ("run_id", "revision", "hash")
                    if action == "approve":
                        required += ("connection_id", "connection_epoch")
                    fields(data, required)
                    run, revision, digest = review(data, "hash")
                    record = reader._read_run(run)
                require(record.get("visibility", "visible") == "visible", "该任务不可审批。")
                saved = self._receipt(record, revision, digest)
                if action == "review" and saved["existing"]:
                    return dict(saved, status="rejected", reason="该版本已有提交记录，请刷新审批列表。")
                if action == "receipt" or (saved["existing"] and action != "reconcile"):
                    return saved
                if action == "reconcile":
                    require(saved["existing"], "当前草稿没有待核对的回执。")
                    if saved["job_id"]:
                        return saved

            with view.lock:
                linked = next(((identity, label, source.transport)
                               for identity, (label, source, members) in view.services.items()
                               if any(member[2] == key for member in members)), None)
                epoch = view.connection_epoch
            work = DesktopSubmissionWorkbench(path, transport=linked[2] if linked else object())
            connection = dict(id=linked[0], label=linked[1]) if linked else None
            if action == "view":
                records = self._records(reader)
                templates = work.template_options(records)
                pending = pending_rows(records, reader._text)
                for template in templates:
                    template["note"] = reader._text(template.get("note"))
                return dict(status="ok", mode="simulation" if self.simulation else "live",
                            connection=connection, policy=work._policy_view(records),
                            templates=templates, pending=pending, groups=group_pending(work, records, pending, reader._text),
                            history=history(records, reader._text))
            if action == "review":
                files = work._files(record, revision)
                require(sha(je(manifest(files))) == digest, "冻结版本校验失败。")
                return dict(status="ok", run_id=run, revision=revision, hash=digest,
                            connection=connection, connection_epoch=epoch, files=text_files(files),
                            questions=[reader._text(q) for q in record["questions"]])
            if not linked:
                return dict(status="offline", error_key="connection_not_configured")
            target = ("sexec", "sftpc", "bitvise_profile", "remote_root")
            if any(reader.work.config.get(k) != work.config.get(k) for k in target):
                return dict(status="rejected", error_key="approval_connection_changed")
            with view.lock:
                if view.selected != linked[0]:
                    return dict(status="offline", error_key="approval_connection_required")
                if action == "approve" and (data["connection_id"] != linked[0]
                        or type(data["connection_epoch"]) is not int
                        or data["connection_epoch"] != view.connection_epoch):
                    return dict(status="rejected", error_key="approval_connection_changed")
                # A concurrent submit may have finished while this request waited for the connection.
                current = self._receipt(reader._read_run(run), revision, digest)
                if current["existing"] and (action != "reconcile" or current["job_id"]):
                    return current
                try:
                    if action == "approve":
                        result = work.approve_and_submit(run, revision, digest, accept_current=True)
                    elif action == "submit_auto":
                        result = work.submit_auto(run, revision, digest)
                    else:
                        result = work.reconcile_submit(run)
                except (ValueError, OSError, RemoteError):
                    # The scheduler or the ledger may have accepted before a local error.
                    try:
                        recovered = self._receipt(reader._read_run(run), revision, digest)
                    except (OSError, ValueError):
                        return dict(status="ok", run_id=run, revision=revision, job_id=None,
                                    workflow_code="SUBMIT_UNKNOWN", receipt_state="unconfirmed")
                    if recovered["existing"]:
                        return recovered
                    raise
                finally:
                    view.invalidate(linked[0])
            response = self._receipt(result, revision, digest)
            response.update(existing=False, reason=reader._text(result.get("detail_summary")))
            if result["workflow_code"] == "SUBMIT_FAILED":
                response["status"] = "rejected"
            return response
        except PolicyReviewRequired as error:
            evidence = error.evidence or {}
            return dict(status="manual_review", reason=reader._text(str(error)),
                        changes=evidence.get("rows", []), changed_files=error.changed_files,
                        template_run_id=evidence.get("template_run_id"))
        except RemoteError:
            return dict(status="offline", error_key="connection_unavailable")
        except WorkbenchError as error:
            return dict(status="manual_review" if action == "submit_auto" else "rejected",
                        reason=reader._text(str(error)))

    def _batch(self, key, view, action, data, path, reader):
        """Validate the complete selection together; Slurm receipts are per submission."""
        required = ["items"]
        if action != "batch_review":
            required.extend(("review_token", "connection_id", "connection_epoch"))
        if action == "enable_coordinates":
            required.extend(("max_submissions", "valid_hours"))
        fields(data, required)
        items = data["items"]
        require(type(items) is list and 1 <= len(items) <= 100)
        for item in items:
            fields(item, ("run_id", "revision", "hash"))
            review(item, "hash")
        require(len({item["run_id"] for item in items}) == len(items), "不能重复选择同一草稿。")
        with view.lock:
            linked = next(((identity, label, src.transport) for identity, (label, src, members)
                           in view.services.items() if any(m[2] == key for m in members)), None)
            epoch = view.connection_epoch
        connection_id = linked[0] if linked else None
        work = DesktopSubmissionWorkbench(path, transport=linked[2] if linked else object())
        require(reader.work.config == work.config, "项目配置已更改，请重新载入。")
        group = None
        targets = {}
        with locked(work.lock):
            for item in items:
                record = reader._read_run(item["run_id"])
                require(record["current_rev"] == item["revision"] and record["review_hash"] == item["hash"],
                        "有草稿已变化，请重新审阅整批。")
                files = work._files(record, item["revision"])
                info = eligible(record, files)
                target = remote_path(record["remote_dir"])
                require(target.startswith(work.remote_root + "/"), "批次成员的工作目录超出项目范围。")
                targets[item["run_id"]] = target
                if group is None:
                    group = info
                    sample = files
                require(info["group_id"] == group["group_id"], "选中的草稿不属于同一组计算设置。")
        token = sha(je([self.review_nonce, key, connection_id, epoch, group["group_id"], items, targets]))
        if action == "batch_review":
            return dict(status="ok", **group, files=text_files(sample), sample_run_id=items[0]["run_id"],
                        connection=dict(id=connection_id, label=linked[1]) if linked else None,
                        approval=dict(items=items, review_token=token, connection_id=connection_id, connection_epoch=epoch))

        require(type(data["connection_epoch"]) is int and data["connection_epoch"] == epoch
                and data["connection_id"] == connection_id and data["review_token"] == token,
                "本次选择或连接已变更，请重新审阅。")
        if not linked:
            return dict(status="offline", error_key="connection_not_configured")

        def connected():
            return (view.selected == connection_id and view.connection_epoch == epoch
                    and view.services[connection_id][1].transport is linked[2])

        if action == "enable_coordinates":
            first = items[0]
            rule = dict(template_run_id=first["run_id"], revision=first["revision"], hash=first["hash"],
                        coordinate_group=group["group_id"], partitions=[group["resources"]["partition"]],
                        coordinate_paths=[], limits=grant_bounds(sample))
            with view.lock:
                if not connected():
                    return dict(status="offline", error_key="approval_connection_required")
                policy = work.auto_policy("enable", dict(rules=[rule], max_submissions=data["max_submissions"],
                                                         valid_hours=data["valid_hours"]))
            return dict(status="ok", policy=policy, trigger="agent")

        def recheck(run, files):
            require(eligible(run, files)["group_id"] == group["group_id"]
                    and run["remote_dir"] == targets[run["run_id"]], "批次成员已变更。")
            return group["group_id"]

        results = []
        for item in items:
            run, revision, digest = review(item, "hash")
            try:
                with view.lock:
                    if not connected():
                        if not results:
                            return dict(status="offline", error_key="approval_connection_required")
                        break
                    try:
                        record = work.approve_and_submit(run, revision, digest, batch_check=recheck)
                    finally:
                        view.invalidate(connection_id)
                receipt = self._receipt(record, revision, digest)
                receipt["existing"] = False
            except (OSError, ValueError, RemoteError) as exc:
                try:
                    receipt = self._receipt(reader._read_run(run), revision, digest)
                    if receipt["receipt_state"] == "no_receipt":
                        receipt["error_key"] = "connection_unavailable" if isinstance(exc, RemoteError) else "batch_interrupted"
                except (OSError, ValueError, KeyError):
                    receipt = dict(run_id=run, revision=revision, receipt_state="unconfirmed", job_id=None)
                results.append(receipt)
                break
            results.append(receipt)
            if receipt["receipt_state"] != "accepted":
                break
        results.extend(dict(run_id=i["run_id"], revision=i["revision"], job_id=None,
                            receipt_state="not_attempted") for i in items[len(results):])
        ok = all(r["receipt_state"] == "accepted" for r in results)
        return dict(status="ok" if ok else "stopped", group_id=group["group_id"], results=results)

    def pick(self, view, picker):
        if self.simulation:
            return dict(status="unavailable")
        if not self.picker_lock.acquire(blocking=False):
            return dict(status="busy")
        try:
            chosen = picker()
            if not chosen:
                return dict(status="cancelled")
            with self.lock:
                path = self._resolve(chosen)
                status, key = self._register(path)
                if status == "added":
                    try:
                        self._save()
                    except OSError:
                        self.entries.pop(key)
                        self.paths.remove(path)
                        raise
            if status == "added":
                with view.lock:
                    with self.lock:
                        view.services.update(self.connection_services())
                    for snapshot in view.snapshots.values():
                        snapshot["next"] = 0
                        snapshot["generation"] += 1
            return dict(status=status, project_id=key)
        except OSError:
            return dict(status="unavailable")
        finally:
            self.picker_lock.release()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", action="append", type=Path, default=[])
    parser.add_argument("--configure", action="store_true")
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--simulate", action="store_true")
    args = parser.parse_args()
    if args.simulate:
        if args.project or args.configure:
            parser.error("--simulate cannot open existing projects")
        with tempfile.TemporaryDirectory(prefix="hpc-desktop-simulation-") as folder:
            demo = TrialService(folder)
            demo.seed_desktop_batches()
            launch(args, Path(folder), demo)
    else:
        launch(args, Path(os.environ["LOCALAPPDATA"]) / "HPCWorkbench")


def launch(args, config_dir, demo=None):
    cfg = config_dir / "desktop.json"
    if demo:
        registry = ProjectRegistry(cfg, cfg.with_name("prefs.json"), [demo.work.root],
                                   simulation=(demo.work.root, demo.transport))

        def simulated_jobs(transport):
            history, active = {}, {}
            for path, (job, _) in transport.jobs.copy().items():
                row = dict(transport.states[job], workdir=path)
                target = history if row["state"] in TERMINAL else active
                target[job] = row
            return history, active

        view = QueueView(registry.connection_services(), reader=simulated_jobs, auto_connect=False, simulation=True)
    else:
        registry = ProjectRegistry(cfg, cfg.with_name("prefs.json"), args.project)
        view = QueueView(registry.connection_services(), receipts=registry.receipts, auto_connect=False,
                         history_reader=read_registered_history)
    if args.configure:
        registry.pick(view, pick_directory)
    directory = HERE / "desktop_ui"
    if not (directory / "index.html").is_file() and not args.no_open:
        raise FileNotFoundError("desktop_ui/index.html")
    token = secrets.token_urlsafe(24)
    with ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler) as server:
        port = server.server_address[1]
        server.RequestHandlerClass = handler(view, port, token, directory, registry)
        url = f"http://127.0.0.1:{port}/{token}/"
        if args.no_open:
            print(url, flush=True)
            server.serve_forever()
            return
        host = HERE / "native" / "HpcWorkbenchWindow.exe"
        if not host.is_file() and not getattr(sys, "frozen", False):
            host = HERE / "build" / "hpc-desktop" / "native" / host.name
        with tempfile.TemporaryDirectory(prefix="hpc-desktop-", ignore_cleanup_errors=True) as profile:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                command = [str(host), url, profile]
                if args.simulate:
                    command.append("--simulate")
                subprocess.run(command, check=True)
            finally:
                server.shutdown()


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.SubprocessError) as error:
        if os.environ.get("OS") != "Windows_NT":
            raise
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, f"无法启动超算工作台。请确认 WebView2 Runtime 和桌面资源可用。\n{type(error).__name__}",
                                        "HPC Workbench", 0x10)
