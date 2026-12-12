"""Bitvise and Slurm transport. The GUI and CLI supply structured operations."""

import base64
import hashlib
import json
import os
import re
import shlex
import subprocess
import tempfile
import uuid
from datetime import datetime, timedelta
from pathlib import Path


class RemoteError(RuntimeError):
    pass


class Rejected(RemoteError):
    """We have explicit evidence that sbatch was not called."""


def relpath(path):
    if not isinstance(path, str) or not path or len(path) > 500:
        raise ValueError("无效的相对文件路径。")
    parts = path.split("/")
    reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
    if any(not re.fullmatch(r"[A-Za-z0-9_.-]+", part) or part in {".", ".."} or part.endswith(".")
           or part.split(".")[0].upper() in reserved for part in parts):
        raise ValueError(f"请输入超算可移植的 ASCII 文件路径：{path}")
    return "/".join(parts)


def remote_path(path):
    if not isinstance(path, str) or not path.startswith("/") or path == "/":
        raise ValueError("远端路径须是专用目录的绝对路径，例如 /home/user/calculations/project。")
    return "/" + relpath(path.strip("/"))


def quote(value):
    return shlex.quote(str(value))


def hexsum(data):
    return hashlib.sha256(data).hexdigest()


def receipts(text):
    return re.findall(r"(?m)^HPCWB_JOBID=([1-9]\d*(?:;[A-Za-z0-9_.-]+)?)$", text)


def parse_status(output):
    jobs = {}
    for line in output.splitlines():
        row = [field.strip() for field in line.split("|")]
        if len(row) != 5:
            continue
        kind, jid, state, exitcode, workdir = row
        if kind not in {"Q", "A"} or not re.fullmatch(r"\d+(?:_\d+)?", jid):
            continue
        state = state.split()[0].rstrip("+") if state.split() else ""
        if state and (jid not in jobs or kind == "Q"):
            jobs[jid] = dict(state=state, exit=exitcode, workdir=workdir)
    return jobs


