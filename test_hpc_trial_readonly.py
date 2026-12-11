"""Regression checks for the browser's read-only project service."""

import hashlib
from http.client import HTTPConnection
import json
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from hpc_core import WorkbenchError
from hpc_slurm import BitviseSlurm, RemoteError
from hpc_trial_integration import TrialService
from hpc_trial_readonly import ReadOnlyTrialService
from hpc_workbench_trial import POST_ROUTES, handler_for


def fingerprint(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None
            for p in root.rglob("*")}


class QueryTransport:
    def __init__(self, directory):
        self.directory = directory
        self.query_log = []
        self.offline = False
        self.mismatch = False

    def known_status(self, job_id):
        self.query_log.append(("status", job_id))
        if self.offline:
            raise RemoteError("private connector failure information")
        directory = "/outside" if self.mismatch else self.directory
        return {job_id: {"state": "COMPLETED", "exit": "0:0", "workdir": directory}}

    def log_tails(self, directory, names, count, *, project_root):
        self.query_log.append(("logs", directory, names, count, project_root))
        key = next(iter(names))
        return {key: (names[key][0], "private path: " + directory + "\nCREST TERMINATED NORMALLY")}


class ReadOnlyTrialTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        demo = TrialService(temp.name, localized_preview=True)
        self.root = demo.work.root
        self.record = demo.work.get("001_crest")
        self.transport = QueryTransport(self.record["submitted_dir"])
        (self.root / ".hpcwb.lock").unlink()
        self.before = fingerprint(self.root)
        self.readonly = ReadOnlyTrialService(self.root, transport=self.transport)

    def tearDown(self):
        self.assertEqual(fingerprint(self.root), self.before)

    def test_history_is_inert_and_exposes_no_connector_configuration(self):
        project = self.readonly.project()
        self.assertTrue(project["project"]["read_only"])
        detail = self.readonly.run("001_crest")
        self.assertIn("CREST TERMINATED NORMALLY", detail["logs"]["0"])
        self.assertFalse(any(detail["actions"].values()))
        self.assertEqual(self.transport.query_log, [])
        exported = json.dumps([project, detail])
        for private in ("bitvise_profile", "submitted_dir", self.record["submitted_dir"], "working_files"):
            self.assertNotIn(private, exported)
        with tempfile.TemporaryDirectory() as missing:
            with self.assertRaises(WorkbenchError):
                ReadOnlyTrialService(missing, transport=self.transport)
            self.assertEqual(list(Path(missing).iterdir()), [])

    def test_live_job_and_log_are_exact_and_do_not_modify_history(self):
        result = self.readonly.live_status("001_crest")
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["rows"][0]["state"], "COMPLETED")
        log = self.readonly.live_log("001_crest", "0")
        self.assertEqual(log["status"], "ok")
        self.assertIn("CREST TERMINATED NORMALLY", log["text"])
        self.assertNotIn(self.record["submitted_dir"], log["text"])
        self.assertEqual([item[0] for item in self.transport.query_log], ["status", "status", "logs"])
        self.assertTrue(all(item[1] == self.record["slurm_job_id"] for item in self.transport.query_log[:2]))

    def test_refresh_failure_and_mismatched_workdir_keep_local_evidence(self):
        cached = self.readonly.run("001_crest")
        self.transport.offline = True
        failed = self.readonly.live_status("001_crest")
        self.assertEqual(failed["status"], "unavailable")
        self.assertNotIn("private connector", json.dumps(failed))
        self.assertEqual(self.readonly.run("001_crest"), cached)
        self.transport.offline = False
        self.transport.mismatch = True
        self.assertEqual(self.readonly.live_log("001_crest", "0")["status"], "unverified")
        self.assertNotIn("logs", [item[0] for item in self.transport.query_log])
        with self.assertRaises(ValueError):
            self.readonly.live_log("001_crest", "../0")

    def test_http_rejects_every_change_and_demo_never_queries_real(self):
        def server(service):
            http = ThreadingHTTPServer(("127.0.0.1", 0), BaseHTTPRequestHandler)
            self.addCleanup(http.server_close)
            port = http.server_address[1]
            http.RequestHandlerClass = handler_for(service, port, {})
            threading.Thread(target=http.serve_forever, daemon=True).start()
            self.addCleanup(http.shutdown)
            conn = HTTPConnection("127.0.0.1", port, timeout=5)
            self.addCleanup(conn.close)
            return conn, {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"}

        conn, headers = server(self.readonly)
        for route in POST_ROUTES | {"upload", "download", "notify_agent", "submit"}:
            conn.request("POST", "/api/" + route, "{}", headers)
            response = conn.getresponse()
            self.assertEqual(response.status, 403, route)
            response.read()
        conn.request("GET", "/api/live_status?id=001_crest&job_id=42")
        response = conn.getresponse()
        self.assertEqual(response.status, 400)
        response.read()
        self.assertEqual(self.transport.query_log, [])
        with tempfile.TemporaryDirectory() as temp:
            demo, demo_headers = server(TrialService(temp, localized_preview=True))
            demo.request("GET", "/api/live_status?id=001_crest")
            response = demo.getresponse()
            self.assertEqual(response.status, 404)
            response.read()
            demo.request("POST", "/api/reset", "{}", demo_headers)
            response = demo.getresponse()
            self.assertEqual(response.status, 200)
            response.read()

    def test_exact_bitvise_query_uses_no_queue_enumeration(self):
        class Capture(BitviseSlurm):
            def _must(self, script, action, timeout=45):
                self.script = script
                return "A|12345|COMPLETED|0:0|/demo/run\nA|99999|FAILED|1:0|/unrelated"

        transport = Capture("disabled", "disabled", "disabled")
        self.assertEqual(set(transport.known_status("12345")), {"12345"})
        self.assertIn("--jobs=12345", transport.script)
        self.assertIn("-j 12345", transport.script)
        with self.assertRaises(ValueError):
            transport.known_status("12345,99999")
