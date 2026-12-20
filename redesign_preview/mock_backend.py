"""Offline in-memory mock backend for HPC Workbench Round-2 UI prototype.

Strictly offline: uses only synthetic mock data and never reads real project
directories, credentials, or touches remote SSH/Slurm.
"""

from __future__ import annotations

import copy
import difflib
import hashlib
import json
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone


SCRIPT = "scripts/submit.slurm"
AGENTS = {"agent", "codex", "gemini"}
STAGE_PROGRAM = {"CREST": "CREST", "Gaussian": "Gaussian", "ORCA": "ORCA", "NQCC": "ORCA"}
EDITABLE = {"DRAFT", "PENDING_REVIEW", "NEEDS_INPUT", "REVISION_REQ", "SUBMIT_FAILED"}
ACTIVE = {"QUEUED", "RUNNING", "CANCEL_REQUESTED"}
TERMINAL = {
    "COMPLETED",
    "FAILED",
    "CANCELLED",
    "TIMEOUT",
    "OUT_OF_MEMORY",
    "NODE_FAIL",
    "BOOT_FAIL",
    "PREEMPTED",
    "DEADLINE",
    "REVOKED",
    "SPECIAL_EXIT",
}


class MockWorkbenchError(ValueError):
    pass


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _ts_offset(minutes: int) -> str:
    return (datetime(2026, 12, 8, 2, 0, tzinfo=timezone.utc) + timedelta(minutes=minutes)).isoformat(
        timespec="seconds"
    )


def _je(value) -> bytes:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, indent=2).encode("utf-8")


def _sha(data: bytes | str) -> str:
    raw = data.encode("utf-8") if isinstance(data, str) else data
    return hashlib.sha256(raw).hexdigest()


def _manifest(files: dict[str, bytes]) -> dict:
    return {name: {"bytes": len(data), "sha256": _sha(data)} for name, data in sorted(files.items())}


def _bundle_hash(files: dict[str, bytes]) -> str:
    return _sha(_je(_manifest(files)))


def _text_files(files: dict[str, bytes]) -> dict[str, str]:
    return {k: v.decode("utf-8", errors="replace") for k, v in files.items()}


def _relpath(path: str) -> str:
    if not isinstance(path, str) or not path or len(path) > 500:
        raise MockWorkbenchError("Invalid relative path")
    parts = path.split("/")
    if any(not re.fullmatch(r"[A-Za-z0-9_.-]+", p) or p in {".", ".."} for p in parts):
        raise MockWorkbenchError(f"Non-portable path: {path}")
    return "/".join(parts)


def _xyz_coordinates(data: bytes) -> bool:
    lines = data.splitlines()
    if len(lines) < 3 or not re.fullmatch(rb"[1-9][0-9]{0,5}", lines[0]) or lines[1]:
        return False
    number = rb"[+-]?(?:\d{1,8}(?:\.\d{0,12})?|\.\d{1,12})"
    atom = rb"[A-Z][a-z]?" + (rb"[ \t]+" + number) * 3
    return len(lines) == int(lines[0]) + 2 and all(re.fullmatch(atom, row) for row in lines[2:])


def _make_script(job: str, cpus=12, mem="32G", wall="24:00:00", part="demo_cpu", array: str | None = None, body="") -> bytes:
    lines = [
        "#!/bin/bash",
        f"#SBATCH --job-name={job}",
        f"#SBATCH --partition={part}",
        "#SBATCH --nodes=1",
        "#SBATCH --ntasks=1",
        f"#SBATCH --cpus-per-task={cpus}",
        f"#SBATCH --mem={mem}",
        f"#SBATCH --time={wall}",
    ]
    if array:
        lines.append(f"#SBATCH --array={array}")
        lines.append("#SBATCH --output=slurm-%A_%a.out")
        lines.append("#SBATCH --error=slurm-%A_%a.err")
    else:
        lines.append("#SBATCH --output=slurm-%j.out")
        lines.append("#SBATCH --error=slurm-%j.err")
    lines.extend(["", body.rstrip("\n"), ""])
    return "\n".join(lines).encode("utf-8")


XYZ_MONOMER = (
    "5\n\n"
    "O     1.380000     0.002000    -0.233000\n"
    "N    -1.455000    -0.002000     0.203000\n"
    "C    -0.741000     1.189000    -0.231000\n"
    "C    -0.737000    -1.191000    -0.231000\n"
    "H    -1.523000    -0.002000     1.218000\n"
).encode("utf-8")

XYZ_CLUSTER = (
    "6\n\n"
    "O     1.380000     0.002000    -0.233000\n"
    "N    -1.455000    -0.002000     0.203000\n"
    "C    -0.741000     1.189000    -0.231000\n"
    "C    -0.737000    -1.191000    -0.231000\n"
    "O    -3.120000     0.150000     1.420000\n"
    "H    -2.340000     0.060000     1.010000\n"
).encode("utf-8")

XYZ_IODINE = (
    "5\n\n"
    "I     0.000000     0.000000     0.000000\n"
    "H     0.000000     0.000000     1.610000\n"
    "O     0.000000     0.000000     3.210000\n"
    "H     0.000000     0.760000     3.790000\n"
    "H     0.000000    -0.760000     3.790000\n"
).encode("utf-8")

GAUSSIAN_GJF_TPL = (
    "%mem=25GB\n"
    "%nprocshared=12\n"
    "#p opt=(maxcycle=300) freq RB3LYP/def2TZVP EmpiricalDispersion=GD3BJ output=pickett\n\n"
    "sample cluster conformer\n\n"
    "0 1\n"
    "O      1.380000     0.002000    -0.233000\n"
    "N     -1.455000    -0.002000     0.203000\n"
    "C     -0.741000     1.189000    -0.231000\n"
    "C     -0.737000    -1.191000    -0.231000\n"
    "O     -3.120000     0.150000     1.420000\n"
    "H     -2.340000     0.060000     1.010000\n\n"
).encode("utf-8")

ORCA_INP_TPL = (
    "! B3LYP def2-TZVP TightSCF\n"
    "%pal nprocs 16 end\n"
    "%elprop\n"
    "  Quadrupole false\n"
    "end\n"
    "* xyz 0 1\n"
    "O      1.380000     0.002000    -0.233000\n"
    "N     -1.455000    -0.002000     0.203000\n"
    "O     -3.120000     0.150000     1.420000\n"
    "*\n"
).encode("utf-8")

ORCA_COMPOUND_INP = (
    "%compound \"custom_multi_step.cmp\"\n"
    "%pal nprocs 16 end\n"
    "* xyz 0 1\n"
    "I      0.000000     0.000000     0.000000\n"
    "O      0.000000     0.000000     3.210000\n"
    "*\n"
).encode("utf-8")

CREST_CFG_TPL = (
    "# CREST calculation control (coordinates locked separately)\n"
    "level = gfn2\n"
    "ewin = 6.0\n"
    "nci_mode = true\n"
    "speed_mode = normal\n"
).encode("utf-8")


# ---- Software-Specific Calculation Parameter Quick-Edit Engine ----


def _parse_gaussian_quick(files: dict[str, bytes]):
    target = next((k for k in sorted(files) if k.startswith("inputs/") and k.lower().endswith(".gjf")), None)
    if not target:
        return None
    text = files[target].decode("utf-8", errors="replace")
    lines = text.splitlines(keepends=True)
    route_idx = next((i for i, l in enumerate(lines) if l.lstrip().startswith("#")), None)
    if route_idx is None:
        return None
    route = lines[route_idx].strip()
    m_method = re.search(r"\b(RB3LYP|UB3LYP|B3LYP|wB97XD|M062X|B2PLYP)/([A-Za-z0-9+(),*-]+)", route)
    if not m_method:
        return None
    functional, basis = m_method.group(1), m_method.group(2)
    m_disp = re.search(r"EmpiricalDispersion=(\S+)", route)
    dispersion = m_disp.group(1) if m_disp else "none"
    if "opt=(tight,maxcycle=300) freq" in route:
        job_type = "opt=(tight,maxcycle=300) freq"
    elif "opt=(maxcycle=300) freq" in route:
        job_type = "opt=(maxcycle=300) freq"
    elif re.search(r"\bopt\b.*\bfreq\b", route):
        job_type = "opt freq"
    elif re.search(r"\bsp\b", route):
        job_type = "sp"
    else:
        return None
    output_pickett = "true" if "output=pickett" in route.lower() else "false"
    fields = [
        {
            "key": "functional",
            "label_key": "quickEdit.field.g16_functional",
            "hint_key": "quickEdit.field.g16_functional_hint",
            "control": "select",
            "options": ["RB3LYP", "wB97XD", "M062X", "B2PLYP"],
            "value": functional,
        },
        {
            "key": "basis",
            "label_key": "quickEdit.field.g16_basis",
            "hint_key": "quickEdit.field.g16_basis_hint",
            "control": "select",
            "options": ["def2TZVP", "def2TZVPP", "aug-cc-pVTZ", "6-311++G(d,p)"],
            "value": basis,
        },
        {
            "key": "dispersion",
            "label_key": "quickEdit.field.g16_dispersion",
            "hint_key": "quickEdit.field.g16_dispersion_hint",
            "control": "select",
            "options": ["GD3BJ", "GD3", "none"],
            "value": dispersion,
        },
        {
            "key": "job_type",
            "label_key": "quickEdit.field.g16_job_type",
            "hint_key": "quickEdit.field.g16_job_type_hint",
            "control": "select",
            "options": ["opt=(maxcycle=300) freq", "opt freq", "opt=(tight,maxcycle=300) freq", "sp"],
            "value": job_type,
        },
        {
            "key": "output_pickett",
            "label_key": "quickEdit.field.g16_pickett",
            "hint_key": "quickEdit.field.g16_pickett_hint",
            "control": "checkbox",
            "value": output_pickett,
        },
    ]

    def apply(changes: dict[str, str]):
        merged = {f["key"]: f["value"] for f in fields}
        for k, v in changes.items():
            if k not in merged:
                return None
            merged[k] = str(v)
        if merged["functional"] not in {"RB3LYP", "UB3LYP", "B3LYP", "wB97XD", "M062X", "B2PLYP"}:
            raise MockWorkbenchError("Unsupported Gaussian functional")
        parts = ["#p", merged["job_type"], f"{merged['functional']}/{merged['basis']}"]
        if merged["dispersion"] != "none":
            parts.append(f"EmpiricalDispersion={merged['dispersion']}")
        if merged["output_pickett"] == "true":
            parts.append("output=pickett")
        new_lines = list(lines)
        eol = "\n" if lines[route_idx].endswith("\n") else ""
        new_lines[route_idx] = " ".join(parts) + eol
        return target, text, "".join(new_lines)

    return target, fields, apply


