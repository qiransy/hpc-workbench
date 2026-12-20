"""Conservative equivalence of explicitly declared conformer batches.

Only the three Cartesian numbers on each atom line may differ. All other bytes,
including the entire script, paths, atom sequence and supplementary blocks, matter.
"""
from collections import defaultdict
import re

from hpc_core import (SCRIPT, STAGE_PROGRAM, WorkbenchError, directives, grant_bounds,
                      je, manifest, options, sha, xyz_coordinates)
from hpc_science_edit import scientific_preview
from hpc_trial_protocol import route_region

NUMBER = rb"[+-]?(?:[0-9]{1,8}(?:\.[0-9]{0,12})?|\.[0-9]{1,12})"
ATOM = re.compile(rb"[ \t]*[A-Z][a-z]?" + (rb"[ \t]+(" + NUMBER + rb")") * 3 + rb"[ \t]*\r?\n?")


def check(condition, message="无法可靠确认仅有坐标变化，请单独审阅。"):
    if not condition:
        raise WorkbenchError(message)


def masked_geometry(stage, path, data):
    lines = data.splitlines(keepends=True)
    rows = [line.strip() for line in lines]
    lower = path.lower()
    if lower.endswith(".xyz"):
        check(xyz_coordinates(data))
        start, end = 2, len(lines)
    elif stage == "Gaussian" and lower.endswith((".gjf", ".com")):
        check(route_region(data) is not None and b"--link1--" not in data.lower())
        route = next((i for i, s in enumerate(rows) if s.startswith(b"#")), None)
        check(route is not None and all(s.startswith(b"%") for s in rows[:route]))
        title = rows.index(b"", route) + 1
        charge = rows.index(b"", title) + 1
        check(charge > title + 1 and charge < len(rows) and
              re.fullmatch(rb"[+-]?\d+[ \t]+[1-9]\d*", rows[charge]))
        start = charge + 1
        end = rows.index(b"", start)
    elif stage in {"ORCA", "NQCC"} and lower.endswith(".inp"):
        check(not re.search(rb"(?im)^[ \t]*(?:\$new_job|%coords)\b", data))
        markers = [i for i, s in enumerate(rows) if s.startswith(b"*")]
        check(len(markers) == 2)
        header, end = markers
        check(re.fullmatch(rb"\*[ \t]+xyz[ \t]+[+-]?\d+[ \t]+[1-9]\d*", rows[header], re.I)
              and rows[end] == b"*")
        start = header + 1
    else:
        raise WorkbenchError("该输入格式须单独审阅。")
    check(start < end)
    for i in range(start, end):
        m = ATOM.fullmatch(lines[i])
        check(m)
        for n in (3, 2, 1):
            lines[i] = lines[i][:m.start(n)] + b"?" + lines[i][m.end(n):]
    return b"".join(lines), end - start


def resource_summary(script):
    rows, opts = directives(script), options(script)
    check(len(rows) == len(opts) and all(re.fullmatch(r"#SBATCH --[a-z-]+=[A-Za-z0-9_./%,:-]+", r)
                                         for r in rows) and re.fullmatch(r"[\w.-]+", opts.get("--partition", "")),
          "资源声明不明确，请单独审阅。")
    caps = grant_bounds({SCRIPT: script})
    return dict(partition=opts["--partition"], cpus_per_task=caps["max_cpus_per_task"],
                memory=opts["--mem"], time=opts["--time"], array=opts.get("--array"),
                array_tasks=caps["max_array_tasks"])


def fingerprint(run, files):
    batch = run.get("batch")
    check(batch and batch.get("id") and batch.get("purpose"), "此草稿没有声明批次和计算目的。")
    stage = run["stage"]
    check(stage in STAGE_PROGRAM and not run["is_array"] and len(run["tasks"]) == 1)
    path = run["tasks"][0]["input_rel"]
    check(path.startswith("inputs/") and path in files)
    inputs = {p for p in files if p.lower().endswith((".xyz", ".gjf", ".com", ".inp"))}
    if stage in {"ORCA", "NQCC"} and path.lower().endswith(".inp") and len(inputs) == 2:
        # ORCA external XYZ: the driver is immutable and must name the sole XYZ.
        driver = files[path]
        markers = [s.strip() for s in driver.splitlines() if s.strip().startswith(b"*")]
        check(len(markers) == 1 and not re.search(rb"(?im)^[ \t]*(?:\$new_job|%coords)\b", driver))
        match = re.fullmatch(rb"\*[ \t]+xyzfile[ \t]+[+-]?\d+[ \t]+[1-9]\d*[ \t]+([\w.-]+\.xyz)", markers[0], re.I)
        check(match)
        xyz = path.rsplit("/", 1)[0] + "/" + match[1].decode("ascii")
        check(inputs == {path, xyz})
        path = xyz
    else:
        check(inputs == {path})
        check((stage == "CREST" and path.lower().endswith(".xyz"))
              or (stage == "Gaussian" and path.lower().endswith((".gjf", ".com")))
              or (stage in {"ORCA", "NQCC"} and path.lower().endswith(".inp")))
    try:
        masked, atoms = masked_geometry(stage, path, files[path])
    except ValueError as exc:
        raise WorkbenchError("无法识别单一笛卡尔坐标段，请单独审阅。") from exc
    model = manifest({**files, path: masked})
    flow = run.get("flow") or {}
    group = sha(je([batch, stage, flow.get("step_id"), flow.get("steps"), model,
                    run["tasks"][0]["output_rel"]]))
    return dict(group_id=group, atom_count=atoms, resources=resource_summary(files[SCRIPT]),
                coordinate_path=path)


