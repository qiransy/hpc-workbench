"""Desktop summaries, independent of UI language and free of raw verification records."""
from collections import Counter
import re

from hpc_core import EDITABLE, TERMINAL, STAGE_PROGRAM
from hpc_trial_protocol import SCHEDULER_FAILURES


RUNNING = {"RUNNING", "COMPLETING", "RESIZING"}
QUEUED = {"CONFIGURING", "PENDING", "REQUEUED"}
UNCONFIRMED = {"SUBMIT_UNKNOWN", "SUBMITTING"}
INACTIVE = {"REVISION_REQ", "VOIDED", "SUPERSEDED"}


def program_for_task(task, job_id):
    evidence = task.get("log_evidence") or {}
    if job_id and evidence.get("job_id") == job_id:
        if task.get("program_failed") is True:
            return "failed"
        if task.get("program_failed") is False and task.get("program", "").endswith("正常结束"):
            return "succeeded"
    return "unverified"


def display_status(scheduler, program, exit_code=None):
    if scheduler == "CANCELLED":
        return "cancelled"
    if program == "failed":
        return "program_failed"
    if scheduler in SCHEDULER_FAILURES or (scheduler == "COMPLETED" and exit_code not in (None, "0:0")):
        return "scheduler_failed"
    if scheduler == "COMPLETED":
        return "succeeded" if program == "succeeded" else "completed_unverified"
    if scheduler in QUEUED:
        return "queued"
    if scheduler in RUNNING:
        return "running"
    return "unknown"


def progress(items):
    states = Counter(item["status"] for item in items)
    return dict(total=len(items), done=sum(item["scheduler_state"] in TERMINAL for item in items),
                running=states["running"], queued=states["queued"], succeeded=states["succeeded"],
                failed=states["program_failed"] + states["scheduler_failed"],
                cancelled=states["cancelled"], completed_unverified=states["completed_unverified"],
                unknown=states["unknown"])


def batches(jobs):
    """Count observed array members only. Never group by display name."""
    groups = {}
    for job in jobs:
        parent, sep, _ = job["id"].partition("_")
        if sep and job["project"]:
            key = (job["project"].get("id"), parent, job["software"])
            groups.setdefault(key, []).append(job)
    return [dict(project_id=pid, array_id=parent, software=software, **progress(items),
                 job_ids=[item["id"] for item in items],
                 reasons=dict(Counter(item["reason_code"] for item in items if item.get("reason_code"))))
            for (pid, parent, software), items in groups.items()]


def step_title(run, text):
    flow = run.get("flow") or {}
    return next((text(s["label"]) for s in flow.get("steps", []) if s["id"] == flow.get("step_id")), "")


def decision(code):
    if code in UNCONFIRMED:
        return "check_receipt"
    if code in EDITABLE - INACTIVE:
        return {"NEEDS_INPUT": "confirm_input", "SUBMIT_FAILED": "submission_failed"}.get(code, "review")
    return None


def pending_rows(records, text):
    return [dict(run_id=r["run_id"], software=STAGE_PROGRAM.get(r["stage"], "Other"),
                 workflow_code=r["workflow_code"], current_rev=r["current_rev"], review_hash=r["review_hash"],
                 questions=[text(q) for q in r.get("questions", [])], note=text(r.get("note")),
                 kind=decision(r["workflow_code"]))
            for r in records if r.get("visibility", "visible") == "visible" and decision(r["workflow_code"])]


def saved_state(record):
    """A mixed queue of running and waiting tasks is not a partial failure."""
    states = {t.get("slurm_state") for t in record["tasks"]} - {None, ""}
    if len(states) == 1:
        return next(iter(states))
    if states & SCHEDULER_FAILURES:
        return "PARTIAL_FAIL"
    if states & RUNNING:
        return "RUNNING"
    if states & QUEUED:
        return "PENDING"
    if states or record["workflow_code"] in UNCONFIRMED:
        return "UNKNOWN"
    return {"QUEUED": "PENDING", "RUNNING": "RUNNING"}.get(
        record["workflow_code"], "UNKNOWN" if record.get("slurm_job_id") else "NOT_SUBMITTED")