class BitviseSlurm:
    def __init__(self, sexec, sftpc, profile):
        self.sexec = Path(sexec)
        self.sftpc = Path(sftpc)
        self.profile = Path(profile)

    def _call(self, executable, flags, timeout):
        if not executable.is_file() or not self.profile.is_file():
            raise RemoteError("找不到 Bitvise 命令或本机 .tlp 配置。")
        try:
            return subprocess.run([str(executable), f"-profile={self.profile}", "-unat=y", *flags],
                                  stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired as exc:
            raise RemoteError("Bitvise 连接或远端命令超时。") from exc
        except OSError as exc:
            raise RemoteError("无法启动 Bitvise。") from exc

    def _remote(self, script, timeout=45):
        payload = base64.b64encode(script.encode("utf-8")).decode("ascii")
        nonce = "HPCWB_" + uuid.uuid4().hex
        outer = (
            f"printf '%s\\n' {nonce}_BEGIN; "
            f"printf '%s' {payload} | base64 -d | /bin/bash; rc=$?; "
            f"printf '\\n{nonce}_END=%s\\n' \"$rc\""
        )
        proc = self._call(self.sexec, [f"-cmd={outer}"], timeout)
        stdout = proc.stdout.decode("utf-8", errors="replace").replace("\r\n", "\n")
        start = re.search(r"(?m)^" + nonce + r"_BEGIN\n", stdout)
        end = re.search(r"(?m)^" + nonce + r"_END=(\d+)\s*$", stdout)
        if not start or not end or end.start() < start.end():
            raise RemoteError("缺少远端执行回执，连接或认证状态待核查。")
        return int(end[1]), stdout[start.end():end.start()].rstrip("\n")

    def _must(self, script, action, timeout=45):
        rc, out = self._remote(script, timeout)
        if rc:
            raise RemoteError(f"{action}失败，远端退出码 {rc}。")
        return out

    def _transfer(self, commands, timeout=180):
        with tempfile.TemporaryDirectory(prefix="hpcwb-sftp-") as tmp:
            batch = Path(tmp) / "transfer.txt"
            batch.write_text("\n".join(commands) + "\n", encoding="utf-8-sig")
            proc = self._call(self.sftpc, [f"-cmdFile={batch}"], timeout)
            if proc.returncode:
                raise RemoteError(f"SFTP 未完成，退出码 {proc.returncode}。")

    @staticmethod
    def _sftp_arg(value):
        value = str(value)
        if any(c in value for c in '"\r\n'):
            raise ValueError("传输路径包含无效字符。")
        return '"' + value + '"'

    def test_connection(self):
        result = self._must("set -e\nsbatch --version\ncommand -v squeue >/dev/null\ncommand -v sacct >/dev/null\ncommand -v sha256sum >/dev/null\ncommand -v python3 >/dev/null",
                            "只读连接检查")
        versions = [line for line in result.splitlines() if re.fullmatch(r"slurm [A-Za-z0-9._+-]+", line)]
        if not versions:
            raise RemoteError("没有收到可识别的 Slurm 版本。")
        return versions[-1]

    def stage(self, where, files, directives):
        where = remote_path(where)
        hashes = "\n".join(f"{hexsum(data)}  {relpath(name)}" for name, data in sorted(files.items())) + "\n"
        inputs = hashes.encode()
        launcher = ("\n".join([
            "#!/bin/bash", *directives,
            "set -e", f"cd -- {quote(where)}",
            f"if ! printf '%s\\n' '{hexsum(inputs)}  .hpcwb/inputs.sha256' | sha256sum -c --status "
            "|| ! sha256sum -c --status .hpcwb/inputs.sha256; then",
            "  printf '%s\\n' HPCWB_INPUT_VERIFICATION_FAILED >&2",
            "  exit 72", "fi", "exec /bin/bash scripts/submit.slurm", "",
        ])).encode()
        payload = dict(files, **{".hpcwb/inputs.sha256": inputs, ".hpcwb/launch.slurm": launcher})
        upload = ("\n".join(f"{hexsum(data)}  {name}" for name, data in sorted(payload.items())) + "\n").encode()
        payload[".hpcwb/upload.sha256"] = upload
        parents = sorted({name.rpartition("/")[0] for name in payload if "/" in name})
        command = (f"set -e\nmkdir -p -- {quote(where.rpartition('/')[0])}\n"
                   f"mkdir -- {quote(where)}\ncd -- {quote(where)}\nmkdir -p -- " + " ".join(map(quote, parents)))
        self._must(command, "建立独立远端作业目录")
        with tempfile.TemporaryDirectory(prefix="hpcwb-stage-") as tmp:
            local = Path(tmp)
            commands = []
            for name, data in payload.items():
                target = local / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                commands.append("put " + self._sftp_arg(target.as_posix()) + " " + self._sftp_arg(f"{where}/{name}"))
            self._transfer(commands)
        return hexsum(upload)

    @staticmethod
    def _check_upload(seal):
        if not re.fullmatch(r"[0-9a-f]{64}", seal):
            raise ValueError("无效的上传校验值。")
        return (f"printf '%s\\n' '{seal}  .hpcwb/upload.sha256' | sha256sum -c --status "
                "&& sha256sum -c --status .hpcwb/upload.sha256")

    def submit(self, where, token, seal):
        where = remote_path(where)
        if not re.fullmatch(r"[0-9a-f]{32}", token):
            raise ValueError("无效的提交令牌。")
        script = "\n".join([
            f"if ! cd -- {quote(where)} || ! ({self._check_upload(seal)}); then",
            "  printf '%s\\n' HPCWB_REJECTED_BEFORE_SBATCH; exit 72", "fi",
            "mkdir -- .hpcwb/submit-once || exit 73",
            'for var in "${!SBATCH_@}"; do unset "$var"; done',
            f'jid=$(sbatch --parsable --comment=hpcwb:{token} --chdir={quote(where)} .hpcwb/launch.slurm) || exit 74',
            f"printf '%s\\t%s\\n' '{token}' \"$jid\" > .hpcwb/receipt.tmp || exit 75",
            "mv -- .hpcwb/receipt.tmp .hpcwb/receipt || exit 75",
            "printf 'HPCWB_JOBID=%s\\n' \"$jid\"",
        ])
        rc, out = self._remote(script, 90)
        if rc == 72 and out == "HPCWB_REJECTED_BEFORE_SBATCH":
            raise Rejected("提交前远端输入校验失败。")
        parsed = receipts(out)
        if rc or len(parsed) != 1:
            raise RemoteError("未能确认 Slurm 作业号。")
        return parsed[0]

    def status(self, job_ids):
        if not job_ids or any(not re.fullmatch(r"\d+", i) for i in job_ids):
            raise ValueError("作业号清单无效。")
        ids = ",".join(job_ids)
        # Only allocation rows from accounting. Active queue rows win over stale accounting rows.
        script = (
            "set -eo pipefail\n"
            "squeue --me -r -h -o '%i|%T||%Z' | sed 's/^/Q|/'\n"
            f"sacct -X -n -P -j {ids} --format=JobID%120,State%70,ExitCode%30,WorkDir%512 | sed 's/^/A|/'"
        )
        return parse_status(self._must(script, "查询 Slurm 状态"))

    def known_status(self, job_id):
        """Query one registered Slurm allocation and its array tasks."""
        if not isinstance(job_id, str) or not re.fullmatch(r"[1-9][0-9]{0,18}", job_id):
            raise ValueError("作业号无效。")
        script = (
            "set -eo pipefail\nexport LC_ALL=C\n"
            f"sacct -X -n -P -j {job_id} --format=JobID%120,State%70,ExitCode%30,WorkDir%512 | sed 's/^/A|/'\n"
            f"if queue=$(squeue --me --jobs={job_id} -r -h -o '%i|%T||%Z' 2>&1); then\n"
            "  printf '%s\\n' \"$queue\" | sed 's/^/Q|/'\n"
            "elif [[ \"$queue\" != *'Invalid job id specified'* ]]; then\n"
            "  exit 45\n"
            "fi"
        )
        rows = parse_status(self._must(script, "查询已登记 Slurm 作业", timeout=25))
        return {key: row for key, row in rows.items() if key == job_id or key.startswith(job_id + "_")}

    def reconcile(self, where, token, started_at):
        where = remote_path(where)
        if not re.fullmatch(r"[0-9a-f]{32}", token):
            raise ValueError("无效的提交令牌。")
        matches = set()
        rc, out = self._remote(f"if test -r {quote(where + '/.hpcwb/receipt')}; then cat -- {quote(where + '/.hpcwb/receipt')}; fi")
        if not rc:
            for line in out.splitlines():
                receipt = line.split("\t")
                if len(receipt) == 2 and receipt[0] == token and receipts("HPCWB_JOBID=" + receipt[1]):
                    matches.add(receipt[1])
        since = (datetime.fromisoformat(started_at) - timedelta(days=1)).date().isoformat()
        checks = [
            "squeue --me -r -h -o '%i|%k|%Z'",
            f"sacct -n -X -P -S {since} --format=JobID%120,Comment%120,WorkDir%512",
        ]
        for script in checks:
            try:
                rc, out = self._remote(script)
            except RemoteError:
                continue
            if rc:
                continue
            for line in out.splitlines():
                fields = [field.strip() for field in line.split("|")]
                if len(fields) == 3 and fields[1] == "hpcwb:" + token and fields[2] == where:
                    match = re.fullmatch(r"(\d+)(?:_\d+)?", fields[0])
                    if match:
                        matches.add(match[1])
        return matches

    def tail(self, where, choices, count):
        where = remote_path(where)
        args = " ".join(quote(relpath(n)) for n in choices)
        script = (f"set -e\ncd -- {quote(where)}\nfor name in {args}; do "
                  'if test -f "$name" && ! test -L "$name"; then '
                  f'printf "%s\\n" "$name"; tail -n {int(count)} -- "$name" | tail -c 262144; exit; fi; done; exit 44')
        out = self._must(script, "读取日志")
        name, _, content = out.partition("\n")
        return name, content

    def log_tails(self, where, requests, count, *, project_root=None):
        """Read bounded log tails, optionally with a pinned project and job directory."""
        where = remote_path(where)
        if project_root is not None:
            project_root = remote_path(project_root)
            if not where.startswith(project_root + "/"):
                raise ValueError("日志目录超出课题范围。")
        script = r"""
import json, sys
from pathlib import Path

requests, count, where, project = json.loads(sys.argv[1])
root = Path.cwd().resolve()
if project and root != Path(project).resolve() / Path(where).relative_to(project):
    raise SystemExit(46)
result = {}
for task, names in requests.items():
    for name in names:
        path = root / name
        if path.is_symlink() or root not in path.resolve().parents or not path.is_file():
            continue
        try:
            with path.open("rb") as stream:
                end = stream.seek(0, 2)
                start = max(0, end - 65536)
                stream.seek(start)
                rows = stream.read(65536).splitlines(keepends=True)
        except OSError:
            continue
        if start and len(rows) > 1:
            rows = rows[1:]
        result[task] = [name, b"".join(rows[-count:]).decode("utf-8", "replace")]
        break
print(json.dumps(result, ensure_ascii=True))
"""
        chunks = []
        group = {}
        for task, names in requests.items():
            clean = [relpath(name) for name in names]
            trial = {**group, task: clean}
            if group and len(json.dumps(trial)) > 8000:
                chunks.append(group)
                group = {task: clean}
            else:
                group = trial
        if group:
            chunks.append(group)
        logs = {}
        for group in chunks:
            args = json.dumps([group, int(count), where, project_root])
            python = "python3 -I -B -S" if project_root else "python3"
            command = f"cd -- {quote(where)} && {python} -c {quote(script)} {quote(args)}"
            logs.update(json.loads(self._must(command, "读取本轮日志")))
        return logs

    def gaussian_task_tail(self, where, task):
        """Read only the Gaussian array member selected by the submission manifest."""
        where = remote_path(where)
        if not re.fullmatch(r"[1-9][0-9]{0,7}", task):
            raise ValueError("Invalid array index")
        script = r"""
import json, os, re, stat, sys
from pathlib import Path

root, number = sys.argv[1:]
def read_file(path, tail=False):
    if path.resolve() != path or not path.is_file():
        raise ValueError
    fd = os.open(str(path), os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
                 | getattr(os, "O_BINARY", 0))
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError
        if tail:
            stream.seek(max(0, info.st_size - 131072))
            return stream.read(131072)
        if info.st_size > 1048576:
            raise ValueError
        return stream.read(1048576)

try:
    base = Path(root)
    inputs = base / "inputs"
    names = read_file(inputs / "candidates.txt").decode("ascii").splitlines()
    name = names[int(number) - 1]
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", name):
        raise ValueError
    folder = base / ("task_" + number)
    original = read_file(inputs / (name + ".gjf"))
    if not original or original != read_file(folder / (name + ".gjf")):
        raise ValueError
    log = folder / (name + ".log")
    if not log.exists():
        print(json.dumps({"status": "not_found"}))
    else:
        data = read_file(log, True).decode("utf-8", "replace")
        print(json.dumps({"status": "ok", "candidate": name, "text": data}))
except (IndexError, OSError, ValueError, RuntimeError):
    print(json.dumps({"status": "unverified"}))
"""
        command = f"python3 -I -B -S -c {quote(script)} {quote(where)} {quote(task)}"
        return json.loads(self._must(command, "读取已核实的 Gaussian 阵列日志", timeout=25))

    def cancel(self, jid, tasks):
        ids = [f"{jid}_{task}" for task in tasks] if tasks else [jid]
        if any(not re.fullmatch(r"\d+(?:_\d+)?", i) for i in ids):
            raise ValueError("取消的作业号无效。")
        self._must("scancel " + " ".join(ids), "取消作业")

    def inventory(self, where, *, results, include_large=False, include_binary=False):
        where = remote_path(where)
        settings = json.dumps([results, include_large, include_binary])
        code = r"""
import hashlib, json, os, pathlib, re, stat, sys
results, large, binary = json.loads(sys.argv[1])
paths = {}
skipped = 0
original = set()
if results:
    mf = pathlib.Path('.hpcwb/inputs.sha256')
    if mf.is_file():
        original = {line[66:] for line in mf.read_text().splitlines() if len(line) > 66}
for root, dirs, files in os.walk('.'):
    dirs[:] = [f for f in dirs if not f.startswith('.') and not pathlib.Path(root, f).is_symlink()]
    for name in files:
        p = pathlib.Path(root, name)
        relative = p.as_posix()
        if not all(re.fullmatch(r'[A-Za-z0-9_.-]+', part) for part in p.parts) or name.startswith('.'):
            skipped += 1
            continue
        if p.is_symlink() or not stat.S_ISREG(p.stat().st_mode) or relative in original:
            continue
        suffix = p.suffix.lower()
        if not results and suffix not in {'.slurm','.sh','.inp','.gjf','.com','.xyz','.py','.txt','.dat','.bas','.ecp','.json'}:
            continue
        size = p.stat().st_size
        blocked = suffix in {'.chk','.gbw','.rwf','.tmp','.ges','.densities'} or name.startswith('core.')
        if (not binary and blocked) or (not large and size > (50 if results else 2)*1024*1024):
            skipped += 1
            continue
        if len(paths) >= 2000:
            raise RuntimeError('too many files')
        digest = hashlib.sha256()
        with p.open('rb') as f:
            for block in iter(lambda: f.read(1024*1024), b''):
                digest.update(block)
        paths[relative] = {'bytes': size, 'sha256': digest.hexdigest()}
print(json.dumps({'files': paths, 'skipped': skipped}))
"""
        out = self._must(f"cd -- {quote(where)} && python3 -c {quote(code)} {quote(settings)}", "盘点远端文件", 120)
        obj = json.loads(out)
        return {relpath(name): meta for name, meta in obj["files"].items()}, obj["skipped"]

    def download(self, where, entries, local):
        where = remote_path(where)
        commands = []
        for name in entries:
            name = relpath(name)
            target = Path(local) / name
            target.parent.mkdir(parents=True, exist_ok=True)
            commands.append("get " + self._sftp_arg(f"{where}/{name}") + " " + self._sftp_arg(target.as_posix()))
        if commands:
            self._transfer(commands, timeout=300)