def eligible(run, files):
    check(run["workflow_code"] in {"DRAFT", "PENDING_REVIEW"}
          and run.get("visibility", "visible") == "visible" and not run.get("manual_review_required")
          and not run["questions"] and not run["attempts"] and not run.get("slurm_job_id")
          and run["review_hash"] == run["working_hash"] == sha(je(manifest(files))),
          "批次含已处理、待确认或已变更的版本，请刷新后重新选择。")
    return fingerprint(run, files)


def science_fields(files, stage, text):
    view, _ = scientific_preview(files, stage)
    result = {}
    for entry in view["files"]:
        selected, _ = scientific_preview(files, stage, entry["path"])
        for field in selected["fields"]:
            result[field["id"]] = text(field["value"])
    return result


def group_pending(work, records, pending, text):
    groups = {}
    by_id = {r["run_id"]: r for r in records}
    batches = defaultdict(list)
    for row in pending:
        run = by_id[row["run_id"]]
        batch = run.get("batch", {})
        row.update(stage=run["stage"], batch_id=batch.get("id"), purpose=text(batch.get("purpose")),
                   resources=None, group_id=None)
        try:
            if row["kind"] == "check_receipt":
                continue
            files = work._files(run, run["current_rev"])
            row["resources"] = resource_summary(files[SCRIPT])
            if not batch:
                continue
            meta = eligible(run, files)
            key = meta["group_id"]
            if key not in groups:
                group = dict(**meta, batch_id=batch["id"], purpose=row["purpose"], stage=row["stage"],
                             software=row["software"], run_ids=[], settings=science_fields(files, run["stage"], text))
                groups[key] = group
                batches[batch["id"]].append(group)
            row["group_id"] = key
            groups[key]["run_ids"].append(row["run_id"])
        except (OSError, ValueError, KeyError):
            row["group_id"] = None
    for variants in batches.values():
        variants.sort(key=lambda g: -len(g["run_ids"]))
        # A majority is a comparison baseline only, never authority to submit.
        if len(variants) < 2 or len(variants[0]["run_ids"]) <= sum(len(v["run_ids"]) for v in variants[1:]):
            continue
        base = variants[0]
        for other in variants[1:]:
            changes = []
            for part in ("settings", "resources"):
                for key in sorted(base[part].keys() | other[part].keys()):
                    old, new = base[part].get(key), other[part].get(key)
                    if old != new:
                        changes.append(dict(field=key, before=old, after=new))
            for key in ("stage", "purpose", "coordinate_path", "atom_count"):
                if base[key] != other[key]:
                    changes.append(dict(field=key, before=base[key], after=other[key]))
            other.update(compare_to=base["group_id"], changes=changes)
    return list(groups.values())


def history(records, text):
    rows = []
    for run in records:
        hashes = {r["rev_id"]: r["manifest_sha256"] for r in run.get("revisions", [])}
        intents = {}
        notices = {n["event_id"]: n for n in run.get("notifications", []) if n.get("kind") == "revision_requested"}
        for event in run.get("events", []):
            if event.get("event") == "记录提交意图" and event.get("token"):
                intents[event["token"]] = event
            notice = notices.get(event.get("notification_id"))
            if event.get("decision") == "returned" or (notice and event.get("event") == "退回 Agent"):
                rows.append(dict(run_id=run["run_id"], revision=event.get("revision") or (notice or {}).get("revision"),
                                 hash=event.get("manifest_sha256") or (notice or {}).get("hash"),
                                 at=event["at"], decision="returned", reason=text(event["detail"]), job_id=None))
        for a in run.get("attempts", []):
            decision = a.get("decision")
            if not decision:
                event = intents.get(a.get("token"))
                if not event or event.get("revision") != a["revision"] or event.get("manifest_sha256") != hashes.get(a["revision"]):
                    continue
                if a.get("policy_id") or a.get("grant_id"):
                    decision = "auto"
                elif event.get("actor") == "human":
                    decision = "manual"
                else:
                    continue
            state = {"reserved": "unconfirmed", "unknown": "unconfirmed"}.get(a["outcome"], a["outcome"])
            rows.append(dict(run_id=run["run_id"], revision=a["revision"], hash=hashes.get(a["revision"]),
                             decision=decision, at=a["started_at"], receipt_state=state,
                             policy_id=a.get("policy_id"), rule_id=a.get("policy_rule_id"),
                             group_id=a.get("approval_group"),
                             job_id=str(a["receipt"]).split(";")[0] if state == "accepted" else None))
    return sorted(rows, key=lambda r: r["at"], reverse=True)
