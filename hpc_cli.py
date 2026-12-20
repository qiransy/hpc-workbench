"""Agent entry point. GUI handles human approvals; this CLI can submit exact approved revisions."""

import argparse
import json
import sys
from pathlib import Path

from hpc_core import SCRIPT, Workbench, WorkbenchError
from hpc_slurm import RemoteError, relpath
from hpc_trial_policy import DesktopSubmissionWorkbench, PolicyReviewRequired


def emit(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def make_parser():
    p = argparse.ArgumentParser(description="HPC Workbench Agent 入口")
    p.add_argument("--json", action="store_true", help="命令默认输出 JSON")
    sub = p.add_subparsers(dest="command", required=True)

    def add(name):
        q = sub.add_parser(name)
        q.add_argument("--project", required=True)
        q.add_argument("--json", action="store_true", help=argparse.SUPPRESS)
        return q

    init = add("init")
    init.add_argument("--remote-root", required=True)
    for name in ("name", "sexec", "sftpc", "profile"):
        init.add_argument("--" + name)

    draft = add("draft")
    draft.add_argument("--stage", required=True)
    draft.add_argument("--script", type=Path, required=True)
    draft.add_argument("--input-root", type=Path)
    draft.add_argument("--inputs", nargs="+", type=Path, default=[])
    draft.add_argument("--task", action="append", default=[], help="编号=相对输入路径[,相对输出路径]")
    draft.add_argument("--parent")
    draft.add_argument("--question", action="append", default=[])
    draft.add_argument("--note", default="")
    draft.add_argument("--batch-id", help="项目内显式声明的构象批次编号")
    draft.add_argument("--purpose", help="本批实际计算目的，与软件名称无关")
    draft.add_argument("--actor", choices=("codex", "gemini", "agent"), default="agent")
    draft.add_argument("--steps", type=Path, help="列出实际流程步骤的 JSON 文件")
    draft.add_argument("--origin-provider", choices=("codex", "antigravity"))
    draft.add_argument("--origin-conversation")
    draft.add_argument("--revises-event")

    imported = add("import-remote")
    imported.add_argument("--stage", required=True)
    imported.add_argument("--remote-dir", required=True)
    imported.add_argument("--script", default="submit.slurm")
    imported.add_argument("--note", default="")
    imported.add_argument("--task", action="append", default=[])
    imported.add_argument("--parent")
    imported.add_argument("--question", action="append", default=[])
    imported.add_argument("--actor", choices=("codex", "gemini", "agent"), default="agent")

    adopt = add("adopt")
    adopt.add_argument("--job-id", required=True)
    adopt.add_argument("--remote-dir", required=True)
    adopt.add_argument("--script", default="submit.slurm")
    adopt.add_argument("--note", default="")
    adopt.add_argument("--stage", default="Other")

    for name in ("test-connection", "list", "grants", "auto-policy"):
        add(name)
    advance = add("advance-stage")
    advance.add_argument("--parent", required=True)
    advance.add_argument("--step", required=True)
    advance.add_argument("--stage", required=True)
    advance.add_argument("--script", type=Path, required=True)
    advance.add_argument("--snapshot", required=True)
    advance.add_argument("--artifact", action="append", required=True, help="inputs/目标路径=结果相对路径")
    advance.add_argument("--input-root", type=Path)
    advance.add_argument("--inputs", nargs="+", type=Path, default=[])
    advance.add_argument("--task", action="append", default=[])
    advance.add_argument("--actor", choices=("codex", "gemini", "agent"), default="agent")
    advance.add_argument("--steps", type=Path, help="从已核验产物开启新流程时声明步骤")
    advance.add_argument("--origin-provider", choices=("codex", "antigravity"))
    advance.add_argument("--origin-conversation")
    for name in ("status", "show", "reconcile", "tail", "download", "submit", "submit-auto"):
        q = add(name)
        q.add_argument("--run", required=name != "status")
        if name == "tail":
            q.add_argument("--task", default="0")
            q.add_argument("--lines", type=int, default=80)
        if name == "download":
            q.add_argument("--include-large", action="store_true")
            q.add_argument("--include-binary", action="store_true")
        if name == "submit":
            q.add_argument("--grant", required=True)
        if name in {"submit", "submit-auto"}:
            q.add_argument("--revision", required=True)
            q.add_argument("--hash", required=True)
            q.add_argument("--actor", choices=("codex", "gemini", "agent"), default="agent")
    return p


def inputs(a):
    files = {SCRIPT: a.script.read_bytes()}
    root = a.input_root.resolve() if a.input_root else None
    for item in a.inputs:
        item = item.resolve()
        paths = sorted(item.rglob("*")) if item.is_dir() else [item]
        for path in paths:
            if path.is_symlink():
                raise WorkbenchError(f"请选择实际输入文件：{path.name}")
            if not path.is_file():
                if path == item:
                    raise WorkbenchError(f"找不到输入文件：{path.name}")
                continue
            base = root or item.parent
            name = relpath(path.relative_to(base).as_posix())
            if name in files:
                raise WorkbenchError(f"输入文件名重复：{name}")
            files[name] = path.read_bytes()
    return files


def mappings(rows):
    result = {}
    for row in rows:
        identifier, delim, files = row.partition("=")
        path, _, output = files.partition(",")
        if not delim or not identifier.isdigit() or not path or identifier in result:
            raise WorkbenchError("--task 格式为 7=inputs/opt_007.gjf[,logs/opt_007.log]。")
        result[identifier] = {"input_rel": relpath(path), "output_rel": relpath(output) if output else ""}
    return result


def compact(record):
    return {key: value for key, value in record.items() if key not in {"working_files", "revisions", "logs"}}


def flow_options(args):
    if bool(args.origin_provider) != bool(args.origin_conversation):
        raise WorkbenchError("须同时指定会话提供方与会话标识。")
    origin = (dict(provider=args.origin_provider, conversation_id=args.origin_conversation)
              if args.origin_provider else None)
    steps = json.loads(args.steps.read_text(encoding="utf-8")) if args.steps else None
    return dict(steps=steps, agent_session=origin)


def execute(a):
    if a.command == "init":
        path = Workbench.init(a.project, a.remote_root, a.name, a.sexec, a.sftpc, a.profile)
        return {"project_dir": str(path)}
    work = DesktopSubmissionWorkbench(a.project) if a.command == "submit-auto" else Workbench(a.project)
    if a.command == "draft":
        return compact(work.create_draft(inputs(a), a.stage, a.note, a.actor, a.parent, a.question, mappings(a.task),
                                        **flow_options(a), revises_event=a.revises_event,
                                        batch_id=a.batch_id, purpose=a.purpose))
    if a.command == "import-remote":
        return compact(work.import_remote(a.remote_dir, a.stage, a.script, a.note, a.actor, a.parent, a.question, mappings(a.task)))
    if a.command == "adopt":
        return compact(work.adopt_remote_job(a.job_id, a.remote_dir, a.script, a.note, a.stage))
    if a.command in {"list", "status"}:
        ctx, runs = work.load_project() if a.command == "list" else work.refresh_status([a.run] if a.run else None)
        return dict(project=ctx, runs=[r for r in runs if a.command == "list" or not a.run or r["run_id"] == a.run])
    if a.command == "test-connection":
        return dict(slurm=work.test_connection())
    if a.command == "grants":
        return work.manage_grants("list")
    if a.command == "auto-policy":
        return work.auto_policy()
    if a.command == "show":
        return compact(work.get(a.run))
    if a.command == "reconcile":
        return compact(work.reconcile_submit(a.run))
    if a.command == "tail":
        return dict(run=a.run, task=a.task, log=work.fetch_log_tail(a.run, a.task, a.lines))
    if a.command == "download":
        return work.download_results(a.run, a.include_large, a.include_binary)
    if a.command == "submit":
        return compact(work.approve_and_submit(a.run, a.revision, a.hash, grant_id=a.grant, actor=a.actor))
    if a.command == "submit-auto":
        return compact(work.submit_auto(a.run, a.revision, a.hash, actor=a.actor))
    if a.command == "advance-stage":
        pairs = [row.split("=", 1) for row in a.artifact]
        artifacts = dict(pairs)
        if len(artifacts) != len(pairs):
            raise WorkbenchError("接续产物的目标路径不能重复。")
        result = work.advance_stage(a.parent, a.step, a.stage, inputs(a), artifacts,
                                    snapshot=a.snapshot, mapping=mappings(a.task), actor=a.actor, **flow_options(a))
        if result["status"] == "draft":
            result["record"] = compact(result["record"])
        return result
    raise AssertionError(a.command)


def main():
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    args = make_parser().parse_args()
    try:
        result = execute(args)
    except PolicyReviewRequired as exc:
        emit(dict(ok=False, status="manual_review", error=str(exc),
                  changed_files=exc.changed_files, changes=(exc.evidence or {}).get("rows", [])))
        return 1
    except (OSError, ValueError, RemoteError) as exc:
        emit(dict(ok=False, error=str(exc)))
        return 1
    emit(result)
    if isinstance(result, dict) and (result.get("workflow_code") in {"SUBMIT_FAILED", "SUBMIT_UNKNOWN"} or
                                     result.get("status") == "blocked"):
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
