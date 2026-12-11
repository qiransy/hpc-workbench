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


class QueueView:
    def __init__(self, services, reader=read_jobs, clock=time.monotonic):
        # One service is the connection root. Other known projects with the same
        # Bitvise identity may supply exact job-to-directory associations.
        self.services = services
        self.reader = reader
        self.clock = clock
        self.lock = threading.RLock()
        self.selected = next(iter(services), None)
        self.snapshots = {}

    def connections(self):
        return dict(mode="live-readonly", selected=self.selected,
                    connections=[dict(id=k, label=v[0]) for k, v in self.services.items()])

    def connect(self, key):
        with self.lock:
            if key not in self.services:
                raise KeyError(key)
            self.selected = key
            return self.jobs()

    def associations(self, services):
        found = {}
        for label, service in services:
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
                            (label, service, row, task))
            except (OSError, ValueError, KeyError):
                continue
        return {k: v[0] for k, v in found.items() if len(v) == 1}

    def jobs(self):
        with self.lock:
            key = self.selected
            if key is None:
                return dict(connection_id=None, status="disconnected", last_success_at=None,
                            retry_after_seconds=30, jobs=[], error_key="connection_not_configured")
            state = self.snapshots.setdefault(key, dict(next=0, last=None, failures=0, items={}, refs={}))
            if self.clock() >= state["next"]:
                label, service, projects = self.services[key]
                try:
                    history, queue = self.reader(service.transport)
                    matches = self.associations(projects)
                    jobs, refs = {}, {}
                    for jid, row in (history | queue).items():
                        if not JOB.fullmatch(jid) or not re.fullmatch(r"[A-Z_]{1,32}", row["state"]):
                            continue
                        source = "queue" if jid in queue else "history"
                        ref = matches.get((jid, row["workdir"]))
                        if ref:
                            refs[jid] = ref
                        finished = row["state"] not in {"RUNNING", "PENDING", "COMPLETING", "CONFIGURING",
                                                        "SUSPENDED", "RESIZING", "REQUEUED"}
                        confirmed = source == "queue" or finished
                        jobs[jid] = dict(id=jid, scheduler_state=row["state"] if confirmed else "UNKNOWN",
                                         exit_code=row["exit"] if confirmed and EXIT.fullmatch(row["exit"]) else None,
                                         source=source if confirmed else "unconfirmed",
                                         project=dict(label=ref[0], run_id=ref[2]["run_id"]) if ref else None,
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
                    state.update(last=now(), failures=0, items=jobs, refs=refs, pending=pending)
                except (RemoteError, OSError, ValueError):
                    state["failures"] += 1
                state["next"] = self.clock() + min(300, 30 * 2 ** min(state["failures"], 4))
            jobs = sorted(state["items"].values(),
                          key=lambda r: (r["source"] == "queue", tuple(map(int, r["id"].split("_")))), reverse=True)
            return dict(connection_id=key, status="stale" if state["failures"] else "connected",
                        last_success_at=state["last"], retry_after_seconds=max(30, round(state["next"] - self.clock())),
                        jobs=jobs, error_key="connection_unavailable" if state["failures"] else None)

    def detail(self, jid):
        with self.lock:
            state = self.snapshots.get(self.selected)
            if not JOB.fullmatch(jid) or not state or jid not in state["items"]:
                raise KeyError(jid)
            item = dict(state["items"][jid])
            ref = state["refs"].get(jid)
            if not ref or state["failures"]:
                return dict(job=item, log=dict(status="unverified" if not ref else "unavailable",
                                               text="", program_status=item["program_status"]))
            _, service, row, task = ref
        observed = service.live_log(row["run_id"], task["task_id"])
        return dict(job=item, log=dict(status=observed["status"], text=observed.get("text", ""),
                                      program_status=item["program_status"], program_evidence=observed.get("program")))