def _parse_crest_quick(files: dict[str, bytes]):
    target = "inputs/crest_run.cfg"
    if target not in files:
        return None
    text = files[target].decode("utf-8", errors="replace")
    lines = text.splitlines(keepends=True)
    kv = {}
    kv_idx = {}
    for idx, line in enumerate(lines):
        m = re.match(r"^\s*(level|ewin|nci_mode|speed_mode)\s*=\s*(\S+)\s*$", line)
        if m:
            kv[m.group(1)] = m.group(2)
            kv_idx[m.group(1)] = idx
    if len(kv) < 4:
        return None
    fields = [
        {
            "key": "level",
            "label_key": "quickEdit.field.crest_level",
            "hint_key": "quickEdit.field.crest_level_hint",
            "control": "select",
            "options": ["gfn2", "gfn1", "gfnff"],
            "value": kv["level"],
        },
        {
            "key": "ewin",
            "label_key": "quickEdit.field.crest_ewin",
            "hint_key": "quickEdit.field.crest_ewin_hint",
            "control": "number",
            "min": 0.5,
            "max": 30.0,
            "step": 0.5,
            "value": kv["ewin"],
        },
        {
            "key": "nci_mode",
            "label_key": "quickEdit.field.crest_nci",
            "hint_key": "quickEdit.field.crest_nci_hint",
            "control": "checkbox",
            "value": kv["nci_mode"],
        },
        {
            "key": "speed_mode",
            "label_key": "quickEdit.field.crest_speed",
            "hint_key": "quickEdit.field.crest_speed_hint",
            "control": "select",
            "options": ["normal", "quick", "squick"],
            "value": kv["speed_mode"],
        },
    ]

    def apply(changes: dict[str, str]):
        merged = {f["key"]: f["value"] for f in fields}
        for k, v in changes.items():
            if k not in merged:
                return None
            merged[k] = str(v)
        if not re.fullmatch(r"\d+(?:\.\d+)?", merged["ewin"]):
            raise MockWorkbenchError("ewin must be a positive number (kcal/mol)")
        new_lines = list(lines)
        for k, v in merged.items():
            idx = kv_idx[k]
            eol = "\n" if lines[idx].endswith("\n") else ""
            new_lines[idx] = f"{k} = {v}{eol}"
        return target, text, "".join(new_lines)

    return target, fields, apply


def _parse_orca_quick(files: dict[str, bytes]):
    target = next((k for k in sorted(files) if k.startswith("inputs/") and k.lower().endswith(".inp")), None)
    if not target:
        return None
    text = files[target].decode("utf-8", errors="replace")
    if "%compound" in text.lower():
        return None
    lines = text.splitlines(keepends=True)
    bang_idx = next((i for i, l in enumerate(lines) if l.lstrip().startswith("!")), None)
    if bang_idx is None:
        return None
    tokens = lines[bang_idx].lstrip()[1:].split()
    method_opts = ["B3LYP", "PBE0", "DLPNO-CCSD(T)", "M062X"]
    basis_opts = ["def2-TZVP", "def2-TZVPP", "SARC-DKH-TZVP", "pcJ-2"]
    rel_opts = ["none", "DKH2", "ZORA"]
    scf_opts = ["NormalSCF", "TightSCF", "VeryTightSCF"]

    method = next((t for t in tokens if t in method_opts), None)
    basis = next((t for t in tokens if t in basis_opts), None)
    rel = next((t for t in tokens if t in rel_opts), "none")
    scf = next((t for t in tokens if t in scf_opts), "NormalSCF")
    if not method or not basis:
        return None

    quad_idx = next((i for i, l in enumerate(lines) if re.match(r"^\s*Quadrupole\s+(true|false)\s*$", l, re.I)), None)
    if quad_idx is None:
        return None
    quad_val = "true" if "true" in lines[quad_idx].lower() else "false"

    fields = [
        {
            "key": "method",
            "label_key": "quickEdit.field.orca_method",
            "hint_key": "quickEdit.field.orca_method_hint",
            "control": "select",
            "options": method_opts,
            "value": method,
        },
        {
            "key": "basis",
            "label_key": "quickEdit.field.orca_basis",
            "hint_key": "quickEdit.field.orca_basis_hint",
            "control": "select",
            "options": basis_opts,
            "value": basis,
        },
        {
            "key": "relativity",
            "label_key": "quickEdit.field.orca_relativity",
            "hint_key": "quickEdit.field.orca_relativity_hint",
            "control": "select",
            "options": rel_opts,
            "value": rel,
        },
        {
            "key": "scf_conv",
            "label_key": "quickEdit.field.orca_scf_conv",
            "hint_key": "quickEdit.field.orca_scf_conv_hint",
            "control": "select",
            "options": scf_opts,
            "value": scf,
        },
        {
            "key": "quadrupole",
            "label_key": "quickEdit.field.orca_quadrupole",
            "hint_key": "quickEdit.field.orca_quadrupole_hint",
            "control": "checkbox",
            "value": quad_val,
        },
    ]

    def apply(changes: dict[str, str]):
        merged = {f["key"]: f["value"] for f in fields}
        for k, v in changes.items():
            if k not in merged:
                return None
            merged[k] = str(v)
        new_lines = list(lines)
        parts = ["!", merged["method"], merged["basis"], merged["scf_conv"]]
        if merged["relativity"] != "none":
            parts.append(merged["relativity"])
        eol = "\n" if lines[bang_idx].endswith("\n") else ""
        new_lines[bang_idx] = " ".join(parts) + eol
        q_eol = "\n" if lines[quad_idx].endswith("\n") else ""
        new_lines[quad_idx] = f"  Quadrupole {merged['quadrupole']}{q_eol}"
        return target, text, "".join(new_lines)

    return target, fields, apply


