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
    def test_project_submission_preflight_and_lost_receipt_do_not_resubmit(self):
        from hpc_trial_integration import TrialService

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            demo = TrialService(root)
            registry = ProjectRegistry(root / "desktop.json", root / "prefs.json", [demo.work.root],
                                       simulation=(demo.work.root, demo.transport))
            view = QueueView(registry.connection_services(), reader=lambda _: ({}, {}), auto_connect=False)
            key = registry.list()["projects"][0]["id"]
            chosen = demo.work.get(demo.demo_cases["CREST"]["fail"])
            data = dict(run_id=chosen["run_id"], revision=chosen["current_rev"], hash=chosen["review_hash"])
            def confirmation():
                review = registry.approval(key, view, "review", data)
                return dict(data, connection_id=review["connection"]["id"],
                            connection_epoch=review["connection_epoch"])
            first = confirmation()
            self.assertEqual(registry.approval(key, view, "approve", first)["error_key"],
                             "approval_connection_required")
            view.connect("simulation")
            self.assertEqual(registry.approval(key, view, "approve", first)["error_key"],
                             "approval_connection_changed")
            confirmed = confirmation()
            self.assertEqual(registry.approval(key, view, "approve", dict(confirmed, connection_id="other"))["error_key"],
                             "approval_connection_changed")
            submit = demo.transport.submit
            check = demo.transport.test_connection
            before = len(demo.transport.jobs)
            def offline():
                raise RemoteError("offline")
            demo.transport.test_connection = offline
            self.assertEqual(registry.approval(key, view, "approve", confirmed)["status"], "offline")
            self.assertEqual(demo.work.get(chosen["run_id"])["attempts"], chosen["attempts"])

            def lost(where, token, seal):
                submit(where, token, seal)
                raise RemoteError("receipt lost")
            demo.transport.test_connection = check
            demo.transport.submit = lost
            result = registry.approval(key, view, "approve", confirmed)
            self.assertEqual(result["workflow_code"], "SUBMIT_UNKNOWN")
            view.disconnect()
            view.connect("simulation")
            self.assertTrue(registry.approval(key, view, "approve", confirmed)["existing"])
            result = registry.approval(key, view, "reconcile", {"run_id": data["run_id"]})
            self.assertEqual(result["workflow_code"], "QUEUED")
            self.assertEqual(len(demo.transport.jobs), before + 1)
            self.assertTrue(any(run["job_id"] == result["job_id"] for run in registry.records(key)["runs"]))

    def test_array_manifest_and_task_input_must_match_before_log_read(self):
        import shlex
        import subprocess
        import sys
        from hpc_slurm import BitviseSlurm

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            inputs = root / "inputs"
            task = root / "task_2"
            inputs.mkdir()
            task.mkdir()
            (inputs / "candidates.txt").write_text("x003\nx010\n")
            (inputs / "x010.gjf").write_text("approved")
            (task / "x010.gjf").write_text("wrong")
            (task / "x010.log").write_text("Error termination")
            (task / "x003.log").write_text("other")
            transport = BitviseSlurm("sexec", "sftpc", "profile")
            def local_read(script, label, timeout):
                args = shlex.split(script)
                self.assertEqual(args[:5], ["python3", "-I", "-B", "-S", "-c"])
                return subprocess.check_output([sys.executable, *args[1:-2], str(root), args[-1]],
                                               text=True, timeout=timeout)
            transport._must = local_read
            self.assertEqual(transport.gaussian_task_tail("/project", "2")["status"], "unverified")
            (task / "x010.gjf").write_text("approved")
            result = transport.gaussian_task_tail("/project", "2")
            self.assertEqual(result["candidate"], "x010")
            self.assertEqual(result["text"], "Error termination")
            (inputs / "candidates.txt").write_text("x003\n../outside\n")
            self.assertEqual(transport.gaussian_task_tail("/project", "2")["status"], "unverified")
            with self.assertRaises(ValueError):
                transport.gaussian_task_tail("/project", "../2")

    def test_direct_gaussian_failure_and_verified_directory(self):
        service = Fixture()
        tail = """ Step number  70 out of a maximum of  70
 Maximum Force 0.0001 0.0004 YES
 RMS Displacement 0.005 0.001 NO
 Optimization stopped.
 -- Number of steps exceeded, NStep= 70
 Error termination request processed by link 9999.
 Error termination via Lnk1e in /private/bin/l9999.exe"""
        calls = []
        service.transport = SimpleNamespace(gaussian_task_tail=lambda directory, task:
            calls.append((directory, task)) or {"status": "ok", "candidate": "x026", "text": tail})
        receipt = dict(connection_id="one", id="71_27", workdir="/scope/run", software="gaussian",
                       project=dict(id="p", label="Project", run_id="71_27"))
        view = QueueView({"one": ("A", service, [])},
                         lambda _: ({"71_27": row("FAILED", "1:0")}, {}), receipts=lambda: [receipt])
        view.jobs()
        detail = view.detail("71_27")
        self.assertEqual(calls, [("/scope/run", "27")])
        self.assertEqual(detail["job"]["program_status"], "failed")
        log = detail["log"]
        self.assertEqual(log["reason_code"], "optimization_steps_exceeded")
        self.assertEqual(log["max_steps"], 70)
        self.assertFalse(log["convergence"]["rms_displacement"]["passed"])
        self.assertIn("Number of steps exceeded", log["text"])
        self.assertNotIn("/private", str(log))
        receipt["workdir"] = "/other"
        self.assertEqual(view.detail("71_27")["log"]["status"], "unverified")
        self.assertEqual(len(calls), 1)

    def test_gaussian_log_does_not_infer_cause_from_exit_code(self):
        from hpc_desktop_queue import gaussian_evidence
        self.assertEqual(gaussian_evidence("Error termination via Lnk1e")["reason_code"], "gaussian_error")
        self.assertEqual(gaussian_evidence("SCF Done: ...")["program_status"], "unverified")
        text = "Number of steps exceeded, NStep= 56\nError termination\nNormal termination of Gaussian 16"
        self.assertEqual(gaussian_evidence(text)["program_status"], "succeeded")

    def test_late_log_is_discarded_after_reconnecting_to_same_account(self):
        service = Fixture()
        view = QueueView({"one": ("A", service, [("A", service)])},
                         lambda _: ({}, {"42": row("RUNNING")}))
        first = view.connect("one")
        def change_connection(run, task):
            view.disconnect()
            view.connect("one")
            return dict(status="ok", text="old")
        service.live_log = change_connection
        with self.assertRaises(KeyError):
            view.detail("42")
        self.assertGreater(view.jobs()["connection_epoch"], first["connection_epoch"])

    def test_history_lookup_covers_more_than_forty_allocations(self):
        calls = []
        def history(_, ids):
            calls.append(len(ids))
            return {jid: row("COMPLETED", "0:0") for jid in ids}
        direct = [dict(connection_id="one", id=str(n), workdir="/scope/run",
                       project=dict(id="a", label="Example", run_id=str(n))) for n in range(1, 42)]
        view = QueueView({"one": ("A", Fixture(), [])}, lambda _: ({}, {}),
                         receipts=lambda: direct, history_reader=history)
        self.assertEqual(len(view.jobs()["jobs"]), 41)
        self.assertEqual(calls, [40, 1])

    def test_receipt_added_after_start_is_visible_offline_and_on_next_poll(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            project = root / "sample"
            project.mkdir()
            registry = ProjectRegistry(root / "desktop.json", root / "prefs.json", [project])
            key = registry.list()["projects"][0]["id"]
            ticks = [0]
            view = QueueView({"one": ("Slurm", Fixture(), [])},
                             lambda _: ({}, {"71_1": row("RUNNING")}), lambda: ticks[0],
                             receipts=registry.receipts)
            self.assertIsNone(view.jobs()["jobs"][0]["project"])
            receipt = dict(project=str(project), job_id="71_1", connection_id="one",
                           workdir="/scope/run", software="crest")
            file = root / "receipts.json"
            file.write_text(json.dumps({"jobs": [receipt, receipt]}))
            self.assertEqual(len(registry.records(key)["runs"]), 1)
            ticks[0] = 31
            self.assertEqual(view.jobs()["jobs"][0]["project"]["id"], key)
            file.write_text('{"jobs":')
            self.assertEqual(len(registry.records(key)["runs"]), 1)
            file.write_text('{"jobs":[]}')
            self.assertEqual(registry.records(key)["runs"], [])

    def test_partial_history_failure_preserves_confirmed_history_and_fresh_queue(self):
        ticks = [0]
        receipt = dict(connection_id="one", id="70", workdir="/scope/run",
                       project=dict(id="sample", label="Example", run_id="70"))
        def history(_, ids):
            self.assertEqual(ids, ["70"])
            if ticks[0] in (0, 62):
                raise RemoteError("unavailable")
            return {"70": row("COMPLETED", "0:0")}
        view = QueueView({"one": ("Slurm", Fixture(), [])},
                         lambda _: ({}, {"71": row("RUNNING")} if ticks[0] == 62 else {}),
                         lambda: ticks[0], receipts=lambda: [receipt], history_reader=history)
        first = view.jobs()
        self.assertEqual(first["history_status"], "unavailable")
        self.assertEqual(first["status"], "stale")
        self.assertIsNone(first["history_last_success_at"])
        ticks[0] = 31
        good = view.jobs()
        ticks[0] = 62
        partial = view.jobs()
        self.assertEqual(partial["history_status"], "stale")
        self.assertEqual(partial["queue_status"], "connected")
        self.assertEqual(partial["history_last_success_at"], good["history_last_success_at"])
        jobs = {job["id"]: job for job in partial["jobs"]}
        self.assertTrue(jobs["70"]["history_stale"])
        self.assertEqual(jobs["71"]["scheduler_state"], "RUNNING")
        ticks[0] = 93
        recovered = view.jobs()
        self.assertEqual(recovered["history_status"], "ok")
        self.assertIsNone(recovered["error_key"])

    def test_manual_disconnect_clears_snapshot_and_stops_remote_reads(self):
        reads = []
        view = QueueView({"one": ("Slurm", Fixture(), [])},
                         lambda _: (reads.append(True) or {}, {"42": row("RUNNING")}),
                         auto_connect=False)
        self.assertEqual(len(view.connect("one")["jobs"]), 1)
        self.assertEqual(view.disconnect()["status"], "disconnected")
        self.assertEqual(view.connections()["selected"], "one")
        self.assertIsNone(view.connections()["active"])
        for _ in range(2):
            snapshot = view.jobs()
            self.assertEqual(snapshot["jobs"], [])
            self.assertIsNone(snapshot["last_success_at"])
        self.assertEqual(len(reads), 1)
        with self.assertRaises(KeyError):
            view.detail("42")
        self.assertEqual(len(view.connect("one")["jobs"]), 1)
        self.assertEqual(len(reads), 2)

    def test_direct_receipt_requires_current_connection_and_exact_workdir(self):
        receipt = dict(connection_id="one", id="71_2", workdir="/project/crest",
                       project=dict(id="cluster", label="Cluster", run_id="71_2"))
        view = QueueView({"one": ("Slurm", Fixture(), []), "two": ("Other", Fixture(), [])},
                         lambda _: ({}, {"71_2": row("RUNNING", workdir="/project/crest"),
                                         "71_3": row("PENDING", workdir="/project/crest")}),
                         receipts=lambda: [receipt], auto_connect=False)
        offline = view.jobs()
        self.assertEqual(offline["status"], "disconnected")
        first = {job["id"]: job for job in view.connect("one")["jobs"]}
        self.assertEqual(first["71_2"]["project"]["id"], "cluster")
        self.assertIsNone(first["71_3"]["project"])
        self.assertEqual(view.detail("71_2")["log"]["status"], "unavailable")
        self.assertTrue(all(job["project"] is None for job in view.connect("two")["jobs"]))
        receipt["workdir"] = "/project/other"
        self.assertTrue(all(job["project"] is None for job in view.connect("one")["jobs"]))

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
                for route in ("connect", "disconnect", "submit", "cancel_job", "batch_approve"):
                    self.assertEqual(get("POST", "/desktop-token/api/" + route, "{}",
                                         {"Origin": "https://example.invalid", "Content-Type": "application/json"})[0], 403)
                self.assertEqual(get("POST", "/desktop-token/api/submit", "{}",
                                     {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"})[0], 403)
                origin = {"Origin": f"http://127.0.0.1:{port}", "Content-Type": "application/json"}
                self.assertEqual(get("POST", "/desktop-token/api/disconnect", '{"id":"one"}', origin)[0], 400)
                status, body = get("POST", "/desktop-token/api/disconnect", "{}", origin)
                self.assertEqual(status, 200)
                self.assertEqual(json.loads(body)["status"], "disconnected")
            finally:
                server.shutdown()


if __name__ == "__main__":
    unittest.main()
