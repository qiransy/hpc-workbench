"""Account-scoped Slurm observations for the desktop."""
import re
import threading
import time
from hpc_core import now
from hpc_slurm import RemoteError, parse_status

JOB = re.compile(r"[1-9][0-9]{0,18}(?:_[0-9]{1,8})?")
EXIT = re.compile(r"[0-9]{1,8}:[0-9]{1,8}")
QUEUE_QUERY = """set -eo pipefail
export LC_ALL=C
account=$(id -un)
sacct -X -n -P -u "$account" -S now-7days --format=JobID%120,State%70,ExitCode%30,WorkDir%512 | sed 's/^/A|/'
squeue --me -r -h -o '%i|%T||%Z' | sed 's/^/Q|/'
"""


def read_jobs(transport):
    output = transport._must(QUEUE_QUERY, "查询账号的只读队列", timeout=25)
    # Keep source independent of state: sacct can report RUNNING after queue departure.
    history = parse_status("\n".join(line for line in output.splitlines() if line.startswith("A|")))
    queue = parse_status("\n".join(line for line in output.splitlines() if line.startswith("Q|")))
    return history, queue


def read_registered_history(transport, job_ids):
    ids = ",".join(job_ids)
    if not re.fullmatch(r"[1-9][0-9]{0,18}(?:,[1-9][0-9]{0,18})*", ids):
        raise ValueError("Invalid Slurm allocation IDs")
    query = ('set -eo pipefail\nexport LC_ALL=C\naccount=$(id -un)\n'
             f'sacct -X -n -P -u "$account" -j {ids} '
             "--format=JobID%120,State%70,ExitCode%30,WorkDir%512 | sed 's/^/A|/'")
    return parse_status(transport._must(query, "查询项目历史", timeout=25))


def gaussian_evidence(text):
    """Return only diagnostic lines, never coordinates, command lines or absolute paths."""
    result = dict(status="ok", program_status="unverified", reason_code=None,
                  step=None, max_steps=None, convergence={}, text="")
    endings = list(re.finditer(r"(?im)^[ \t]*(Normal termination of Gaussian|Error termination)\b", text))
    if not endings:
        return result
    last = endings[-1]
    if last[1].lower().startswith("normal"):
        result.update(program_status="succeeded", text=last[1])
        return result
    result.update(program_status="failed", reason_code="gaussian_error")
    section = text[:last.start()]
    section = re.split(r"(?im)^[ \t]*Normal termination of Gaussian", section)[-1]
    limit = re.search(r"(?i)Number of steps exceeded,\s*NStep=\s*(\d+)", section)
    lines = []
    if limit:
        result.update(reason_code="optimization_steps_exceeded", max_steps=int(limit[1]))
        steps = list(re.finditer(r"(?i)Step number\s+(\d+)\s+out of a maximum of\s+(\d+)", section[:limit.start()]))
        if steps:
            step = steps[-1]
            result["step"] = int(step[1])
            lines.append(step[0])
            metrics = re.finditer(
                r"(?im)^[ \t]*(Maximum|RMS)[ \t]+(Force|Displacement)[ \t]+"
                r"(\d+\.\d+)[ \t]+(\d+\.\d+)[ \t]+(YES|NO)\b", section[step.end():limit.start()])
            for metric in metrics:
                key = (metric[1] + "_" + metric[2]).lower()
                result["convergence"][key] = dict(value=float(metric[3]), threshold=float(metric[4]),
                                                   passed=metric[5].upper() == "YES")
                lines.append(metric[0].strip())
        lines.insert(0, limit[0])
    elif re.search(r"(?im)^\s*Convergence failure\b", section):
        result["reason_code"] = "scf_not_converged"
        lines.append("Convergence failure")
    lines.append(last[1])
    result["text"] = "\n".join(lines)
    return result


