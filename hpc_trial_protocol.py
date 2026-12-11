"""Structured workflow metadata, Gaussian route boundaries, and local failure evidence."""

import json
import re
from functools import lru_cache
from pathlib import Path, PurePosixPath


ROUTE_HEAD = re.compile(rb"[ \t]*#(?:[nNpPtT](?=[ \t]|$)|(?=[ \t]|$))")
LINK_ONE = re.compile(rb"[ \t]*--Link1--[ \t]*", re.I)


@lru_cache
def ui_locale(locale="zh-CN"):
    if not re.fullmatch(r"[a-z]{2,3}(?:-[A-Za-z0-9]{2,8}){0,3}", locale):
        raise ValueError("Unsupported locale.")
    path = Path(__file__).with_name(f"hpc_trial_locale_{locale}.json")
    if not path.is_file():
        raise ValueError("Unsupported locale.")
    return json.loads(path.read_text(encoding="utf-8"))


def route_region(content):
    """Return the byte slices around a single, unambiguous Gaussian route."""
    bom = b"\xef\xbb\xbf" if content.startswith(b"\xef\xbb\xbf") else b""
    raw = content[len(bom):]
    endings = re.findall(rb"\r\n|\r|\n", raw)
    lines = re.split(rb"\r\n|\r|\n", raw)
    if any(LINK_ONE.fullmatch(line) for line in lines):
        return None
    start = 0
    while start < len(lines) and (not lines[start].strip() or re.fullmatch(rb"[ \t]*%[^\s%].*", lines[start])):
        start += 1
    if start >= len(lines) or not ROUTE_HEAD.match(lines[start]):
        return None
    end = start + 1
    while end < len(lines) and lines[end].strip():
        end += 1
    if end >= len(endings):
        return None
    route = b"\n".join(lines[start:end])
    if not valid_route(route):
        return None
    begin_offset = len(bom) + sum(len(lines[i]) + len(endings[i]) for i in range(start))
    end_offset = begin_offset + sum(len(lines[i]) + len(endings[i]) for i in range(start, end))
    return begin_offset, end_offset, endings[start:end], route.decode("ascii")


def valid_route(route):
    lines = route.split(b"\n")
    head = ROUTE_HEAD.match(lines[0])
    return (head is not None and bool((lines[0][head.end():] + b" ".join(lines[1:])).strip())
            and all(line.strip() and re.fullmatch(rb"[\x20-\x7e\t]+", line) for line in lines)
            and not any(line.lstrip().startswith((b"#", b"%")) or LINK_ONE.fullmatch(line) for line in lines[1:]))


def is_gaussian_input(path):
    return PurePosixPath(path).suffix.lower() in {".gjf", ".com"}


def replace_route(content, region, route):
    start, end, endings, original = region
    route = route.replace("\r\n", "\n").replace("\r", "\n")
    try:
        replacement = route.encode("ascii")
    except UnicodeError as exc:
        raise ValueError("Gaussian route 只接受 ASCII 字符。") from exc
    if not valid_route(replacement):
        raise ValueError("请保留合法的 # route 首行，段内不能有空行或第二个控制段。")
    if route == original:
        return content, ""
    block = b"".join(line + endings[min(i, len(endings) - 1)] for i, line in enumerate(replacement.split(b"\n")))
    return content[:start] + block + content[end:], route


def declared_flow(steps, expected_id, stage):
    if type(steps) is not list or not 1 <= len(steps) <= 20:
        raise ValueError("请声明 1 到 20 个实际步骤。")
    normalized = []
    for entry in steps:
        if type(entry) is not dict or set(entry) != {"id", "label", "program"}:
            raise ValueError("每个步骤须声明 id、label 和 program。")
        key, label, program = entry["id"], entry["label"], entry["program"]
        if (not isinstance(key, str) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", key) or
                not isinstance(label, str) or not 1 <= len(label.strip()) <= 80 or not label.isprintable() or
                not isinstance(program, str) or program not in {"CREST", "Gaussian", "ORCA", "NQCC"}):
            raise ValueError("步骤需有唯一标识、可显示标题和有效程序。")
        normalized.append({"id": key, "label": label.strip(), "program": program})
    if len({step["id"] for step in normalized}) != len(normalized):
        raise ValueError("流程步骤标识不能重复。")
    if normalized[0]["program"] != stage or (expected_id is not None and normalized[0]["id"] != expected_id):
        raise ValueError("初始草稿必须对应已声明的第一步。")
    return normalized


SCHEDULER_FAILURES = {"TIMEOUT", "OUT_OF_MEMORY", "NODE_FAIL", "FAILED", "BOOT_FAIL",
                      "PREEMPTED", "DEADLINE", "REVOKED", "SPECIAL_EXIT"}


def log_failure_reason(log):
    if "HPCWB_INPUT_VERIFICATION_FAILED" in log:
        return "failure.input_verification"
    if re.search(r"(?i)convergence failure|scf(?: convergence)? (?:not converged|failed)|scf.*did not converge", log):
        return "failure.scf"
    return "failure.program_exit"


def calculation_view(run, terminal):
    strings = ui_locale()
    def result(status, reason="", failures=()):
        label_key = f"calculation.{status}"
        return dict(status=status, label_key=label_key, label=strings[label_key], reason=reason, failures=list(failures))

    statuses = [task.get("slurm_state") for task in run["tasks"]]
    failures = []
    for task in run["tasks"]:
        state = task.get("slurm_state")
        key = (task.get("failure_reason_key", "failure.program_exit") if task.get("program_failed") else
               f"failure.scheduler.{state}" if state in SCHEDULER_FAILURES else None)
        if key:
            failures.append({"task_id": task["task_id"], "reason": strings[key], "reason_key": key,
                             "source": "program" if task.get("program_failed") else "scheduler",
                             "log": task.get("log_evidence")})
    if failures:
        return result("failed", "；".join(dict.fromkeys(row["reason"] for row in failures)), failures)
    if not run.get("slurm_job_id"):
        return result("not_started")
    if statuses and all(state in terminal for state in statuses):
        if "CANCELLED" in statuses:
            return result("cancelled")
        if all(t["scheduler"] == "COMPLETED (0:0)" and t.get("program_failed") is False
               and t.get("log_evidence") and t["program"].endswith("正常结束") for t in run["tasks"]):
            return result("succeeded")
        return result("unverified")
    return result("running")