def history_row(run):
    jid = run.get("slurm_job_id")
    if not isinstance(jid, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", jid):
        jid = None
    scheduler = saved_state(run)
    programs = {program_for_task(t, jid) for t in run["tasks"]}
    program = "succeeded" if programs == {"succeeded"} else "unverified"
    if "failed" in programs:
        program = "failed"
    result = display_status(scheduler, program)
    if scheduler == "PARTIAL_FAIL" and program != "failed":
        result = "scheduler_failed"
    calc = {"program_failed": "failed", "scheduler_failed": "failed", "completed_unverified": "unverified",
            "queued": "not_started"}.get(result, result)
    return dict(run_id=run["run_id"], software=STAGE_PROGRAM.get(run["stage"], "Other"), slurm_job_id=jid,
                workflow_code=run["workflow_code"], slurm_state_code=scheduler, job_id=jid,
                program_status=program, status=result, calc_status=calc if jid else "not_started")


def local_overview(records, text):
    """Read-only saved progress. No assumptions about undeclared steps."""
    overview = dict(source="local", decisions=[], active=[], recent_results=[], workflows=[])
    flows = {}
    for run in records:
        code = run["workflow_code"]
        if run.get("visibility", "visible") != "visible" or code in INACTIVE:
            continue
        jid = run.get("slurm_job_id")
        if not isinstance(jid, str) or not re.fullmatch(r"[1-9][0-9]{0,18}(?:_[0-9]{1,8})?", jid):
            jid = None
        facts, failures = [], []
        for task in run["tasks"]:
            scheduler = task.get("slurm_state") or ("PENDING" if code == "QUEUED" else "UNKNOWN")
            state = display_status(scheduler, program_for_task(task, jid))
            facts.append(dict(scheduler_state=scheduler, status=state))
            if state == "program_failed":
                reason = task.get("failure_reason_key")
                failures.append(reason if reason in {"failure.scf", "failure.input_verification"}
                                else "failure.program_exit")
            elif state == "scheduler_failed":
                failures.append("failure.scheduler." + scheduler)
        counts = progress(facts)
        card = dict(run_id=run["run_id"], job_id=jid, software=STAGE_PROGRAM.get(run["stage"], "Other"),
                    title=step_title(run, text) or text(run.get("batch", {}).get("purpose")) or text(run.get("note")),
                    progress=counts,
                    workflow_code=code, updated_at=text(run.get("updated_at")))
        kind = decision(code)
        if kind or counts["failed"]:
            overview["decisions"].append(dict(card, kind=kind or "investigate"))
        if jid and facts:
            if counts["done"] == counts["total"]:
                overview["recent_results"].append(card)
            elif counts["running"] or counts["queued"] or code in {"RUNNING", "CANCEL_REQUESTED"}:
                overview["active"].append(card)
        flow = run.get("flow")
        if flow:
            # Records arrive newest first. A revision takes precedence over its parent.
            steps = flows.setdefault(flow["flow_id"], {
                s["id"]: dict(step_id=s["id"], title=text(s["label"]), software=STAGE_PROGRAM.get(s["program"], "Other"))
                for s in flow["steps"]})
            step = steps.get(flow["step_id"])
            if step is not None and "run" not in step:
                step["run"] = card
                handoff = run.get("handoff") or {}
                if handoff.get("parent_run_id") and handoff.get("artifacts"):
                    step["input_source"] = dict(kind="upstream", run_id=handoff["parent_run_id"],
                                                files=[text(v["source"]) for v in handoff["artifacts"].values()])
                elif run.get("input_structures"):
                    step["input_source"] = dict(kind="input", files=[text(n) for n in run["input_structures"]])
                if failures:
                    step["failure_summary"] = dict(Counter(failures))
    for flow_id, steps in flows.items():
        blocked = False
        for step in steps.values():
            run = step.get("run")
            if run:
                counts = run["progress"]
                blocked = blocked or bool(counts["failed"] or counts["cancelled"])
            step["blocked"] = not run and blocked
        overview["workflows"].append(dict(workflow_id=text(flow_id), steps=list(steps.values())))
    overview["recent_results"].sort(key=lambda r: r["updated_at"], reverse=True)
    overview["recent_results"] = overview["recent_results"][:10]
    return overview