class QueueView:
    def __init__(self, services, reader=read_jobs, clock=time.monotonic, *,
                 receipts=lambda: (), auto_connect=True, history_reader=None):
        self.services = services
        self.reader = reader
        self.receipts = receipts
        self.history_reader = history_reader
        self.clock = clock
        self.lock = threading.RLock()
        self.selected = next(iter(services), None) if auto_connect else None
        self.connection_epoch = 0
        self.snapshots = {}

    def connections(self):
        with self.lock:
            return dict(mode="live-readonly", selected=self.selected or next(iter(self.services), None),
                        active=self.selected, connection_epoch=self.connection_epoch,
                        connections=[dict(id=k, label=v[0]) for k, v in self.services.items()])

    def connect(self, key):
        with self.lock:
            if key not in self.services:
                raise KeyError(key)
            self.selected = key
            self.connection_epoch += 1
            if key in self.snapshots:
                self.snapshots[key]["next"] = 0
            return self.jobs()

    def disconnect(self):
        with self.lock:
            self.selected = None
            self.connection_epoch += 1
            self.snapshots.clear()
            return self.jobs()

    def associations(self, services):
        found = {}
        for entry in services:
            label, service = entry[:2]
            project_id = entry[2] if len(entry) > 2 else None
            try:
                for row in service.project()["runs"]:
                    raw = service._read_run(row["run_id"])
                    known = service._known_job(raw)
                    if not known:
                        continue
                    jid, workdir = known
                    for task in row["tasks"]:
                        work_id = jid + "_" + task["task_id"] if raw["is_array"] else jid
                        found.setdefault((work_id, workdir), []).append(
                            (label, service, row, task, project_id))
            except (OSError, ValueError, KeyError):
                continue
        return found

    def jobs(self):
        with self.lock:
            key = self.selected
            if key is None:
                return dict(connection_id=None, connection_epoch=self.connection_epoch, status="disconnected",
                            last_success_at=None, queue_last_success_at=None,
                            queue_status="disconnected", history_status="disconnected", history_last_success_at=None,
                            retry_after_seconds=30, jobs=[],
                            error_key=None if self.services else "connection_not_configured")
            state = self.snapshots.setdefault(key, dict(next=0, last=None, failures=0, items={}, refs={}))
            if self.clock() >= state["next"]:
                label, service, projects = self.services[key]
                try:
                    history, queue = self.reader(service.transport)
                    matches = self.associations(projects)
                    direct = [receipt for receipt in self.receipts() if receipt["connection_id"] == key]
                    history_failed = False
                    stale_ids = set()
                    if self.history_reader:
                        missing = set(receipt["id"] for receipt in direct) - history.keys() - queue.keys()
                        parents = sorted({jid.split("_")[0] for jid in missing}, key=int)
                        for start in range(0, len(parents), 40):
                            try:
                                older = self.history_reader(service.transport, parents[start:start + 40])
                                history.update({jid: row for jid, row in older.items() if jid in missing})
                            except (RemoteError, OSError, ValueError):
                                history_failed = True
                                break
                        if history_failed:
                            for receipt in direct:
                                jid = receipt["id"]
                                old = state.get("confirmed", {}).get(jid)
                                if (jid in missing and jid not in history and old
                                        and old["workdir"] == receipt["workdir"]):
                                    history[jid] = old
                                    stale_ids.add(jid)
                    direct_matches = {}
                    for receipt in direct:
                        direct_matches.setdefault((receipt["id"], receipt["workdir"]), []).append(receipt)
                    jobs, refs, confirmed_history, gaussian_dirs = {}, {}, {}, {}
                    for jid, row in (history | queue).items():
                        if not JOB.fullmatch(jid) or not re.fullmatch(r"[A-Z_]{1,32}", row["state"]):
                            continue
                        source = "queue" if jid in queue else "history"
                        assoc_key = (jid, row["workdir"])
                        ledger = matches.get(assoc_key, [])
                        external = direct_matches.get(assoc_key, [])
                        ref = ledger[0] if len(ledger) == 1 and not external else None
                        direct_ref = external[0] if len(external) == 1 and not ledger else None
                        project = direct_ref["project"] if direct_ref else None
                        if (direct_ref and jid not in stale_ids and "_" in jid
                                and direct_ref.get("software") == "gaussian"):
                            gaussian_dirs[jid] = row["workdir"]
                        if ref:
                            refs[jid] = ref
                            project = dict(label=ref[0], run_id=ref[2]["run_id"], id=ref[4])
                        finished = row["state"] not in {"RUNNING", "PENDING", "COMPLETING", "CONFIGURING",
                                                        "SUSPENDED", "RESIZING", "REQUEUED"}
                        confirmed = source == "queue" or finished
                        if source == "history" and finished and project:
                            confirmed_history[jid] = row
                        jobs[jid] = dict(id=jid, scheduler_state=row["state"] if confirmed else "UNKNOWN",
                                         history_stale=jid in stale_ids,
                                         exit_code=row["exit"] if confirmed and EXIT.fullmatch(row["exit"]) else None,
                                         source=source if confirmed else "unconfirmed",
                                         project=project,
                                         program_status=ref[2]["calc_status"] if ref else "unverified")
                    for jid, old in state["items"].items():
                        if jid not in jobs and old["source"] in {"queue", "unconfirmed"}:
                            jobs[jid] = dict(old, scheduler_state="UNKNOWN", source="unconfirmed", exit_code=None)
                    # Bound unresolved observations even on a long-running session.
                    pending = {jid: state.get("pending", {}).get(jid, self.clock()) for jid in jobs
                               if jobs[jid]["source"] == "unconfirmed"}
                    for jid, since in pending.items():
                        if self.clock() - since > 3600:
                            jobs.pop(jid, None)
                    stamp = now()
                    state.update(queue_last=stamp, history_failed=history_failed, confirmed=confirmed_history,
                                 failures=0, items=jobs, refs=refs, pending=pending, gaussian_dirs=gaussian_dirs)
                    if not history_failed:
                        state["last"] = stamp
                except (RemoteError, OSError, ValueError):
                    state["failures"] += 1
                state["next"] = self.clock() + min(300, 30 * 2 ** min(state["failures"], 4))
            jobs = sorted(state["items"].values(),
                          key=lambda r: (r["source"] == "queue", tuple(map(int, r["id"].split("_")))), reverse=True)
            incomplete = state["failures"] or state.get("history_failed")
            history_status = "ok"
            if incomplete:
                history_status = "stale" if state["last"] else "unavailable"
            return dict(connection_id=key, connection_epoch=self.connection_epoch,
                        status="stale" if incomplete else "connected",
                        queue_status="stale" if state["failures"] else "connected",
                        queue_last_success_at=state.get("queue_last"), history_status=history_status,
                        history_last_success_at=state["last"],
                        last_success_at=state["last"], retry_after_seconds=max(30, round(state["next"] - self.clock())),
                        jobs=jobs, error_key="connection_unavailable" if state["failures"] else
                        "history_unavailable" if incomplete else None)

    def detail(self, jid):
        with self.lock:
            epoch = self.connection_epoch
            connection = self.selected
            state = self.snapshots.get(self.selected)
            if not JOB.fullmatch(jid) or not state or jid not in state["items"]:
                raise KeyError(jid)
            item = dict(state["items"][jid])
            ref = state["refs"].get(jid)
            directory = state["gaussian_dirs"].get(jid)
            if (not ref and not directory) or state["failures"]:
                return dict(connection_id=connection, connection_epoch=epoch, job=item,
                            log=dict(status="unavailable" if item["project"] else "unverified",
                                               text="", program_status=item["program_status"]))
            if directory:
                transport = self.services[connection][1].transport
            else:
                _, service, row, task, _ = ref
        if directory:
            log = dict(status="unverified", text="", program_status="unverified")
            current = [r for r in self.receipts() if r["connection_id"] == connection
                       and r["id"] == jid and r["workdir"] == directory]
            if (len(current) == 1 and current[0]["project"] == item["project"]
                    and current[0].get("software") == "gaussian"):
                try:
                    found = transport.gaussian_task_tail(directory, jid.split("_")[1])
                    if found.get("status") == "not_found":
                        log["status"] = "not_found"
                    elif found.get("status") == "ok":
                        log = gaussian_evidence(found["text"])
                        log["candidate"] = found["candidate"]
                        item["program_status"] = log["program_status"]
                except (OSError, RemoteError, ValueError, KeyError):
                    log["status"] = "unavailable"
        else:
            observed = service.live_log(row["run_id"], task["task_id"])
            log = dict(status=observed["status"], text=observed.get("text", ""),
                       program_status=item["program_status"], program_evidence=observed.get("program"))
        with self.lock:
            if epoch != self.connection_epoch:
                raise KeyError(jid)
        return dict(connection_id=connection, connection_epoch=epoch, job=item, log=log)
