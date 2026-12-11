"""Standalone clickable offline UI prototype launcher for HPC Workbench Round-2 redesign.

Pure Python standard library + Microsoft Edge App Mode (WebView2-aligned visual layout
inspired by Pickett Runner V2). Strictly offline: uses only synthetic mock data in
redesign_preview/mock_backend.py and never reads real jobs, credentials, or SSH.
"""

from __future__ import annotations

import argparse
import http.server
import json
import re
import shutil
import socketserver
import subprocess
import sys
import urllib.parse
import webbrowser
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
PREVIEW_DIR = BASE_DIR / "redesign_preview"
LOCALES_DIR = PREVIEW_DIR / "locales"
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from redesign_preview.mock_backend import MockWorkbenchError, MockWorkbenchService


STATIC_TYPES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/index.html": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "application/javascript; charset=utf-8"),
}


def find_msedge() -> str | None:
    for candidate in (
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        shutil.which("msedge"),
    ):
        if candidate and Path(candidate).is_file():
            return str(candidate)
    return None


def make_handler(service: MockWorkbenchService):
    class PreviewHandler(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, format, *args):
            return

        def _send_bytes(self, code: int, body: bytes, content_type: str):
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_json(self, code: int, payload):
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            self._send_bytes(code, raw, "application/json; charset=utf-8")

        def _read_json(self) -> dict:
            length = int(self.headers.get("Content-Length") or 0)
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8")) if raw else {}

        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path in STATIC_TYPES:
                filename, ctype = STATIC_TYPES[parsed.path]
                data = (PREVIEW_DIR / filename).read_bytes()
                self._send_bytes(200, data, ctype)
                return

            if parsed.path.startswith("/locales/"):
                name = parsed.path[len("/locales/") :]
                if re.fullmatch(r"[A-Za-z0-9_-]+\.json", name):
                    loc_file = LOCALES_DIR / name
                    if loc_file.is_file():
                        self._send_bytes(200, loc_file.read_bytes(), "application/json; charset=utf-8")
                        return
                self._send_json(404, {"error": f"Unknown locale: {name}"})
                return

            try:
                if parsed.path == "/api/project":
                    ctx, runs = service.load_project()
                    self._send_json(200, {"project": ctx, "runs": runs})
                elif parsed.path == "/api/run":
                    qs = urllib.parse.parse_qs(parsed.query)
                    rid = (qs.get("id") or [""])[0]
                    self._send_json(200, service.get(rid))
                elif parsed.path == "/api/health":
                    self._send_json(200, {"ok": True, "offline": True})
                else:
                    self._send_json(404, {"error": f"Unknown GET endpoint: {parsed.path}"})
            except MockWorkbenchError as exc:
                self._send_json(400, {"error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})

        def do_POST(self):
            parsed = urllib.parse.urlparse(self.path)
            try:
                data = self._read_json()
                if parsed.path == "/api/batch_approve":
                    results = service.batch_approve(data.get("items") or [])
                    self._send_json(200, {"results": results})
                elif parsed.path == "/api/submit_auto":
                    rec = service.submit_auto(
                        data["run_id"],
                        data["revision"],
                        data["hash"],
                        data.get("actor", "codex"),
                    )
                    self._send_json(200, rec)
                elif parsed.path == "/api/auto_policy":
                    pol = service.auto_policy(data.get("action", "view"), data.get("payload"))
                    self._send_json(200, {"auto_policy": pol})
                elif parsed.path == "/api/batch_visibility":
                    results = service.batch_visibility(data.get("action", ""), data.get("run_ids") or [])
                    self._send_json(200, {"results": results})
                elif parsed.path == "/api/preview_edit":
                    res = service.preview_edit(
                        data["run_id"],
                        data["revision"],
                        data["expected_hash"],
                        data.get("changes") or {},
                    )
                    self._send_json(200, res)
                elif parsed.path == "/api/apply_edit":
                    res = service.apply_edit(
                        data["run_id"],
                        data["revision"],
                        data["expected_hash"],
                        data.get("changes") or {},
                        data["candidate_hash"],
                    )
                    self._send_json(200, res)
                elif parsed.path == "/api/save_full_edit":
                    rec = service.save_full_edit(
                        data["run_id"],
                        data["working_files"],
                        data.get("remote_dir", ""),
                        data.get("note", ""),
                        data.get("revision"),
                        data.get("expected_hash"),
                    )
                    self._send_json(200, rec)
                elif parsed.path == "/api/cancel_job":
                    rec = service.cancel_job(data["run_id"], data.get("task_ids"))
                    self._send_json(200, rec)
                elif parsed.path == "/api/return_for_revision":
                    rec = service.return_for_revision(data["run_id"], data.get("human_reply", ""))
                    self._send_json(200, rec)
                elif parsed.path == "/api/notify_agent":
                    rec = service.notify_agent(
                        data["run_id"],
                        data.get("note", ""),
                        data.get("mode", "simulated_ack"),
                    )
                    self._send_json(200, rec)
                elif parsed.path == "/api/mark_verified":
                    rec = service.mark_verified(data["run_id"], data.get("note", ""))
                    self._send_json(200, rec)
                elif parsed.path == "/api/reset":
                    service.reset_demo()
                    self._send_json(200, {"ok": True})
                else:
                    self._send_json(404, {"error": f"Unknown POST endpoint: {parsed.path}"})
            except (KeyError, MockWorkbenchError, json.JSONDecodeError) as exc:
                self._send_json(400, {"error": str(exc)})
            except Exception as exc:
                self._send_json(500, {"error": str(exc)})

    return PreviewHandler


class ThreadingTCPServer(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def launch_ui(url: str, prefer_browser: bool):
    if not prefer_browser:
        edge = find_msedge()
        if edge:
            try:
                subprocess.Popen(
                    [edge, f"--app={url}", "--window-size=1360,860"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
                return f"Edge App Window ({edge})"
            except OSError:
                pass
    webbrowser.open(url)
    return "Default Browser"


def main():
    parser = argparse.ArgumentParser(description="HPC Workbench Round-2 Offline Preview Launcher")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=0, help="Loopback listen port (0 = auto)")
    parser.add_argument("--view", default="home", choices=("home", "steps", "quick-edit", "recovery"))
    parser.add_argument("--no-open", action="store_true", help="Serve HTTP only without opening UI window")
    parser.add_argument("--browser", action="store_true", help="Open in default browser instead of Edge App mode")
    args = parser.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    service = MockWorkbenchService()
    server = ThreadingTCPServer((args.host, args.port), make_handler(service))
    actual_port = server.server_address[1]
    url = f"http://{args.host}:{actual_port}/?view={urllib.parse.quote(args.view)}"
    print(f"[HPC Workbench 离线样机] {url}", flush=True)
    if not args.no_open:
        mode = launch_ui(url, args.browser)
        print(f"[HPC Workbench 离线样机] 已启动窗口：{mode}", flush=True)
    print("Press Ctrl+C to stop preview server.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nPreview server stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
