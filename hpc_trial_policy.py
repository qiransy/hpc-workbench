"""Project-scoped automatic submission rules shared by desktop and Agent CLI."""

import difflib
import math
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from hpc_core import SCRIPT, Workbench, WorkbenchError, directives, grant_bounds, je, locked, manifest, now, sha, write, xyz_coordinates
from hpc_science_edit import scientific_preview
from hpc_batch import eligible


SCIENCE_KINDS = {
    "CREST": {"energy_window": "range", "method": "choices", "solvent": "choices",
              "charge": "range", "unpaired": "range"},
    "ORCA": {"scf.maxiter": "range", "scf.tolenergy": "range", "geom.maxiter": "range",
             "elprop.quadrupole": "choices"},
}


def science_kind(stage, field):
    if stage in {"ORCA", "NQCC"} and field.startswith("basis.newgto."):
        return "choices"
    return SCIENCE_KINDS.get("ORCA" if stage == "NQCC" else stage, {}).get(field)


def within(value, scope):
    if scope["kind"] == "choices":
        return value in scope["values"]
    try:
        number = Decimal(value.replace("D", "e").replace("d", "e"))
        return number.is_finite() and Decimal(str(scope["min"])) <= number <= Decimal(str(scope["max"]))
    except InvalidOperation:
        return False


class PolicyReviewRequired(WorkbenchError):
    def __init__(self, reason, evidence=None, changed_files=()):
        super().__init__(reason)
        self.evidence = evidence
        self.changed_files = changed_files


