"""Windows desktop entry point. Edge app mode hosts a per-window loopback service."""
import argparse
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import secrets
import subprocess
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from hpc_core import WorkbenchError
from hpc_desktop_queue import QueueView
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
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", CSP)
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(body)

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
                elif registry is not None and name == "api/project":
                    args = parse_qs(query, max_num_fields=1, strict_parsing=True)
                    if list(args) != ["id"] or len(args["id"]) != 1:
                        raise KeyError
                    result = registry.records(args["id"][0])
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
            try:
                name, query = self.route()
                if self.headers.get("Origin") != f"http://{host}" or name not in {"api/connect", "api/projects/pick"} or query:
                    raise PermissionError
                size = int(self.headers.get("Content-Length", "0"))
                if self.headers.get_content_type() != "application/json" or not 0 < size <= 512:
                    raise ValueError
                payload = json.loads(self.rfile.read(size))
                if name == "api/projects/pick":
                    if registry is None or payload != {}:
                        raise ValueError
                    self.send_json(200, registry.pick(view, pick_directory))
                    return
                if type(payload) is not dict or set(payload) != {"id"} or type(payload["id"]) is not str:
                    raise ValueError
                self.send_json(200, view.connect(payload["id"]))
            except PermissionError:
                self.send_json(403, dict(error_key="forbidden"))
            except (KeyError, ValueError):
                self.send_json(400, dict(error_key="bad_request"))

    return Handler


def projects(paths):
    entries, groups = {}, {}
    for path in paths:
        try:
            service = ReadOnlyTrialService(path)
            transport = service.transport
            identity = (transport.sexec.resolve(), transport.profile.resolve())
            label = service._text(service.work.config.get("project_name")) or "Slurm"
            key = hashlib.sha256(str(identity).encode()).hexdigest()[:12]
            group = groups.setdefault(key, [])
            if not group:
                entries[key] = (label, service, group)
            group.append((label, service))
        except (OSError, ValueError, KeyError, TypeError, WorkbenchError):
            continue
    return entries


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

    def __init__(self, config, legacy, additional=()):
        self.config = config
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
            return dict(projects=[dict(id=key, label=label, kind="workbench" if reader else "folder")
                                  for key, (_, label, reader) in self.entries.items()])

    def records(self, key):
        with self.lock:
            _, label, reader = self.entries[key]
        rows = [] if reader is None else reader.project()["runs"]
        fields = ("run_id", "software", "slurm_job_id", "workflow_code", "slurm_state_code", "calc_status")
        return dict(source="local", project_id=key, label=label,
                    runs=[{**{field: row[field] for field in fields}, "job_id": row["slurm_job_id"]} for row in rows])

    def connection_services(self):
        return projects([path for path, _, reader in self.entries.values() if reader])

    def pick(self, view, picker):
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
                    services = self.connection_services()
                    with view.lock:
                        view.services.update(services)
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
    args = parser.parse_args()
    cfg = Path(os.environ["LOCALAPPDATA"]) / "HPCWorkbench" / "desktop.json"
    registry = ProjectRegistry(cfg, cfg.with_name("prefs.json"), args.project)
    view = QueueView(registry.connection_services())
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
        edge = next((Path(os.environ[key]) / "Microsoft/Edge/Application/msedge.exe"
                     for key in ("ProgramFiles(x86)", "ProgramFiles", "LOCALAPPDATA")
                     if key in os.environ and (Path(os.environ[key]) /
                        "Microsoft/Edge/Application/msedge.exe").is_file()), None)
        if not edge:
            raise FileNotFoundError("Microsoft Edge")
        with tempfile.TemporaryDirectory(prefix="hpc-desktop-", ignore_cleanup_errors=True) as profile:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                subprocess.run([str(edge), f"--app={url}", f"--user-data-dir={profile}", "--no-first-run",
                                "--no-default-browser-check", "--disable-background-mode", "--disable-sync",
                                "--disable-features=msImplicitSignin,msEdgeSync", "--guest", "--window-size=1200,800"],
                               check=True)
            finally:
                server.shutdown()


if __name__ == "__main__":
    try:
        main()
    except (OSError, subprocess.SubprocessError) as error:
        if os.environ.get("OS") != "Windows_NT":
            raise
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, f"无法启动超算工作台。请确认 Microsoft Edge 和桌面资源可用。\n{type(error).__name__}",
                                        "HPC Workbench", 0x10)
