from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
import json
import tempfile
import unittest

from hpc_desktop import ProjectRegistry, handler
from hpc_desktop_queue import QueueView, read_jobs
from hpc_slurm import RemoteError


def row(state, exit="", workdir="/scope/run"):
    return dict(state=state, exit=exit, workdir=workdir)


class Fixture:
    def __init__(self):
        self.transport = None
        self.logged = []
        self.workdir = "/scope/run"

    def project(self):
        return {"runs": [dict(run_id="001_crest", tasks=[dict(task_id="0")], calc_status="succeeded")]}

    def _read_run(self, _):
        return dict(is_array=False)

    def _known_job(self, _):
        return "42", self.workdir

    def live_log(self, run, task):
        self.logged.append((run, task))
        return dict(status="ok", text="normal exit")


class DesktopTests(unittest.TestCase):
    def test_legacy_import_deduplicates_and_reads_history_without_network(self):
        from hpc_trial_integration import TrialService
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "ledger").mkdir()
            project = TrialService(root / "ledger").work.root
            prefs = root / "prefs.json"
            old = json.dumps({"project": str(project)})
            prefs.write_text(old)
            cfg = root / "desktop.json"
            cfg.write_text(json.dumps({"projects": [str(project)]}))
            registry = ProjectRegistry(cfg, prefs)
            entry, = registry.list()["projects"]
            records = registry.records(entry["id"])
            self.assertEqual(records["source"], "local")
            self.assertTrue(any(run["job_id"] for run in records["runs"]))
            self.assertNotIn(str(project), str(records))
            self.assertEqual(prefs.read_text(), old)
            prefs.write_text(json.dumps({"project": str(root)}))
            self.assertEqual(ProjectRegistry(cfg, prefs).list(), registry.list())

    def test_native_import_persists_without_switching_connection(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            plain = root / "research"
            plain.mkdir()
            registry = ProjectRegistry(root / "desktop.json", root / "prefs.json")
            view = QueueView({"already": ("Existing", Fixture(), [])})
            for choice, expected in [(None, "cancelled"), (root / "missing", "invalid"),
                                     (plain, "added"), (plain, "registered")]:
                self.assertEqual(registry.pick(view, lambda: choice)["status"], expected)
                self.assertEqual(view.selected, "already")
            entry, = ProjectRegistry(root / "desktop.json", root / "prefs.json").list()["projects"]
            self.assertEqual(entry["kind"], "folder")
            self.assertEqual(registry.records(entry["id"])["runs"], [])
            self.assertEqual(list(plain.iterdir()), [])
            with self.assertRaises(KeyError):
                registry.records(str(plain))

    def test_merge_departure_and_backoff(self):
        service = Fixture()
        observations = iter([
            ({"42": row("COMPLETED", "0:0")}, {"42": row("RUNNING"), "44": row("PENDING")}),
            ({"42": row("RUNNING")}, {}),
            ({"42": row("FAILED", "1:0")}, {}),
            RemoteError("private"),
            ({}, {}),
        ])

        def reader(_):
            value = next(observations)
            if isinstance(value, Exception):
                raise value
            return value

        ticks = [0]
        view = QueueView({"test": ("Sample", service, [("Sample", service)])}, reader, lambda: ticks[0])
        first = view.jobs()
        self.assertEqual([j["scheduler_state"] for j in first["jobs"]], ["PENDING", "RUNNING"])
        self.assertEqual(first["jobs"][1]["program_status"], "succeeded")
        ticks[0] = 30
        self.assertEqual({j["scheduler_state"] for j in view.jobs()["jobs"]}, {"UNKNOWN"})
        ticks[0] = 60
        self.assertEqual(view.jobs()["jobs"][0]["id"], "44")
        self.assertEqual(view.jobs()["jobs"][1]["exit_code"], "1:0")
        ticks[0] = 90
        failed = view.jobs()
        self.assertEqual(failed["status"], "stale")
        self.assertTrue(failed["last_success_at"])
        self.assertEqual(failed["retry_after_seconds"], 60)
        ticks[0] = 100
        self.assertEqual(view.jobs()["jobs"], failed["jobs"])
        self.assertEqual(view.detail("42")["log"]["status"], "unavailable")

    def test_log_only_from_matching_association(self):
        service = Fixture()
        view = QueueView({"x": ("Test", service, [("Test", service)])},
                         lambda _: ({}, {"42": row("RUNNING"), "43": row("RUNNING")}))
        view.jobs()
        self.assertEqual(view.detail("42")["log"]["text"], "normal exit")
        self.assertEqual(view.detail("43")["log"]["status"], "unverified")
        self.assertEqual(service.logged, [("001_crest", "0")])
        with self.assertRaises(KeyError):
            view.detail("../private")
        service.workdir = "/scope/other"
        view = QueueView({"x": ("Test", service, [("Test", service)])},
                         lambda _: ({}, {"42": row("RUNNING")}))
        view.jobs()
        self.assertEqual(view.detail("42")["log"]["status"], "unverified")

    def test_adapter_queries_account_not_mutation(self):
        calls = []
        transport = SimpleNamespace(_must=lambda script, label, timeout: calls.append(script)
                                    or "A|42|FAILED|1:0|/x\nQ|43_0|RUNNING||/y")
        h, q = read_jobs(transport)
        self.assertEqual(list(h), ["42"])
        self.assertEqual(list(q), ["43_0"])
        for token in ("squeue --me", 'sacct -X -n -P -u "$account"'):
            self.assertIn(token, calls[0])
        for token in ("sbatch", "scancel"):
            self.assertNotIn(token, calls[0])

    def test_loopback_token_and_demo_isolation(self):
        view = QueueView({}, lambda _: self.fail("no configured transport"))
        with tempfile.TemporaryDirectory() as folder, ThreadingHTTPServer(("127.0.0.1", 0), None) as server:
            root = Path(folder).resolve()
            (root / "index.html").write_text("desktop")
            port = server.server_address[1]
            server.RequestHandlerClass = handler(view, port, "desktop-token", root)
            th = Thread(target=server.serve_forever, daemon=True)
            th.start()
            try:
                def get(method, path, body=None, headers=None):
                    with_connection = HTTPConnection("127.0.0.1", port, timeout=5)
                    try:
                        with_connection.request(method, path, body=body, headers=headers or {})
                        r = with_connection.getresponse()
                        return r.status, r.read()
                    finally:
                        with_connection.close()
                self.assertEqual(get("GET", "/desktop-token/")[0], 200)
                self.assertEqual(get("GET", "/api/jobs")[0], 403)
                self.assertEqual(get("GET", "/desktop-token/api/jobs")[0], 200)
                self.assertEqual(json.loads(get("GET", "/desktop-token/api/jobs")[1])["status"], "disconnected")
                self.assertEqual(get("GET", "/desktop-token/api/project")[0], 404)
                self.assertEqual(get("GET", "/desktop-token/../project.json")[0], 404)
                for route in ("connect", "submit", "cancel_job", "batch_approve"):
                    self.assertEqual(get("POST", "/desktop-token/api/" + route, "{}",
                                         {"Origin": "https://example.invalid", "Content-Type": "application/json"})[0], 403)
                self.assertEqual(get("POST", "/desktop-token/api/submit", "{}",
                                     {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"})[0], 403)
            finally:
                server.shutdown()


if __name__ == "__main__":
    unittest.main()