class ProjectPolicyWorkbench(Workbench):
    def template_options(self, runs=None):
        options = []
        for run in self._runs() if runs is None else runs:
            if not self.can_void_draft(run) or run.get("visibility", "visible") != "visible" or run["questions"]:
                continue
            files = self._files(run, run["current_rev"])
            try:
                rows = directives(files[SCRIPT])
                limits = grant_bounds(files)
                partition = next(row.split("=", 1)[1] for row in rows if row.startswith("#SBATCH --partition="))
                coords = [name for name in files if name.startswith("inputs/") and name.lower().endswith(".xyz")
                          and xyz_coordinates(files[name])]
                rule = dict(template_run_id=run["run_id"], revision=run["current_rev"], hash=run["review_hash"],
                            stages=[run["stage"]], partitions=[partition], coordinate_paths=coords, limits=limits)
                self._check_policy_files(self._compile_auto_rule(rule), run, files)
            except (StopIteration, WorkbenchError):
                continue
            listing, _ = scientific_preview(files, run["stage"])
            science = []
            for item in listing["files"]:
                path = item["path"]
                selected, _ = scientific_preview(files, run["stage"], path)
                for field in selected["fields"]:
                    kind = science_kind(run["stage"], field["id"])
                    if kind:
                        science.append(dict(field, path=path, kind=kind))
            options.append(dict(template_run_id=run["run_id"], revision=run["current_rev"], hash=run["review_hash"],
                                program="ORCA" if run["stage"] == "NQCC" else run["stage"], note=run["note"],
                                partitions=[partition], coordinate_paths=coords, limits=limits, science=science))
        return options

    def _build_rule(self, source):
        run = self._load(source["template_run_id"])
        rule = self._compile_auto_rule({**source, "stages": [run["stage"]]})
        baseline = self._files(run, rule["revision"])
        if "coordinate_group" in source:
            group = eligible(run, baseline)["group_id"]
            if group != source["coordinate_group"] or source.get("scientific_fields") or rule["coordinate_paths"]:
                raise WorkbenchError("本批只允许变更坐标。")
            rule.update(coordinate_group=group, batch_id=run["batch"]["id"], purpose=run["batch"]["purpose"],
                        target_hash=sha(je(self.config)))
        declared = source.get("scientific_fields", {})
        if type(declared) is not dict or len(declared) > 16:
            raise WorkbenchError("科学参数授权格式无效。")
        for path, fields in declared.items():
            editable, _ = scientific_preview(baseline, run["stage"], path)
            current = {field["id"]: field["value"] for field in editable["fields"]}
            if not isinstance(fields, dict) or not fields or editable["status"] != "ready":
                raise WorkbenchError("模板中无法定位授权的科学字段。")
            for name, scope in fields.items():
                kind = science_kind(run["stage"], name)
                if name not in current or type(scope) is not dict or kind is None or scope.get("kind") != kind:
                    raise WorkbenchError("该科学字段无法单独授权。整个 route 和复合关键词保持锁定。")
                if kind == "range":
                    if (scope.keys() != {"kind", "min", "max"} or
                            any(type(scope[key]) not in {int, float} or not math.isfinite(scope[key])
                                for key in ("min", "max"))):
                        raise WorkbenchError("请填写有限的科学参数范围。")
                else:
                    values = scope.get("values")
                    if (scope.keys() != {"kind", "values"} or type(values) is not list or not 1 <= len(values) <= 20 or
                            any(not isinstance(value, str) or not value or len(value) > 128 for value in values)):
                        raise WorkbenchError("请列出明确允许的科学参数值。")
                    for value in values:
                        scientific_preview(baseline, run["stage"], path, {name: value})
                if not within(current[name], scope):
                    raise WorkbenchError("允许范围必须包含已审阅的模板值。")
        return dict(rule, rule_id="R" + uuid.uuid4().hex[:10], status="enabled", epoch=0,
                    scientific_fields=declared)

    def auto_policy(self, action="view", payload=None):
        data = payload or {}
        if not (("rules" in data and action == "enable") or "rule_id" in data):
            return super().auto_policy(action, payload)
        with locked(self.lock):
            runs = self._runs()
            policy = self._policy_view(runs)
            if action == "enable":
                if policy["status"] not in {"disabled", "revoked", "expired"}:
                    raise WorkbenchError("请先撤销当前批次，再重新确认规则。")
                rules = data["rules"]
                if (not isinstance(rules, list) or not 1 <= len(rules) <= 20 or
                        len({row["template_run_id"] for row in rules}) != len(rules)):
                    raise WorkbenchError("请选择互不重复的冻结模板。")
                count, hours = data["max_submissions"], data["valid_hours"]
                if (type(count) is not int or not 1 <= count <= 100 or
                        type(hours) not in {int, float} or not 0 < hours <= 168):
                    raise WorkbenchError("请指定有效的批次次数和有效期。")
                compiled = [self._build_rule(rule) for rule in rules]
                policy = dict(status="enabled", policy_id="A" + uuid.uuid4().hex[:12], pause_epoch=0,
                              events=policy.get("events", []),
                              max_submissions=count, rules=compiled,
                              expires_at=(datetime.now(timezone.utc) + timedelta(hours=hours)).isoformat())
            else:
                rule = next((row for row in policy.get("rules", []) if row["rule_id"] == data["rule_id"]), None)
                if policy["status"] not in {"enabled", "paused"} or not rule or rule["status"] == "revoked":
                    raise WorkbenchError("此规则已终止，须重新确认。")
                allowed = {"enabled": {"pause": "paused", "revoke": "revoked"},
                           "paused": {"resume": "enabled", "revoke": "revoked"}}
                if action not in allowed[rule["status"]]:
                    raise WorkbenchError("此规则当前不能执行该操作。")
                rule["status"] = allowed[rule["status"]][action]
                rule["epoch"] += 1
            policy.pop("remaining_submissions", None)
            event = dict(at=now(), action=action, policy_id=policy["policy_id"], rule_id=data.get("rule_id"))
            if action == "enable":
                event.update(expires_at=policy["expires_at"], max_submissions=policy["max_submissions"],
                             rules=[{key: value for key, value in rule.items() if key != "template"}
                                    for rule in policy["rules"]])
            policy["events"] = [*policy.get("events", []), event]
            write(self.root / "auto_policy.json", je(policy))
            return self._policy_view(runs)

    def _rule_current(self, rule):
        try:
            run = self._load(rule["template_run_id"])
        except (ValueError, OSError):
            return False
        return (run.get("visibility", "visible") == "visible" and run["current_rev"] == rule["revision"] and
                run["review_hash"] == rule["hash"] and run["working_hash"] == rule["hash"] and
                run["workflow_code"] not in {"REVISION_REQ", "VOIDED", "SUPERSEDED"})

    def _compare_rule(self, rule, run, files):
        baseline = self._files(self._load(rule["template_run_id"]), rule["revision"])
        if "coordinate_group" in rule:
            if (rule["target_hash"] != sha(je(self.config)) or sha(je(manifest(baseline))) != rule["hash"]
                    or eligible(run, files)["group_id"] != rule["coordinate_group"]):
                raise WorkbenchError("批次、计算设置或目标已变化，请单独审批。")
            # The identical script and all non-coordinate bytes were matched above.
            self._check_policy_files(rule, run, baseline)
            return
        shadow = dict(files)
        for path, fields in rule["scientific_fields"].items():
            if path not in files or files[path] == baseline[path]:
                continue
            candidate, _ = scientific_preview(files, run["stage"], path)
            current = {field["id"]: field["value"] for field in candidate["fields"]}
            if candidate["status"] != "ready" or not fields.keys() <= current.keys():
                raise WorkbenchError("候选输入的科学字段无法可靠定位。")
            changes = {name: current[name] for name in fields}
            for name, value in changes.items():
                if not within(value, fields[name]):
                    raise WorkbenchError(f"科学参数超出授权范围：{name}")
            _, rebuilt = scientific_preview(baseline, run["stage"], path, changes)
            if rebuilt[path] != files[path]:
                raise WorkbenchError(f"存在未授权的科学参数或其他字节变动：{path}")
            shadow[path] = baseline[path]
        self._check_policy_files(rule, run, shadow)

    def _manual_evidence(self, rule, run, files):
        """Explain a refusal only when the frozen baseline and changed spans are provable."""
        if not self._rule_current(rule):
            return None
        try:
            baseline = self._files(self._load(rule["template_run_id"]), rule["revision"])
            if files.keys() != baseline.keys() or sha(je(manifest(baseline))) != rule["hash"]:
                return None
            rows, differences = [], []
            for path in sorted(files):
                before, after = baseline[path], files[path]
                if before == after:
                    continue
                if path not in rule["coordinate_paths"] or not xyz_coordinates(after):
                    old, _ = scientific_preview(baseline, run["stage"], path)
                    new, _ = scientific_preview(files, run["stage"], path)
                    old_fields = {field["id"]: field for field in old["fields"]}
                    new_fields = {field["id"]: field["value"] for field in new["fields"]}
                    if old["status"] != "ready" or new["status"] != "ready" or old_fields.keys() != new_fields.keys():
                        return None
                    changes = {key: value for key, value in new_fields.items() if value != old_fields[key]["value"]}
                    _, rebuilt = scientific_preview(baseline, run["stage"], path, changes)
                    if rebuilt[path] != after:
                        return None
                    bounds = rule["scientific_fields"].get(path, {})
                    for key, value in changes.items():
                        scope = bounds.get(key)
                        if scope is None or not within(value, scope):
                            rows.append(dict(path=path, field=key, label_key=old_fields[key]["label_key"],
                                             before=old_fields[key]["value"], after=value, scope=scope))
                diff = difflib.unified_diff(before.decode().splitlines(keepends=True),
                                            after.decode().splitlines(keepends=True),
                                            fromfile=f"a/{path}", tofile=f"b/{path}")
                differences.extend(line if line.endswith(("\n", "\r")) else line + "\n\\ No newline at end of file\n" for line in diff)
            if rows:
                return dict(template_run_id=rule["template_run_id"], revision=rule["revision"],
                            rows=rows, diff="".join(differences))
        except (ValueError, OSError):
            return None
        return None

    def _select_auto_rule(self, policy, run, files):
        if "rules" not in policy:
            if not self._rule_current(policy):
                raise WorkbenchError("匹配模板的冻结版本已变化，请人工审批。")
            return super()._select_auto_rule(policy, run, files)
        matches, reasons = [], []
        candidates = [rule for rule in policy["rules"] if run["stage"] in rule["stages"]]
        for rule in candidates:
            try:
                self._compare_rule(rule, run, files)
            except (ValueError, OSError) as exc:
                reasons.append(str(exc))
            else:
                matches.append(rule)
        if len(matches) > 1:
            raise WorkbenchError("同时符合多条模板规则，请人工审批。")
        if not matches:
            if len(candidates) == 1:
                rule = candidates[0]
                frozen = rule["template"] if self._rule_current(rule) else {}
                changes = sorted(path for path in frozen.keys() | files.keys()
                                 if path not in frozen or path not in files or frozen[path] != sha(files[path]))
                raise PolicyReviewRequired(reasons[0], self._manual_evidence(rule, run, files),
                                           changes if frozen else [])
            raise WorkbenchError("没有唯一匹配的模板规则。" + "；".join(dict.fromkeys(reasons)))
        rule = matches[0]
        if rule["status"] != "enabled":
            raise WorkbenchError("匹配规则已暂停。" if rule["status"] == "paused" else "匹配规则已撤销。")
        if not self._rule_current(rule):
            raise WorkbenchError("匹配模板的冻结版本已变化，请人工审批。")
        return rule

    def _auto_policy_current(self, policy, policy_id, epoch, selected_rule):
        if not super()._auto_policy_current(policy, policy_id, epoch, selected_rule):
            return False
        if selected_rule is None:
            return self._rule_current(policy)
        rule = next((row for row in policy["rules"] if row["rule_id"] == selected_rule["rule_id"]), None)
        return bool(rule and rule["status"] == "enabled" and rule["epoch"] == selected_rule["epoch"]
                    and self._rule_current(rule))


class DesktopSubmissionWorkbench(ProjectPolicyWorkbench):
    def _submission_preflight(self):
        self.transport.test_connection()


# Existing browser simulation imports this name.
DemoPolicyWorkbench = ProjectPolicyWorkbench
