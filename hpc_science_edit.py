"""Discover and edit only explicitly recognized scientific input spans."""

import difflib
import re
from dataclasses import dataclass
from pathlib import PurePosixPath

from hpc_trial_protocol import is_gaussian_input, replace_route, route_region

CREST_FILE = "scripts/submit.slurm"
REAL = r"[0-9]+(?:\.[0-9]+)?"
CREST_FIELDS = {
    "method": (r"-{1,2}(?:gfn0|gfn1|gfn2|gfnff)", None, r"-{1,2}(?:gfn0|gfn1|gfn2|gfnff)"),
    "energy_window": (r"-{1,2}ewin", REAL, REAL),
    "solvent": (r"-{1,2}(?:alpb|gbsa)", r"[A-Za-z0-9_]+", r"[A-Za-z0-9_]+"),
    "charge": (r"-{1,2}chrg", r"[+-]?[0-9]+", r"[+-]?[0-9]+"),
    "unpaired": (r"-{1,2}uhf", r"[0-9]+", r"[0-9]+"),
    "nci": (r"-{1,2}nci", None, r"(?:-{1,2}nci)?"),
}
ORCA_FIELDS = {
    "scf": {"maxiter": r"[1-9][0-9]*", "tolenergy": r"[0-9]+(?:\.[0-9]*)?(?:[eEdD][+-]?[0-9]+)?"},
    "geom": {"maxiter": r"[1-9][0-9]*"},
    "elprop": {"quadrupole": r"(?:true|false)"},
    "eprnmr": {"nuclei": r"all[ \t]+[A-Za-z]{1,2}[ \t]*\{[A-Za-z0-9_,= \t]+\}"},
}
ORCA_KEYWORDS = r"[A-Za-z0-9_+./*(),=:\[\] \t-]+"


@dataclass(frozen=True)
class EditField:
    key: str
    start: int
    end: int
    pattern: str
    label_key: str
    format: str = "line"

    def value(self, content):
        return content[self.start:self.end].decode("ascii")

    def replace(self, content, value):
        if not re.fullmatch(self.pattern, value, re.I) or (not value.strip() and self.key != "nci"):
            raise ValueError("科学参数值不符合该字段的格式。")
        return content[:self.start] + value.encode("ascii") + content[self.end:]


def crest_fields(content):
    rows = []
    for line in re.finditer(rb"(?m)^[ \t]*(?:exec[ \t]+)?crest(?=[ \t])[^\r\n]*", content):
        rows.append(line)
    # Multiple launches, shell expansions, wrappers and redirects require full review.
    if len(rows) != 1:
        return []
    row = rows[0]
    body = row[0].decode("ascii")
    token = r"(?:[-A-Za-z0-9_+./]+|\$\{SLURM_CPUS_PER_TASK\}|\$SLURM_CPUS_PER_TASK)"
    if not re.fullmatch(r"[ \t]*(?:exec[ \t]+)?crest[ \t]+[A-Za-z0-9_./-]+\.xyz(?:[ \t]+" + token + r")+[ \t]*", body):
        return []
    tokens = list(re.finditer(r"\S+", body))
    result = []
    for identifier, (flag, original, allowed) in CREST_FIELDS.items():
        matches = [i for i, token in enumerate(tokens) if re.fullmatch(flag, token[0], re.I)]
        if len(matches) > 1:
            return []
        if not matches:
            continue
        position = matches[0] + (original is not None)
        if position >= len(tokens) or (original and not re.fullmatch(original, tokens[position][0], re.I)):
            return []
        token = tokens[position]
        result.append(EditField(identifier, row.start() + token.start(), row.start() + token.end(),
                                allowed, "editor.crest." + identifier))
    return result