class MockWorkbenchService:
    """Thread-safe offline mock matching Round-2 UI contract requirements."""

    def __init__(self):
        self._lock = threading.RLock()
        self.reset_demo()

    def reset_demo(self):
        with self._lock:
            self._next_job_id = 920500
            self._next_rcpt = 100
            self._context = {
                "schema_version": 2,
                "locale": "zh-CN",
                "project_name": "sample_pair_Demo",
                "project_dir": "<offline-mock>/sample_pair_Demo",
                "remote_root": "/mock/cluster/sample_pair_Demo",
                "bitvise_profile": "<offline-mock>",
                "is_offline": True,
                "last_synced_at": _ts_offset(110),
                "active_grants": [],
            }
            self._snapshots: dict[str, dict[str, dict[str, bytes]]] = {}
            self._runs: dict[str, dict] = {}
            self._seed_demo_data()

    def _register_run(self, run: dict, rev_files: dict[str, dict[str, bytes]], working_files: dict[str, bytes] | None = None):
        rid = run["run_id"]
        revs = []
        for rev_id, files in rev_files.items():
            revs.append(
                dict(
                    rev_id=rev_id,
                    label=rev_id,
                    created_at=run.get("created_at", _ts_offset(0)),
                    manifest_sha256=_bundle_hash(files),
                )
            )
        cur = working_files if working_files is not None else rev_files[run["current_rev"]]
        run["revisions"] = revs
        run["review_hash"] = revs[-1]["manifest_sha256"]
        run["working_hash"] = _bundle_hash(cur)
        self._snapshots[rid] = {
            "revisions": {k: dict(v) for k, v in rev_files.items()},
            "working": dict(cur),
            "results": copy.deepcopy(run.pop("_mock_results", {})),
        }
        self._runs[rid] = run

    def _seed_demo_data(self):
        # 001_crest: Completed CREST monomer
        f001 = {
            SCRIPT: _make_script("sample_crest", cpus=12, mem="16G", wall="06:00:00", body="crest inputs/sample.xyz --gfn2 --ewin 6.0"),
            "inputs/crest_run.cfg": CREST_CFG_TPL,
            "inputs/sample.xyz": XYZ_MONOMER,
        }
        self._register_run(
            {
                "run_id": "001_crest",
                "stage": "CREST",
                "software": "CREST",
                "visibility": "visible",
                "note": "吗啡啉单体 CREST GFN2-xTB 构象搜索（产出 4 构象）",
                "source": "codex",
                "grant": "human_gui",
                "parent_run": "",
                "remote_dir": "/mock/cluster/sample_pair_Demo/001_crest-a101",
                "submitted_dir": "/mock/cluster/sample_pair_Demo/001_crest-a101",
                "workflow_code": "ARCHIVED",
                "slurm_state_code": "COMPLETED",
                "slurm_summary": "1/1 COMPLETED (0:0)",
                "calc_status": "succeeded",
                "calc_summary": "CREST 正常收敛，产出 4 个构象",
                "failure_reason": "",
                "verification_code": "verified",
                "verification_state": "已人工核查 · 4 构象",
                "verified_by_human": True,
                "detail_summary": "CREST 正常退出，4 个构象均已校验。",
                "current_rev": "rev_001",
                "submitted_rev": "rev_001",
                "slurm_job_id": "920101",
                "job_id_raw": "920101",
                "questions": [],
                "human_reply": "",
                "is_array": False,
                "attempts": [{"outcome": "accepted", "receipt": "920101", "revision": "rev_001"}],
                "agent_notification": {"target_actor": "codex", "trigger": None, "status": "none", "receipt_id": None, "sent_at": None, "updated_at": None, "is_simulated": True},
                "tasks": [
                    {
                        "task_id": "0",
                        "label": "#00",
                        "input_rel": "inputs/sample.xyz",
                        "output_rel": "crest.log",
                        "sha": _sha(XYZ_MONOMER)[:8],
                        "scheduler": "COMPLETED (0:0)",
                        "slurm_state": "COMPLETED",
                        "program": "CREST TERMINATED NORMALLY",
                        "calc_status": "succeeded",
                        "verification": "4 构象齐全",
                    }
                ],
                "logs": {"0": "CREST sampling finished: 4 conformers\nCREST TERMINATED NORMALLY\n"},
                "latest_snapshot": "download-a1b2c3d4e5f6",
                "events": [
                    {"at": _ts_offset(5), "actor": "codex", "event": "创建草稿", "detail": "单体 CREST"},
                    {"at": _ts_offset(6), "actor": "human", "event": "提交回执", "detail": "920101", "job_id": "920101"},
                    {"at": _ts_offset(14), "actor": "human", "event": "人工核查", "detail": "确认 4 构象"},
                ],
                "created_at": _ts_offset(5),
                "updated_at": _ts_offset(14),
            },
            {"rev_001": f001},
        )

        # 002_gaussian: Completed Monomer Gaussian
        f002 = {
            SCRIPT: _make_script("sample_monomer_g16", cpus=12, mem="32G", wall="12:00:00", array="0-3", body="g16 < inputs/cluster_000.gjf > cluster_000.log"),
            "inputs/cluster_000.gjf": GAUSSIAN_GJF_TPL,
        }
        self._register_run(
            {
                "run_id": "002_gaussian",
                "stage": "Gaussian",
                "software": "Gaussian",
                "visibility": "visible",
                "note": "吗啡啉单体 B3LYP-D3BJ/def2-TZVP 优化+频率+Pickett",
                "source": "gemini",
                "grant": "human_gui",
                "parent_run": "001_crest",
                "remote_dir": "/mock/cluster/sample_pair_Demo/002_gaussian-b202",
                "submitted_dir": "/mock/cluster/sample_pair_Demo/002_gaussian-b202",
                "workflow_code": "ARCHIVED",
                "slurm_state_code": "COMPLETED",
                "slurm_summary": "4/4 COMPLETED (0:0)",
                "calc_status": "succeeded",
                "calc_summary": "Gaussian 正常退出 · 全部 0 虚频",
                "failure_reason": "",
                "verification_code": "verified",
                "verification_state": "0 虚频 · 已核查 Pickett",
                "verified_by_human": True,
                "detail_summary": "Chair-Eq (x001) 与 Chair-Ax (x000) 正常收敛并核验 Pickett 段。",
                "current_rev": "rev_001",
                "submitted_rev": "rev_001",
                "slurm_job_id": "920205",
                "job_id_raw": "920205",
                "questions": [],
                "human_reply": "",
                "is_array": True,
                "attempts": [{"outcome": "accepted", "receipt": "920205", "revision": "rev_001"}],
                "agent_notification": {"target_actor": "gemini", "trigger": None, "status": "none", "receipt_id": None, "sent_at": None, "updated_at": None, "is_simulated": True},
                "tasks": [
                    {
                        "task_id": str(i),
                        "label": f"#0{i}",
                        "input_rel": "inputs/cluster_000.gjf",
                        "output_rel": f"x00{i}.log",
                        "sha": _sha(GAUSSIAN_GJF_TPL)[:8],
                        "scheduler": "COMPLETED (0:0)",
                        "slurm_state": "COMPLETED",
                        "program": "Normal termination of Gaussian 16",
                        "calc_status": "succeeded",
                        "verification": "0 虚频",
                    }
                    for i in range(4)
                ],
                "logs": {"0": "Frequencies -- 251.23 261.64\nNormal termination of Gaussian 16\n"},
                "latest_snapshot": "download-112233445566",
                "events": [
                    {"at": _ts_offset(20), "actor": "gemini", "event": "创建草稿", "detail": "单体优化"},
                    {"at": _ts_offset(21), "actor": "human", "event": "提交回执", "detail": "920205", "job_id": "920205"},
                    {"at": _ts_offset(35), "actor": "human", "event": "人工核查", "detail": "全部 0 虚频"},
                ],
                "created_at": _ts_offset(20),
                "updated_at": _ts_offset(35),
            },
            {"rev_001": f002},
        )

        # 003_crest: Active running Cluster CREST (only supports separate scancel!)
        f003 = {
            SCRIPT: _make_script("sample_pair_crest", cpus=12, mem="24G", wall="12:00:00", body="crest inputs/sample_pair.xyz --nci --gfn2"),
            "inputs/crest_run.cfg": CREST_CFG_TPL,
            "inputs/sample_pair.xyz": XYZ_CLUSTER,
        }
        self._register_run(
            {
                "run_id": "003_crest",
                "stage": "CREST",
                "software": "CREST",
                "visibility": "visible",
                "note": "sample_pair 1:1 复合物 CREST -nci 构象采样（运行中）",
                "source": "codex",
                "grant": "auto_policy",
                "parent_run": "002_gaussian",
                "remote_dir": "/mock/cluster/sample_pair_Demo/003_crest-c309",
                "submitted_dir": "/mock/cluster/sample_pair_Demo/003_crest-c309",
                "workflow_code": "RUNNING",
                "slurm_state_code": "RUNNING",
                "slurm_summary": "0/1 RUNNING",
                "calc_status": "running",
                "calc_summary": "CREST iMTD-GC 采样第 5/14 轮",
                "failure_reason": "",
                "verification_code": "unverified",
                "verification_state": "运行中待核",
                "detail_summary": "正在 demo_cpu 运行。详情页仅提供单独「取消作业 (scancel)」，不提供回收或归档。",
                "current_rev": "rev_001",
                "submitted_rev": "rev_001",
                "slurm_job_id": "920422",
                "job_id_raw": "920422",
                "questions": [],
                "human_reply": "",
                "is_array": False,
                "attempts": [{"policy_id": "A8f21c09d41e", "outcome": "accepted", "receipt": "920422", "revision": "rev_001"}],
                "agent_notification": {"target_actor": "codex", "trigger": None, "status": "none", "receipt_id": None, "sent_at": None, "updated_at": None, "is_simulated": True},
                "tasks": [
                    {
                        "task_id": "0",
                        "label": "#00",
                        "input_rel": "inputs/sample_pair.xyz",
                        "output_rel": "crest_nci.log",
                        "sha": _sha(XYZ_CLUSTER)[:8],
                        "scheduler": "RUNNING",
                        "slurm_state": "RUNNING",
                        "program": "MTD 5/14 进行中",
                        "calc_status": "running",
                        "verification": "未核查",
                    }
                ],
                "logs": {"0": "MTD simulation 5/14 running on demo_cpu...\n"},
                "events": [{"at": _ts_offset(42), "actor": "codex", "event": "有限授权自动提交", "detail": "Job 920422", "job_id": "920422"}],
                "created_at": _ts_offset(42),
                "updated_at": _ts_offset(44),
            },
            {"rev_001": f003},
        )

        # 004_gaussian: Gaussian draft (Gaussian-specific quick edit: functional, basis, dispersion, job_type, output=pickett)
        f004 = {
            SCRIPT: _make_script("sample_pair_g16", cpus=12, mem="32G", wall="24:00:00", array="0-3", body="g16 < inputs/cluster_000.gjf > cluster_000.log"),
            "inputs/cluster_000.gjf": GAUSSIAN_GJF_TPL,
        }
        self._register_run(
            {
                "run_id": "004_gaussian",
                "stage": "Gaussian",
                "software": "Gaussian",
                "visibility": "visible",
                "note": "sample_pair 低能团簇草稿（Gaussian 快编：泛函/基组/色散/JobType/Pickett）",
                "source": "codex",
                "grant": "pending_approval",
                "parent_run": "002_gaussian",
                "remote_dir": "/mock/cluster/sample_pair_Demo/004_gaussian",
                "workflow_code": "PENDING_REVIEW",
                "slurm_state_code": "NOT_SUBMITTED",
                "slurm_summary": "未提交 (4 构象阵列)",
                "calc_status": "not_started",
                "calc_summary": "待审批提交",
                "failure_reason": "",
                "verification_code": "unverified",
                "verification_state": "未核查",
                "detail_summary": "支持首页勾选批量审批；快编只调整 Gaussian Route 参数，绝不改动分子坐标与 #SBATCH 资源。",
                "current_rev": "rev_001",
                "submitted_rev": None,
                "slurm_job_id": None,
                "questions": [],
                "human_reply": "",
                "is_array": True,
                "attempts": [],
                "agent_notification": {"target_actor": "codex", "trigger": None, "status": "none", "receipt_id": None, "sent_at": None, "updated_at": None, "is_simulated": True},
                "tasks": [
                    {
                        "task_id": str(i),
                        "label": f"#0{i}",
                        "input_rel": "inputs/cluster_000.gjf",
                        "output_rel": f"cluster_00{i}.log",
                        "sha": _sha(GAUSSIAN_GJF_TPL)[:8],
                        "scheduler": "NOT_SUBMITTED",
                        "slurm_state": "NOT_SUBMITTED",
                        "program": "未运行",
                        "calc_status": "not_started",
                        "verification": "未核查",
                    }
                    for i in range(4)
                ],
                "logs": {},
                "events": [{"at": _ts_offset(55), "actor": "codex", "event": "创建草稿", "detail": "Gaussian 团簇 4 构象"}],
                "created_at": _ts_offset(55),
                "updated_at": _ts_offset(55),
            },
            {"rev_001": f004},
        )

        # 005_crest: CREST draft (CREST-specific quick edit + auto_policy template with pure XYZ)
        f005 = {
            SCRIPT: _make_script("sample_pair_crest_tpl", cpus=12, mem="32G", wall="24:00:00", body="crest inputs/cluster_seed.xyz --config inputs/crest_run.cfg"),
            "inputs/crest_run.cfg": CREST_CFG_TPL,
            "inputs/cluster_seed.xyz": XYZ_CLUSTER,
        }
        self._register_run(
            {
                "run_id": "005_crest",
                "stage": "CREST",
                "software": "CREST",
                "visibility": "visible",
                "note": "sample_pair 团簇 CREST 采样模板草稿（CREST 快编：gfn2/ewin/nci/speed + 纯坐标白名单）",
                "source": "gemini",
                "grant": "auto_policy_template",
                "parent_run": "002_gaussian",
                "remote_dir": "/mock/cluster/sample_pair_Demo/005_crest",
                "workflow_code": "PENDING_REVIEW",
                "slurm_state_code": "NOT_SUBMITTED",
                "slurm_summary": "未提交",
                "calc_status": "not_started",
                "calc_summary": "待审批提交（可作有限授权模板）",
                "failure_reason": "",
                "verification_code": "unverified",
                "verification_state": "未核查",
                "detail_summary": "快编只修改 inputs/crest_run.cfg；inputs/cluster_seed.xyz 坐标与 #SBATCH 默认资源受锁定保护。",
                "current_rev": "rev_001",
                "submitted_rev": None,
                "slurm_job_id": None,
                "questions": [],
                "human_reply": "",
                "is_array": False,
                "attempts": [],
                "agent_notification": {"target_actor": "gemini", "trigger": None, "status": "none", "receipt_id": None, "sent_at": None, "updated_at": None, "is_simulated": True},
                "tasks": [
                    {
                        "task_id": "0",
                        "label": "#00",
                        "input_rel": "inputs/cluster_seed.xyz",
                        "output_rel": "crest.log",
                        "sha": _sha(XYZ_CLUSTER)[:8],
                        "scheduler": "NOT_SUBMITTED",
                        "slurm_state": "NOT_SUBMITTED",
                        "program": "未运行",
                        "calc_status": "not_started",
                        "verification": "未核查",
                    }
                ],
                "logs": {},
                "events": [{"at": _ts_offset(60), "actor": "gemini", "event": "创建草稿", "detail": "CREST 模板草稿"}],
                "created_at": _ts_offset(60),
                "updated_at": _ts_offset(60),
            },
            {"rev_001": f005},
        )

        # 006_orca: ORCA draft (ORCA-specific quick edit: method, basis, relativity, scf_conv, quadrupole)
        f006 = {
            SCRIPT: _make_script("sample_pair_orca", cpus=16, mem="48G", wall="24:00:00", body="orca inputs/cluster_nqcc.inp > cluster_nqcc.out"),
            "inputs/cluster_nqcc.inp": ORCA_INP_TPL,
        }
        self._register_run(
            {
                "run_id": "006_orca",
                "stage": "ORCA",
                "software": "ORCA",
                "visibility": "visible",
                "note": "sample_pair ORCA 方法/基组/DKH2/TightSCF/Quadrupole 快编草稿",
                "source": "codex",
                "grant": "pending_approval",
                "parent_run": "002_gaussian",
                "remote_dir": "/mock/cluster/sample_pair_Demo/006_orca",
                "workflow_code": "PENDING_REVIEW",
                "slurm_state_code": "NOT_SUBMITTED",
                "slurm_summary": "未提交",
                "calc_status": "not_started",
                "calc_summary": "待审批提交",
                "failure_reason": "",
                "verification_code": "unverified",
                "verification_state": "未核查",
                "detail_summary": "快编只改 ORCA `!` 关键词行与 Quadrupole 开关；`* xyz ... *` 坐标块与 Slurm 资源锁定。",
                "current_rev": "rev_001",
                "submitted_rev": None,
                "slurm_job_id": None,
                "questions": [],
                "human_reply": "",
                "is_array": False,
                "attempts": [],
                "agent_notification": {"target_actor": "codex", "trigger": None, "status": "none", "receipt_id": None, "sent_at": None, "updated_at": None, "is_simulated": True},
                "tasks": [
                    {
                        "task_id": "0",
                        "label": "#00",
                        "input_rel": "inputs/cluster_nqcc.inp",
                        "output_rel": "cluster_nqcc.out",
                        "sha": _sha(ORCA_INP_TPL)[:8],
                        "scheduler": "NOT_SUBMITTED",
                        "slurm_state": "NOT_SUBMITTED",
                        "program": "未运行",
                        "calc_status": "not_started",
                        "verification": "未核查",
                    }
                ],
                "logs": {},
                "events": [{"at": _ts_offset(65), "actor": "codex", "event": "创建草稿", "detail": "ORCA 精密计算草稿"}],
                "created_at": _ts_offset(65),
                "updated_at": _ts_offset(65),
            },
            {"rev_001": f006},
        )

        # 007_nqcc: NQCC ORCA PARTIAL_FAIL (Slurm #01 FAILED + Calculation failed + NO receipt yet!)
        f007 = {
            SCRIPT: _make_script("sample_nqcc_orca", cpus=16, mem="64G", wall="08:00:00", array="0-1", body="orca inputs/cluster_nqcc.inp > nqcc.out"),
            "inputs/cluster_nqcc.inp": ORCA_INP_TPL,
        }
        self._register_run(
            {
                "run_id": "007_nqcc",
                "stage": "NQCC",
                "software": "ORCA",
                "visibility": "visible",
                "note": "独立 NQCC 阶段（含重原子核四极耦合全电子计算 · #01 SCF 失败）",
                "source": "codex",
                "grant": "human_gui",
                "parent_run": "002_gaussian",
                "remote_dir": "/mock/cluster/sample_pair_Demo/007_nqcc-d411",
                "submitted_dir": "/mock/cluster/sample_pair_Demo/007_nqcc-d411",
                "workflow_code": "PARTIAL_FAIL",
                "slurm_state_code": "PARTIAL_FAIL",
                "slurm_summary": "2/2 结束 · #00 COMPLETED · #01 FAILED (1:0)",
                "calc_status": "failed",
                "calc_summary": "ORCA SCF 125 圈未收敛，核四极耦合计算失败",
                "failure_reason": "子任务 #01 报错 ORCA FINISHED BY ERROR TERMINATION IN SCF（SCF 125 圈未收敛），当前缺少有效 EFG 张量；需调整 SCF 算法或基组后重跑。",
                "verification_code": "attention",
                "verification_state": "计算失败 · 阻断下游",
                "detail_summary": "Slurm 与计算失败分列显示，当前尚未向原 Agent 发送失败通知（无回执）。",
                "current_rev": "rev_001",
                "submitted_rev": "rev_001",
                "slurm_job_id": "920388",
                "job_id_raw": "920388",
                "questions": [],
                "human_reply": "",
                "is_array": True,
                "attempts": [{"outcome": "accepted", "receipt": "920388", "revision": "rev_001"}],
                "agent_notification": {
                    "target_actor": "codex",
                    "trigger": None,
                    "status": "none",
                    "receipt_id": None,
                    "sent_at": None,
                    "updated_at": None,
                    "is_simulated": True,
                },
                "tasks": [
                    {
                        "task_id": "0",
                        "label": "#00",
                        "input_rel": "inputs/nqcc_0.inp",
                        "output_rel": "nqcc_0.out",
                        "sha": _sha(ORCA_INP_TPL)[:8],
                        "scheduler": "COMPLETED (0:0)",
                        "slurm_state": "COMPLETED",
                        "program": "ORCA TERMINATED NORMALLY (χ_cc = -5.41 MHz)",
                        "calc_status": "succeeded",
                        "verification": "14N NQCC 已输出",
                    },
                    {
                        "task_id": "1",
                        "label": "#01",
                        "input_rel": "inputs/nqcc_1.inp",
                        "output_rel": "nqcc_1.out",
                        "sha": _sha(XYZ_IODINE)[:8],
                        "scheduler": "FAILED (1:0)",
                        "slurm_state": "FAILED",
                        "program": "ORCA FINISHED BY ERROR TERMINATION (SCF 未收敛)",
                        "calc_status": "failed",
                        "verification": "失败 · 待重跑或调参",
                    },
                ],
                "logs": {
                    "0": "14N chi_cc = -5.41 MHz\n****ORCA TERMINATED NORMALLY****\n",
                    "1": "SCF NOT CONVERGED AFTER 125 CYCLES\nORCA FINISHED BY ERROR TERMINATION IN SCF\n",
                },
                "events": [
                    {"at": _ts_offset(70), "actor": "codex", "event": "创建草稿", "detail": "独立 NQCC"},
                    {"at": _ts_offset(71), "actor": "human", "event": "提交回执", "detail": "920388", "job_id": "920388"},
                    {"at": _ts_offset(79), "actor": "workbench", "event": "程序计算失败", "detail": "#01 ORCA SCF 未收敛"},
                ],
                "created_at": _ts_offset(70),
                "updated_at": _ts_offset(79),
            },
            {"rev_001": f007},
        )

        # 008_orca: Unrecognized custom %compound syntax -> Quick Edit MUST fallback to full_edit!
        f008 = {
            SCRIPT: _make_script("sample_orca_cmp", cpus=16, mem="48G", wall="12:00:00", body="orca inputs/custom_compound.inp > cmp.out"),
            "inputs/custom_compound.inp": ORCA_COMPOUND_INP,
        }
        self._register_run(
            {
                "run_id": "008_orca",
                "stage": "ORCA",
                "software": "ORCA",
                "visibility": "visible",
                "note": "ORCA %compound 自定义脚本（无法结构化快编 → 自动回退全文编辑）",
                "source": "codex",
                "grant": "pending_approval",
                "parent_run": "",
                "remote_dir": "/mock/cluster/sample_pair_Demo/008_orca",
                "workflow_code": "PENDING_REVIEW",
                "slurm_state_code": "NOT_SUBMITTED",
                "slurm_summary": "未提交",
                "calc_status": "not_started",
                "calc_summary": "待审阅（复杂脚本）",
                "failure_reason": "",
                "verification_code": "unverified",
                "verification_state": "未核查",
                "detail_summary": "输入含 %compound 自定义块，软件快编自动安全锁定并提示切换至全文编辑。",
                "current_rev": "rev_001",
                "submitted_rev": None,
                "slurm_job_id": None,
                "questions": [],
                "human_reply": "",
                "is_array": False,
                "attempts": [],
                "agent_notification": {"target_actor": "codex", "trigger": None, "status": "none", "receipt_id": None, "sent_at": None, "updated_at": None, "is_simulated": True},
                "tasks": [
                    {
                        "task_id": "0",
                        "label": "#00",
                        "input_rel": "inputs/custom_compound.inp",
                        "output_rel": "cmp.out",
                        "sha": _sha(ORCA_COMPOUND_INP)[:8],
                        "scheduler": "NOT_SUBMITTED",
                        "slurm_state": "NOT_SUBMITTED",
                        "program": "未运行",
                        "calc_status": "not_started",
                        "verification": "未核查",
                    }
                ],
                "logs": {},
                "events": [{"at": _ts_offset(80), "actor": "codex", "event": "创建草稿", "detail": "%compound 定制流程"}],
                "created_at": _ts_offset(80),
                "updated_at": _ts_offset(80),
            },
            {"rev_001": f008},
        )

        # 009_crest: Trashed draft -> restore generates rev_002
        f009 = {
            SCRIPT: _make_script("sample_crest_trash", cpus=12, mem="16G", wall="04:00:00", body="crest inputs/sample.xyz --quick"),
            "inputs/crest_run.cfg": CREST_CFG_TPL,
            "inputs/sample.xyz": XYZ_MONOMER,
        }
        self._register_run(
            {
                "run_id": "009_crest",
                "stage": "CREST",
                "software": "CREST",
                "visibility": "trashed",
                "previous_workflow": "PENDING_REVIEW",
                "note": "未提交 Agent 快速测试草稿（位于草稿回收站）",
                "source": "codex",
                "grant": "voided_draft",
                "parent_run": "",
                "remote_dir": "/mock/cluster/sample_pair_Demo/009_crest",
                "workflow_code": "VOIDED",
                "slurm_state_code": "NOT_SUBMITTED",
                "slurm_summary": "未提交",
                "calc_status": "not_started",
                "calc_summary": "已回收未提交草稿",
                "failure_reason": "",
                "verification_code": "unverified",
                "verification_state": "未核查",
                "detail_summary": "无永久删除；恢复时自动生成新冻结版本 rev_002。",
                "current_rev": "rev_001",
                "submitted_rev": None,
                "slurm_job_id": None,
                "questions": [],
                "human_reply": "",
                "is_array": False,
                "attempts": [],
                "agent_notification": {"target_actor": "codex", "trigger": None, "status": "none", "receipt_id": None, "sent_at": None, "updated_at": None, "is_simulated": True},
                "tasks": [
                    {
                        "task_id": "0",
                        "label": "#00",
                        "input_rel": "inputs/sample.xyz",
                        "output_rel": "crest.log",
                        "sha": _sha(XYZ_MONOMER)[:8],
                        "scheduler": "NOT_SUBMITTED",
                        "slurm_state": "NOT_SUBMITTED",
                        "program": "未运行",
                        "calc_status": "not_started",
                        "verification": "未核查",
                    }
                ],
                "logs": {},
                "events": [{"at": _ts_offset(82), "actor": "human", "event": "移入草稿回收站", "detail": "009_crest", "visibility": "trashed"}],
                "created_at": _ts_offset(82),
                "updated_at": _ts_offset(82),
            },
            {"rev_001": f009},
        )

        # 010_gaussian: Slurm COMPLETED (0:0) YET Calc FAILED (1 imaginary frequency -42.8 cm^-1)!!
        f010 = {
            SCRIPT: _make_script("sample_saddle_chk", cpus=12, mem="32G", wall="12:00:00", body="g16 < inputs/cluster_000.gjf > ts_check.log"),
            "inputs/cluster_000.gjf": GAUSSIAN_GJF_TPL,
        }
        self._register_run(
            {
                "run_id": "010_gaussian",
                "stage": "Gaussian",
                "software": "Gaussian",
                "visibility": "visible",
                "note": "sample_pair 构象 #05 优化+频率（Slurm 0:0 但计算检出虚频失败）",
                "source": "gemini",
                "grant": "human_gui",
                "parent_run": "002_gaussian",
                "remote_dir": "/mock/cluster/sample_pair_Demo/010_gaussian-f109",
                "submitted_dir": "/mock/cluster/sample_pair_Demo/010_gaussian-f109",
                "workflow_code": "PARTIAL_FAIL",
                "slurm_state_code": "COMPLETED",
                "slurm_summary": "1/1 COMPLETED (0:0)",
                "calc_status": "failed",
                "calc_summary": "检出 1 个虚频 (-42.8 cm⁻¹)，未找到真正极小点",
                "failure_reason": "虽然 Slurm 返回 COMPLETED (0:0)，但 Gaussian 谐振频率检出 1 个虚频 (-42.8 cm⁻¹) 且最大受力未收敛到 Tight 极小点，不满足有效平衡结构要求。",
                "verification_code": "attention",
                "verification_state": "虚频 -42.8 cm⁻¹ 阻断",
                "detail_summary": "重点示例：Slurm 调度成功与量子化学计算失败严格分离展示，且尚未收到原 Agent 通知回执。",
                "current_rev": "rev_001",
                "submitted_rev": "rev_001",
                "slurm_job_id": "920395",
                "job_id_raw": "920395",
                "questions": [],
                "human_reply": "",
                "is_array": False,
                "attempts": [{"outcome": "accepted", "receipt": "920395", "revision": "rev_001"}],
                "agent_notification": {
                    "target_actor": "gemini",
                    "trigger": None,
                    "status": "none",
                    "receipt_id": None,
                    "sent_at": None,
                    "updated_at": None,
                    "is_simulated": True,
                },
                "tasks": [
                    {
                        "task_id": "0",
                        "label": "#00",
                        "input_rel": "inputs/cluster_000.gjf",
                        "output_rel": "ts_check.log",
                        "sha": _sha(GAUSSIAN_GJF_TPL)[:8],
                        "scheduler": "COMPLETED (0:0)",
                        "slurm_state": "COMPLETED",
                        "program": "Normal termination · 检出虚频 -42.8 cm⁻¹",
                        "calc_status": "failed",
                        "verification": "1 个虚频 (-42.8 cm⁻¹) · 需沿着虚频模式重优",
                    }
                ],
                "logs": {"0": "Frequencies --  -42.8112   38.4420   61.1904\nNormal termination of Gaussian 16\n"},
                "events": [
                    {"at": _ts_offset(84), "actor": "gemini", "event": "创建草稿", "detail": "构象 #05 优化"},
                    {"at": _ts_offset(85), "actor": "human", "event": "提交回执", "detail": "920395", "job_id": "920395"},
                    {"at": _ts_offset(91), "actor": "workbench", "event": "程序计算失败", "detail": "Slurm COMPLETED 但检出 1 个虚频 -42.8 cm⁻¹"},
                ],
                "created_at": _ts_offset(84),
                "updated_at": _ts_offset(91),
            },
            {"rev_001": f010},
        )

        # 011_gaussian: NEEDS_INPUT draft (testing return_for_revision WITHOUT claiming receipt delivered!)
        f011 = {
            SCRIPT: _make_script("sample_need_input", cpus=12, mem="32G", wall="12:00:00", body="g16 < inputs/cluster_000.gjf > need_input.log"),
            "inputs/cluster_000.gjf": GAUSSIAN_GJF_TPL,
        }
        self._register_run(
            {
                "run_id": "011_gaussian",
                "stage": "Gaussian",
                "software": "Gaussian",
                "visibility": "visible",
                "note": "sample_pair 水合二聚体 N-H…O vs O-H…N 异构体确认（待我决定）",
                "source": "gemini",
                "grant": "needs_input",
                "parent_run": "002_gaussian",
                "remote_dir": "/mock/cluster/sample_pair_Demo/011_gaussian",
                "workflow_code": "NEEDS_INPUT",
                "slurm_state_code": "NOT_SUBMITTED",
                "slurm_summary": "未提交",
                "calc_status": "not_started",
                "calc_summary": "等待人工拍板或退回批示",
                "failure_reason": "",
                "verification_code": "unverified",
                "verification_state": "未核查",
                "detail_summary": "退回给原 Agent 后，若后端未返还送达回执，界面严格显示「未收到回执」。",
                "current_rev": "rev_001",
                "submitted_rev": None,
                "slurm_job_id": None,
                "questions": ["是否改为 wB97XD/aug-cc-pVTZ 并增加 BSSE counterpoise 关键字？"],
                "human_reply": "",
                "is_array": False,
                "attempts": [],
                "agent_notification": {"target_actor": "gemini", "trigger": None, "status": "none", "receipt_id": None, "sent_at": None, "updated_at": None, "is_simulated": True},
                "tasks": [
                    {
                        "task_id": "0",
                        "label": "#00",
                        "input_rel": "inputs/cluster_000.gjf",
                        "output_rel": "need_input.log",
                        "sha": _sha(GAUSSIAN_GJF_TPL)[:8],
                        "scheduler": "NOT_SUBMITTED",
                        "slurm_state": "NOT_SUBMITTED",
                        "program": "未运行",
                        "calc_status": "not_started",
                        "verification": "未核查",
                    }
                ],
                "logs": {},
                "events": [{"at": _ts_offset(94), "actor": "gemini", "event": "创建草稿", "detail": "待决：泛函与 BSSE 选择"}],
                "created_at": _ts_offset(94),
                "updated_at": _ts_offset(94),
            },
            {"rev_001": f011},
        )

        # 012_gaussian: Archived terminal record
        f012 = {
            SCRIPT: _make_script("sample_arch_pilot", cpus=12, mem="24G", wall="02:00:00", body="g16 < inputs/cluster_000.gjf > pilot.log"),
            "inputs/cluster_000.gjf": GAUSSIAN_GJF_TPL,
        }
        self._register_run(
            {
                "run_id": "012_gaussian",
                "stage": "Gaussian",
                "software": "Gaussian",
                "visibility": "archived",
                "note": "基组试点历史轮次（Slurm 终态，位于终态归档）",
                "source": "gemini",
                "grant": "human_gui",
                "parent_run": "001_crest",
                "remote_dir": "/mock/cluster/sample_pair_Demo/012_gaussian-e509",
                "submitted_dir": "/mock/cluster/sample_pair_Demo/012_gaussian-e509",
                "workflow_code": "ARCHIVED",
                "slurm_state_code": "COMPLETED",
                "slurm_summary": "1/1 COMPLETED (0:0)",
                "calc_status": "succeeded",
                "calc_summary": "Gaussian 正常结束",
                "failure_reason": "",
                "verification_code": "verified",
                "verification_state": "基组试点完成",
                "verified_by_human": True,
                "detail_summary": "已进入 Slurm 终态并归档，可在回收与归档页或详情页恢复回主列表。",
                "current_rev": "rev_001",
                "submitted_rev": "rev_001",
                "slurm_job_id": "920088",
                "job_id_raw": "920088",
                "questions": [],
                "human_reply": "",
                "is_array": False,
                "attempts": [{"outcome": "accepted", "receipt": "920088", "revision": "rev_001"}],
                "agent_notification": {"target_actor": "gemini", "trigger": None, "status": "none", "receipt_id": None, "sent_at": None, "updated_at": None, "is_simulated": True},
                "tasks": [
                    {
                        "task_id": "0",
                        "label": "#00",
                        "input_rel": "inputs/cluster_000.gjf",
                        "output_rel": "pilot.log",
                        "sha": _sha(GAUSSIAN_GJF_TPL)[:8],
                        "scheduler": "COMPLETED (0:0)",
                        "slurm_state": "COMPLETED",
                        "program": "Normal termination of Gaussian 16",
                        "calc_status": "succeeded",
                        "verification": "基组对比已核",
                    }
                ],
                "logs": {"0": "Normal termination of Gaussian 16\n"},
                "events": [{"at": _ts_offset(95), "actor": "human", "event": "移入终态归档", "detail": "012_gaussian", "visibility": "archived"}],
                "created_at": _ts_offset(18),
                "updated_at": _ts_offset(95),
            },
            {"rev_001": f012},
        )

        # Default active finite auto_policy bound to 005_crest rev_001
        r005 = self._runs["005_crest"]
        self._policy = {
            "status": "enabled",
            "policy_id": "A8f21c09d41e",
            "template_run_id": "005_crest",
            "revision": r005["current_rev"],
            "hash": r005["review_hash"],
            "stages": ["CREST", "Gaussian"],
            "partitions": ["demo_cpu"],
            "limits": {"max_cpus_per_task": 12, "max_mem_gb": 32, "max_walltime_hours": 24, "max_array_tasks": 16},
            "coordinate_paths": ["inputs/cluster_seed.xyz"],
            "max_submissions": 5,
            "used_submissions": 2,
            "pause_epoch": 0,
            "expires_at": (datetime.now(timezone.utc) + timedelta(hours=12)).isoformat(timespec="seconds"),
        }

    def _policy_view(self) -> dict:
        pol = copy.deepcopy(self._policy)
        if pol["status"] in {"disabled", "revoked"}:
            return pol
        remaining = max(0, pol["max_submissions"] - pol.get("used_submissions", 0))
        if datetime.fromisoformat(pol["expires_at"]) <= datetime.now(timezone.utc):
            pol["status"] = "expired"
        pol["remaining_submissions"] = remaining
        return pol

    def _view(self, run: dict, detail: bool = False) -> dict:
        rid = run["run_id"]
        view = copy.deepcopy(run)
        view.setdefault("visibility", "visible")
        submitted_hash = next(
            (r["manifest_sha256"] for r in view["revisions"] if r["rev_id"] == view.get("submitted_rev")),
            None,
        )
        view["submitted_hash"] = submitted_hash
        view["job_id"] = view.get("slurm_job_id") or ("—" if view["workflow_code"] != "SUBMIT_UNKNOWN" else "RECONCILE")
        view["job_id_full"] = view.get("job_id_raw") or view["job_id"]
        view["manifest_hash"] = f"sha256:{view['review_hash'][:12]}"
        view["home_summary"] = view.get("detail_summary") or view["note"]
        terminal = bool(view.get("tasks")) and all(t.get("slurm_state") in TERMINAL for t in view["tasks"])
        view["terminal"] = terminal
        view["editable"] = view["workflow_code"] in EDITABLE and view["visibility"] == "visible"
        view["can_trash"] = view["visibility"] == "visible" and view["workflow_code"] in EDITABLE and view["source"] in AGENTS
        view["can_archive"] = view["visibility"] == "visible" and bool(view.get("slurm_job_id")) and terminal
        view["can_restore"] = view["visibility"] in {"trashed", "archived"}
        view["can_cancel"] = (
            view["visibility"] == "visible"
            and bool(view.get("slurm_job_id"))
            and view["workflow_code"] in {"QUEUED", "RUNNING"}
            and not terminal
        )
        view["can_verify"] = view["visibility"] == "visible" and bool(view.get("slurm_job_id")) and terminal
        view["can_notify_agent"] = (
            view["visibility"] == "visible"
            and (view["calc_status"] == "failed" or view["workflow_code"] in {"PARTIAL_FAIL", "REVISION_REQ"})
        )
        if detail:
            snaps = self._snapshots[rid]
            view["event_evidence"] = copy.deepcopy(run["events"])
            view["working_files"] = _text_files(snaps["working"])
            view["revisions"] = [{**r, "files": _text_files(snaps["revisions"][r["rev_id"]])} for r in run["revisions"]]
        return view

    def _build_workflows(self) -> list[dict]:
        """Dynamically builds backend-declared workflows from live run states.

        The frontend must NOT hardcode step count, order, or software.
        """
        specs = [
            {
                "workflow_id": "wf_mor_4step",
                "title": "sample_pair 单体 → 团簇 → 独立 NQCC（4 步声明流）",
                "description": "展示多软件混编、待审批阻塞与计算失败留滞本步的声明式流程",
                "steps": [
                    ("step_1", 1, "单体构象全局搜索", "CREST", "001_crest", "sample.xyz (初始三维构型)"),
                    ("step_2", 2, "单体几何优化与谐振频率 + Pickett", "Gaussian", "002_gaussian", "来自 001_crest 快照 (4 构象)"),
                    ("step_3", 3, "sample_pair 低能团簇几何优化", "Gaussian", "004_gaussian", "来自 002_gaussian 已核验平衡结构"),
                    ("step_4", 4, "独立 14N NQCC 全电子核四极矩计算", "ORCA", "007_nqcc", "来自 002_gaussian 几何 + DKH2-TZVP"),
                ],
            },
            {
                "workflow_id": "wf_screen_2step",
                "title": "复合物构象采样与单点精算（2 步声明流）",
                "description": "仅包含 2 步且直接由 CREST → ORCA 组成，验证 UI 不写死步骤数、顺序与软件",
                "steps": [
                    ("s1", 1, "团簇非共价构象采样 (-nci)", "CREST", "003_crest", "sample_pair.xyz (初始复合物)"),
                    ("s2", 2, "高精度 DLPNO-CCSD(T) 与四极矩单点", "ORCA", "006_orca", "来自前序团簇代表构象"),
                ],
            },
        ]

        out = []
        for wf in specs:
            rendered_steps = []
            for step_id, order, title, software, rid, input_src in wf["steps"]:
                r = self._runs[rid]
                tasks = r["tasks"]
                total = len(tasks) or 1
                done = sum(1 for t in tasks if t.get("slurm_state") in TERMINAL)
                pct = int(round(100 * done / total))

                if r["visibility"] == "trashed":
                    st = "blocked"
                elif r["calc_status"] == "failed" or r["workflow_code"] == "PARTIAL_FAIL":
                    st = "failed"
                elif r["workflow_code"] in EDITABLE:
                    st = "pending_approval"
                elif r["workflow_code"] == "CANCEL_REQUESTED":
                    st = "cancelled"
                elif r["workflow_code"] in ACTIVE:
                    st = "running"
                else:
                    st = "completed"

                rendered_steps.append(
                    {
                        "step_id": step_id,
                        "order": order,
                        "title": title,
                        "software": software,
                        "run_id": rid,
                        "visibility": r["visibility"],
                        "input_source": input_src,
                        "progress": {"done": done, "total": total, "percent": pct},
                        "status": st,
                        "workflow_code": r["workflow_code"],
                        "slurm_state_code": r["slurm_state_code"],
                        "slurm_summary": r["slurm_summary"],
                        "calc_status": r["calc_status"],
                        "calc_summary": r["calc_summary"],
                        "failure_reason": r["failure_reason"],
                        "agent_notification": copy.deepcopy(r["agent_notification"]),
                        "approvable": r["visibility"] == "visible" and r["workflow_code"] in {"PENDING_REVIEW", "DRAFT"},
                        "editable": r["visibility"] == "visible" and r["workflow_code"] in EDITABLE,
                        "revision": r["current_rev"],
                        "review_hash": r["review_hash"],
                    }
                )
            out.append(
                {
                    "workflow_id": wf["workflow_id"],
                    "title": wf["title"],
                    "description": wf["description"],
                    "steps": rendered_steps,
                }
            )
        return out

    def _add_event(self, run: dict, actor: str, event: str, detail: str, **evidence):
        ts = _now()
        run["updated_at"] = ts
        run["events"].append(dict(at=ts, actor=actor, event=event, detail=detail, **evidence))

    def _snapshot(self, run: dict, files: dict[str, bytes], note: str):
        rid = run["run_id"]
        seq = len(run["revisions"]) + 1
        rev_id = f"rev_{seq:03d}"
        h = _bundle_hash(files)
        self._snapshots[rid]["revisions"][rev_id] = dict(files)
        run["revisions"].append(dict(rev_id=rev_id, label=f"{rev_id} ({note})" if note else rev_id, created_at=_now(), manifest_sha256=h))
        run["current_rev"] = rev_id
        run["review_hash"] = h
        if run["workflow_code"] == "REVISION_REQ":
            run["workflow_code"] = "NEEDS_INPUT" if run["questions"] else "PENDING_REVIEW"

    # ---- Public Contract Methods ----

    def load_project(self) -> tuple[dict, list[dict]]:
        with self._lock:
            ctx = {
                **self._context,
                "auto_policy": self._policy_view(),
                "workflows": self._build_workflows(),
            }
            ordered = sorted(self._runs.values(), key=lambda r: int(r["run_id"].split("_")[0]), reverse=True)
            return ctx, [self._view(r, detail=False) for r in ordered]

    def get(self, run_id: str) -> dict:
        with self._lock:
            if run_id not in self._runs:
                raise MockWorkbenchError(f"Unknown run_id: {run_id}")
            return self._view(self._runs[run_id], detail=True)

    def batch_approve(self, items: list[dict]) -> list[dict]:
        with self._lock:
            results = []
            for item in items:
                rid = item["run_id"]
                try:
                    run = self._runs[rid]
                    if run.get("visibility", "visible") != "visible" or run["workflow_code"] not in EDITABLE:
                        raise MockWorkbenchError(f"{rid} ({run['workflow_code']}) is not approvable.")
                    if run["questions"]:
                        raise MockWorkbenchError(f"{rid} has pending NEEDS_INPUT questions; resolve in detail drawer first.")
                    if run["current_rev"] != item["revision"] or run["review_hash"] != item["hash"] or run["working_hash"] != item["hash"]:
                        raise MockWorkbenchError(f"{rid} version or hash changed.")
                    self._next_job_id += 1
                    jid = str(self._next_job_id)
                    tok = uuid.uuid4().hex[:10]
                    run["attempts"].append(dict(outcome="accepted", receipt=jid, revision=item["revision"]))
                    run.update(
                        workflow_code="QUEUED",
                        slurm_state_code="PENDING",
                        slurm_summary=f"0/{len(run['tasks'])} PENDING",
                        calc_status="running",
                        calc_summary="已提交模拟队列，等待计算开始",
                        slurm_job_id=jid,
                        job_id_raw=jid,
                        submitted_rev=item["revision"],
                        submitted_dir=f"{run['remote_dir']}-{tok}",
                        remote_dir=f"{run['remote_dir']}-{tok}",
                    )
                    for t in run["tasks"]:
                        t["scheduler"] = "PENDING"
                        t["slurm_state"] = "PENDING"
                    self._add_event(run, "human", "批量审批提交", f"Job {jid} ({item['revision']})", revision=item["revision"], manifest_sha256=item["hash"], job_id=jid)
                    results.append(dict(run_id=rid, record=self._view(run, detail=True)))
                except (KeyError, MockWorkbenchError) as exc:
                    results.append(dict(run_id=rid, error=str(exc)))
            return results

    def submit_auto(self, run_id: str, revision: str, expected_hash: str, actor: str = "codex") -> dict:
        with self._lock:
            pol = self._policy_view()
            if pol["status"] != "enabled" or pol.get("remaining_submissions", 0) < 1:
                raise MockWorkbenchError("No active auto_policy quota available.")
            run = self._runs.get(run_id)
            if not run or run["current_rev"] != revision or run["review_hash"] != expected_hash:
                raise MockWorkbenchError("Target draft hash does not match frozen revision.")
            self._policy["used_submissions"] = self._policy.get("used_submissions", 0) + 1
            res = self.batch_approve([{"run_id": run_id, "revision": revision, "hash": expected_hash}])[0]
            if "error" in res:
                raise MockWorkbenchError(res["error"])
            return res["record"]

    def auto_policy(self, action: str = "view", payload: dict | None = None) -> dict:
        with self._lock:
            pol = self._policy_view()
            if action == "view":
                return pol
            if action == "enable":
                data = payload or {}
                if pol["status"] not in {"disabled", "revoked", "expired"}:
                    raise MockWorkbenchError("Existing auto policy must be revoked first.")
                rid = data["template_run_id"]
                run = self._runs.get(rid)
                if not run or run["current_rev"] != data["revision"] or run["review_hash"] != data["hash"] or run["questions"]:
                    raise MockWorkbenchError("Template must match frozen visible draft without questions.")
                files = self._snapshots[rid]["revisions"][data["revision"]]
                paths = sorted({_relpath(p) for p in data.get("coordinate_paths", [])})
                for name in paths:
                    if name not in files or not _xyz_coordinates(files[name]):
                        raise MockWorkbenchError(f"Coordinate path must be pure blank-comment XYZ: {name}")
                self._policy = {
                    "status": "enabled",
                    "policy_id": "A" + uuid.uuid4().hex[:11],
                    "template_run_id": rid,
                    "revision": data["revision"],
                    "hash": data["hash"],
                    "stages": sorted(set(data.get("stages") or [run["stage"]])),
                    "partitions": sorted(set(data.get("partitions") or ["demo_cpu"])),
                    "limits": {
                        "max_cpus_per_task": int(data["limits"]["max_cpus_per_task"]),
                        "max_mem_gb": float(data["limits"]["max_mem_gb"]),
                        "max_walltime_hours": float(data["limits"]["max_walltime_hours"]),
                        "max_array_tasks": int(data["limits"]["max_array_tasks"]),
                    },
                    "coordinate_paths": paths,
                    "max_submissions": int(data["max_submissions"]),
                    "used_submissions": 0,
                    "pause_epoch": 0,
                    "expires_at": (datetime.now(timezone.utc) + timedelta(hours=float(data["valid_hours"]))).isoformat(timespec="seconds"),
                }
                self._add_event(run, "human", "批准课题有限授权", self._policy["policy_id"], revision=data["revision"], manifest_sha256=data["hash"])
                return self._policy_view()

            transitions = {"pause": ("enabled", "paused"), "resume": ("paused", "enabled"), "revoke": (pol["status"], "revoked")}
            if action not in transitions or pol["status"] in {"disabled", "revoked"} or pol["status"] != transitions[action][0]:
                raise MockWorkbenchError("Invalid auto_policy state transition.")
            self._policy["status"] = transitions[action][1]
            if action == "pause":
                self._policy["pause_epoch"] += 1
            return self._policy_view()

    def batch_visibility(self, action: str, run_ids: list[str]) -> list[dict]:
        if action not in {"trash", "archive", "restore"}:
            raise MockWorkbenchError("Unsupported visibility action.")
        with self._lock:
            results = []
            for rid in dict.fromkeys(run_ids):
                try:
                    run = self._runs[rid]
                    vis = run.get("visibility", "visible")
                    if action == "trash":
                        if vis != "visible" or run["workflow_code"] not in EDITABLE or run["source"] not in AGENTS:
                            raise MockWorkbenchError("Only unsubmitted Agent drafts in main list can be moved to Trash.")
                        run.update(visibility="trashed", previous_workflow=run["workflow_code"], workflow_code="VOIDED")
                    elif action == "archive":
                        if vis != "visible" or not run.get("slurm_job_id") or not all(t.get("slurm_state") in TERMINAL for t in run["tasks"]):
                            raise MockWorkbenchError("Only Slurm-terminal runs can be archived.")
                        run["visibility"] = "archived"
                    else:
                        if vis not in {"trashed", "archived"}:
                            raise MockWorkbenchError("Only trashed or archived records can be restored.")
                        if vis == "trashed":
                            prev = run.pop("previous_workflow", "PENDING_REVIEW")
                            self._snapshot(run, self._snapshots[rid]["working"], "恢复草稿")
                            run["workflow_code"] = prev
                        run["visibility"] = "visible"
                    self._add_event(run, "human", f"visibility:{action}", rid, visibility=run["visibility"], revision=run["current_rev"])
                    results.append(dict(run_id=rid, record=self._view(run, detail=False)))
                except (KeyError, MockWorkbenchError) as exc:
                    results.append(dict(run_id=rid, error=str(exc)))
            return results

    def _quick_edit(self, run_id: str, revision: str, expected_hash: str, changes: dict[str, str]):
        run = self._runs.get(run_id)
        if not run:
            raise MockWorkbenchError("Unknown run_id")
        if run.get("visibility", "visible") != "visible" or run["workflow_code"] not in EDITABLE:
            raise MockWorkbenchError("Run is locked or not editable")
        if run["current_rev"] != revision or run["review_hash"] != expected_hash or run["working_hash"] != expected_hash:
            raise MockWorkbenchError("Revision hash changed; reload required")
        files = dict(self._snapshots[run_id]["revisions"][revision])
        sw = run.get("software") or run["stage"]

        parsed = None
        if sw == "Gaussian":
            parsed = _parse_gaussian_quick(files)
        elif sw == "CREST":
            parsed = _parse_crest_quick(files)
        elif sw == "ORCA":
            parsed = _parse_orca_quick(files)

        if parsed is None:
            fb_key = "quickEdit.fallback.unrecognizedSyntax" if sw in {"Gaussian", "CREST", "ORCA"} else "quickEdit.fallback.unsupportedSoftware"
            return run, files, {
                "status": "full_edit",
                "software": sw,
                "target_file": next((k for k in sorted(files) if k.startswith("inputs/")), SCRIPT),
                "locked_sections": ["coordinates", "slurm_resources"],
                "fallback_reason_key": fb_key,
                "fields": [],
                "diff": "",
                "candidate_hash": None,
            }

        target_file, fields, apply_fn = parsed
        applied = apply_fn(changes)
        if applied is None:
            return run, files, {
                "status": "full_edit",
                "software": sw,
                "target_file": target_file,
                "locked_sections": ["coordinates", "slurm_resources"],
                "fallback_reason_key": "quickEdit.fallback.unrecognizedSyntax",
                "fields": [],
                "diff": "",
                "candidate_hash": None,
            }

        tfile, before_txt, after_txt = applied
        files[tfile] = after_txt.encode("utf-8")
        # Guarantee coordinates & #SBATCH script remain untouched in quick edit
        assert files[SCRIPT] == self._snapshots[run_id]["revisions"][revision][SCRIPT]

        diff_rows = difflib.unified_diff(
            before_txt.splitlines(keepends=True),
            after_txt.splitlines(keepends=True),
            fromfile=f"{tfile} ({revision})",
            tofile=f"{tfile} (candidate)",
        )
        diff = "".join(row if row.endswith("\n") else row + "\n\\ No newline at end of file\n" for row in diff_rows)

        # Update displayed field values to match candidate
        updated_fields = []
        for f in fields:
            val = changes.get(f["key"], f["value"])
            updated_fields.append({**f, "value": str(val)})

        return run, files, {
            "status": "ready",
            "software": sw,
            "target_file": tfile,
            "locked_sections": ["coordinates", "slurm_resources"],
            "fallback_reason_key": "quickEdit.fallback.none",
            "fields": updated_fields,
            "diff": diff,
            "candidate_hash": _bundle_hash(files),
        }

    def preview_edit(self, run_id: str, revision: str, expected_hash: str, changes: dict[str, str] | None = None) -> dict:
        with self._lock:
            return self._quick_edit(run_id, revision, expected_hash, changes or {})[2]

    def apply_edit(self, run_id: str, revision: str, expected_hash: str, changes: dict[str, str], candidate_hash: str) -> dict:
        with self._lock:
            run, files, preview = self._quick_edit(run_id, revision, expected_hash, changes)
            if preview["status"] != "ready":
                return preview
            if preview["candidate_hash"] != candidate_hash:
                raise MockWorkbenchError("Candidate hash mismatch; preview again")
            if candidate_hash == expected_hash:
                return dict(**preview, record=self._view(run, detail=True))
            self._snapshots[run_id]["working"] = dict(files)
            run["working_hash"] = candidate_hash
            self._snapshot(run, files, f"{run.get('software', run['stage'])} quick_edit")
            self._add_event(
                run,
                "human",
                "参数快编并冻结",
                preview["target_file"],
                revision=run["current_rev"],
                manifest_sha256=candidate_hash,
                diff=preview["diff"],
            )
            return dict(**preview, record=self._view(run, detail=True))

    def save_full_edit(self, run_id: str, working_files: dict[str, str], remote_dir: str, note: str, revision: str | None = None, expected_hash: str | None = None) -> dict:
        with self._lock:
            run = self._runs.get(run_id)
            if not run:
                raise MockWorkbenchError("Unknown run_id")
            if run.get("visibility", "visible") != "visible" or run["workflow_code"] not in EDITABLE:
                raise MockWorkbenchError("Run is locked")
            if revision and run["current_rev"] != revision:
                raise MockWorkbenchError("Revision changed; reload draft")
            if expected_hash and (run["review_hash"] != expected_hash or run["working_hash"] != expected_hash):
                raise MockWorkbenchError("Expected hash mismatch")
            if SCRIPT not in working_files:
                raise MockWorkbenchError(f"Missing {SCRIPT}")
            raw_files = {}
            for k, v in working_files.items():
                nk = _relpath(k)
                txt = v.replace("\r\n", "\n") if nk == SCRIPT else v
                if nk == SCRIPT and not txt.endswith("\n"):
                    txt += "\n"
                raw_files[nk] = txt.encode("utf-8")
            self._snapshots[run_id]["working"] = raw_files
            run["working_hash"] = _bundle_hash(raw_files)
            run["remote_dir"] = remote_dir.strip() or run["remote_dir"]
            run["note"] = note.strip() or run["note"]
            self._snapshot(run, raw_files, "full_edit")
            self._add_event(run, "human", "全文编辑并冻结", run["current_rev"], revision=run["current_rev"], manifest_sha256=run["review_hash"])
            return self._view(run, detail=True)

    def cancel_job(self, run_id: str, task_ids: list[str] | None = None) -> dict:
        with self._lock:
            run = self._runs.get(run_id)
            if not run or not run.get("slurm_job_id") or run["workflow_code"] not in {"QUEUED", "RUNNING"}:
                raise MockWorkbenchError("No cancellable active job on this run.")
            run["workflow_code"] = "CANCEL_REQUESTED"
            run["slurm_state_code"] = "CANCELLED"
            run["slurm_summary"] = "已请求取消 (scancel sent)"
            run["calc_status"] = "warning"
            run["calc_summary"] = "已发送模拟取消请求"
            for t in run["tasks"]:
                if not task_ids or t["task_id"] in task_ids:
                    if t.get("slurm_state") not in TERMINAL:
                        t["slurm_state"] = "CANCELLED"
                        t["scheduler"] = "CANCELLED (0:15)"
            self._add_event(run, "human", "单独确认取消活跃作业", f"scancel {run['slurm_job_id']}", job_id=run["slurm_job_id"])
            return self._view(run, detail=True)

    def return_for_revision(self, run_id: str, human_reply: str) -> dict:
        if not human_reply.strip():
            raise MockWorkbenchError("Please enter revision notes before returning to Agent.")
        with self._lock:
            run = self._runs[run_id]
            ts = _now()
            run["human_reply"] = human_reply.strip()
            run["workflow_code"] = "REVISION_REQ"
            run["detail_summary"] = f"已记录退回批示（{human_reply.strip()}）；当前未收到原 Agent 送达回执。"
            # Critically: DO NOT fabricate delivered receipt when backend has none!
            run["agent_notification"] = {
                "target_actor": run["source"],
                "trigger": "return_for_revision",
                "status": "none",
                "receipt_id": None,
                "sent_at": ts,
                "updated_at": ts,
                "detail": "仅已写入本地账本，尚未收到原 Agent 读取回执。",
                "is_simulated": True,
            }
            self._add_event(run, "human", "退回原 Agent（无回执）", human_reply.strip())
            return self._view(run, detail=True)

    def notify_agent(self, run_id: str, note: str = "", mode: str = "simulated_ack") -> dict:
        """Send failure/revision notification to original Agent, honoring honest receipt rules."""
        with self._lock:
            run = self._runs.get(run_id)
            if not run:
                raise MockWorkbenchError("Unknown run_id")
            ts = _now()
            if mode == "no_receipt":
                run["agent_notification"] = {
                    "target_actor": run["source"],
                    "trigger": "manual_notify",
                    "status": "none",
                    "receipt_id": None,
                    "sent_at": ts,
                    "updated_at": ts,
                    "detail": "已请求发送但后端未收到原 Agent 确认回执。",
                    "is_simulated": True,
                }
                self._add_event(run, "human", "发送 Agent 通知（未收到回执）", note or run_id)
            else:
                self._next_rcpt += 1
                rcpt = f"SIM-RCPT-{self._next_rcpt}"
                run["agent_notification"] = {
                    "target_actor": run["source"],
                    "trigger": "failure_notify",
                    "status": "processing",
                    "receipt_id": rcpt,
                    "sent_at": ts,
                    "updated_at": ts,
                    "detail": f"离线样机模拟回执：原 Agent ({run['source']}) 正在处理异常排查。",
                    "is_simulated": True,
                }
                self._add_event(run, "human", "通知原 Agent（模拟回执）", f"{rcpt} · {note or run['failure_reason']}")
            return self._view(run, detail=True)

    def mark_verified(self, run_id: str, note: str) -> dict:
        if not note.strip():
            raise MockWorkbenchError("Verification note is required.")
        with self._lock:
            run = self._runs[run_id]
            run["verified_by_human"] = True
            run["verification_code"] = "verified"
            run["verification_state"] = f"已人工核查 · {note.strip()}"
            self._add_event(run, "human", "人工核查", note.strip())
            return self._view(run, detail=True)