def orca_fields(content):
    if re.search(rb"(?im)^[ \t]*(?:\$new_job|%coords)\b", content):
        return []
    result, block, nested_basis, coordinates = [], None, False, False
    for line in re.finditer(rb"[^\r\n]+", content):
        # One byte per character keeps offsets exact and leaves unrelated text untouched.
        body = line[0].decode("latin-1")
        code = body.split("#", 1)[0].rstrip()
        stripped = code.strip()
        if not stripped:
            continue
        if coordinates:
            coordinates = stripped != "*"
            continue
        if stripped.startswith("*"):
            if block:
                return []
            coordinates = re.match(r"(?i)\*[ \t]+(?:xyz|int|gzmt)(?:[ \t]|$)", stripped) is not None
            continue
        if re.fullmatch(r"end", stripped, re.I):
            if nested_basis:
                nested_basis = False
            elif block:
                block = None
            else:
                return []
            continue
        if stripped.startswith("%"):
            if block:
                return []
            header = re.fullmatch(r"%([A-Za-z][A-Za-z0-9_]*)(?:[ \t]+(.+))?", stripped)
            if not header:
                return []
            name, remainder = header[1].lower(), header[2]
            if remainder:
                if name not in {"maxcore", "moinp", "base"} and not (
                    name == "pal" and re.fullmatch(r"nprocs[ \t]+[1-9][0-9]*[ \t]+end", remainder, re.I)
                ):
                    return []
            else:
                block = name
            continue
        if block == "basis":
            match = re.fullmatch(r'[ \t]*NewGTO[ \t]+([A-Za-z]{1,2})[ \t]+"([A-Za-z0-9_+()./-]+)"(?:[ \t]+(end))?', code, re.I)
            if match and not nested_basis:
                result.append(EditField("basis.newgto." + match[1].lower(), line.start() + match.start(2),
                                        line.start() + match.end(2), r"[A-Za-z0-9_+()./-]+", "editor.orca.basis.newgto"))
                nested_basis = not match[3]
            elif not re.fullmatch(r"[ \t]*DelECP[ \t]+[A-Za-z]{1,2}", code, re.I) or nested_basis:
                return []
        elif block in ORCA_FIELDS:
            match = re.fullmatch(r"[ \t]*([A-Za-z][A-Za-z0-9_]*)[ \t]*(?:=[ \t]*|[ \t]+)([^ \t].*)", code)
            field = match[1].lower() if match else None
            if field not in ORCA_FIELDS[block] or not re.fullmatch(ORCA_FIELDS[block][field], match[2], re.I):
                return []
            key = block + "." + field
            result.append(EditField(key, line.start() + match.start(2), line.start() + match.end(2),
                                    ORCA_FIELDS[block][field], "editor.orca." + key))
        elif block is None and stripped.startswith("!"):
            match = re.fullmatch(r"[ \t]*![ \t]*(\S.*)", code)
            if not match or not re.fullmatch(ORCA_KEYWORDS, match[1]):
                return []
            result.append(EditField("keywords", line.start() + match.start(1), line.start() + match.end(1),
                                    ORCA_KEYWORDS, "editor.orca.keywords"))
    if block or nested_basis or coordinates or len({field.key for field in result}) != len(result):
        return []
    return result


def gaussian_fields(content):
    region = route_region(content)
    if not region:
        return []

    class RouteField(EditField):
        def value(self, content):
            return region[3]

        def replace(self, content, value):
            return replace_route(content, region, value)[0]

    return [RouteField("route", region[0], region[1], "", "editor.gaussian.route", "multiline")]


def orca_input(path):
    return PurePosixPath(path).suffix.lower() == ".inp"


EDITORS = {
    "CREST": (lambda path: path == CREST_FILE, crest_fields),
    "Gaussian": (is_gaussian_input, gaussian_fields),
    "ORCA": (orca_input, orca_fields),
    "NQCC": (orca_input, orca_fields),
}


def scientific_preview(files, program, path=None, changes=None):
    accept, discover = EDITORS.get(program, (lambda path: False, None))
    index = {}
    for name, content in files.items():
        if accept(name):
            try:
                index[name] = discover(content)
            except UnicodeError:
                index[name] = []
    available = [dict(path=name, status="ready" if fields else "full_edit")
                 for name, fields in sorted(index.items())]
    selected = index.get(path, [])
    result = dict(program=program, files=available, path=path, fields=[], diff="")
    if path is None and not changes:
        return dict(**result, status="ready" if any(index.values()) else "full_edit"), files
    fields = {field.key: field for field in selected}
    if not fields or (changes and set(changes) - fields.keys()):
        return dict(**result, status="full_edit", reason_key="editor.unrecognized"), files
    before = files[path]
    result["fields"] = [dict(id=field.key, label_key=field.label_key, format=field.format, value=field.value(before))
                        for field in selected]
    after = before
    for key in sorted(changes or {}, key=lambda name: fields[name].start, reverse=True):
        after = fields[key].replace(after, changes[key])
    if after != before:
        rows = difflib.unified_diff(before.decode("utf-8", errors="backslashreplace").splitlines(keepends=True),
                                    after.decode("utf-8", errors="backslashreplace").splitlines(keepends=True),
                                    fromfile=path, tofile=path, n=2)
        result["diff"] = "".join(row if row.endswith(("\n", "\r")) else row + "\n\\ No newline at end of file\n" for row in rows)
    return dict(**result, status="ready"), {**files, path: after}
