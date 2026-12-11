"""Run the Gemini UI with the local Workbench and an offline Slurm simulator."""

import argparse
import json
import re
import sys
import tempfile
import webbrowser
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent
SOURCE = HERE
PREVIEW = HERE / "redesign_preview"
sys.path.insert(0, str(SOURCE))

from hpc_core import WorkbenchError
from hpc_trial_integration import TrialService, run_id
from hpc_trial_readonly import ReadOnlyTrialService
from hpc_trial_protocol import ui_locale

POST_ROUTES = {"batch_approve", "auto_policy", "batch_visibility", "preview_edit", "apply_edit",
               "preview_science_edit", "apply_science_edit", "save_full_edit", "advance_stage",
               "submit_auto", "simulate_policy_cases", "cancel_job", "return_for_revision", "mark_verified", "reset"}
MAX_BODY = 512 * 1024


def trial_javascript(source):
    """Adapt the served copy. The Gemini prototype on disk stays independent."""
    if "/locales/zh-CN.json" in source:
        return localized_javascript(source)
    limits = {"max_cpus_per_task": ("核数上限", 12), "max_mem_gb": ("内存上限（GiB）", 32),
              "max_walltime_hours": ("时限上限（小时）", 24), "max_array_tasks": ("数组任务数上限", 16)}
    limit_controls = "\n".join(
        f'<div class="field"><label for="{key}">{label}</label>'
        f'<input id="{key}" type="number" min="1" value="{value}" /></div>'
        for key, (label, value) in limits.items()
    )
    limit_values = ", ".join(f'{key}: Number(document.getElementById("{key}").value)' for key in limits)
    substitutions = (
        ('  state.runs = data.runs;',
         '''  const reviewed = new Map(state.runs.filter((r) => state.checkedPending.has(r.run_id))
    .map((r) => [r.run_id, [r.current_rev, r.review_hash]]));
  state.runs = data.runs;
  for (const record of state.runs) {
    const prior = reviewed.get(record.run_id);
    if (prior && (prior[0] !== record.current_rev || prior[1] !== record.review_hash)) {
      state.checkedPending.delete(record.run_id);
    }
  }'''),
        ('return ["QUEUED", "RUNNING", "CANCEL_REQUESTED"].includes(r.workflow_code);',
         'return ["QUEUED", "RUNNING", "CANCEL_REQUESTED", "SUBMITTING"].includes(r.workflow_code) '
         '|| (r.workflow_code === "PARTIAL_FAIL" && !r.terminal);'),
        ('return ["ARCHIVED", "PARTIAL_FAIL"].includes(r.workflow_code);',
         'return r.terminal && ["ARCHIVED", "PARTIAL_FAIL"].includes(r.workflow_code);'),
        ('          working_files: state.edit.fullFiles,',
         '          revision: detail.current_rev,\n          expected_hash: detail.working_hash,\n'
         '          working_files: state.edit.fullFiles,'),
        ('    state.batchApproveBanner = res.results;',
         '''    state.batchApproveBanner = res.results.map((item) =>
      ["SUBMIT_FAILED", "SUBMIT_UNKNOWN"].includes(item.record?.workflow_code)
        ? { run_id: item.run_id, error: item.record.home_summary }
        : item);
    res.results = state.batchApproveBanner;'''),
        ('      <div class="field" style="grid-column:1 / -1;">\n        <label>允许变动',
         limit_controls + '\n      <div class="field" style="grid-column:1 / -1;">\n        <label>允许变动'),
        ('      stages: [cand.stage, "CREST"],', '      stages: [cand.stage],'),
        ('limits: { max_cpus_per_task: 12, max_mem_gb: 32, max_walltime_hours: 24, max_array_tasks: 16 },',
         'limits: { ' + limit_values + ' },'),
        ('  document.getElementById("inspectPolicyBtn")?.addEventListener("click", openPolicyDetailModal);',
         '''  document.getElementById("inspectPolicyBtn")?.addEventListener("click", openPolicyDetailModal);
  document.getElementById("submitAutoDemoBtn")?.addEventListener("click", async () => {
    try {
      const record = state.runs.find((r) => r.run_id === "010_gaussian");
      await api("/api/submit_auto", {run_id: record.run_id, revision: record.current_rev, hash: record.review_hash});
      toast("模拟自动提交已记录");
      await refreshAll();
    } catch (err) {
      toast(err.message, true);
    }
  });'''),
        ('      <div class="policy-actions">',
         '''      <div class="policy-actions">
        ${pol.status === "enabled" && pol.remaining_submissions > 0 &&
          state.runs.some((r) => r.run_id === "010_gaussian" && r.editable)
          ? '<button class="btn btn-sm" id="submitAutoDemoBtn">试跑自动提交</button>' : ''}'''),
        ('init().catch((err) => toast(err.message, true));',
         '''init().catch((err) => toast(err.message, true));
setInterval(() => {
  const policy = state.context?.auto_policy;
  if (state.view === "home" && ["enabled", "paused"].includes(policy?.status) &&
      Date.parse(policy.expires_at) <= Date.now()) {
    refreshAll().catch((err) => toast(err.message, true));
  }
}, 1000);'''),
        ('<div>注意：此操作仅停止远端计算并记录审计事件，不会将记录移入「草稿回收站」或「终态归档」。</div>',
         '<div>本地模拟取消会记录审计事件，任务继续显示在原列表并等待模拟调度器确认。</div>'),
        ('远端取消 scancel', '模拟取消 scancel'),
    )
    for old, new in substitutions[:-1]:
        if source.count(old) != 1:
            raise RuntimeError("样机接口已变化，请核对试用适配。")
        source = source.replace(old, new, 1)
    return source.replace(*substitutions[-1])


def without_agent_notifications(source):
    # Only the integrated trial suppresses notification UI. The prototype stays independent.
    source = re.sub(r"(?ms)^(?:function renderReceiptBox|async function handleNotifyAgent)\([^\n]*\n.*?^}\n\n", "", source)
    source = re.sub(r"(?m)^.*(?:\$\{.*renderReceiptBox\(|const (?:showReceipt|isRevReq) =).*\n", "", source)
    source = re.sub(r'(?m)^  (?:host|document\.getElementById\("drawerBody"\))\.querySelectorAll\("\[data-notify-agent\]"\)\.forEach\(\(btn\) => \{\n[^\n]*\n  \}\);\n', "", source)
    return source

def localized_javascript(source):
    """Adapt only protocol differences in the localized static preview."""
    source = without_agent_notifications(source)
    source = re.sub(r'(?m)^.*t\("steps\.(?:headerSub|readonlyNotice)"\).*\n', "", source)
    substitutions = (
        ('async function ensureEditLoaded(runId) {',
         '''async function ensureEditLoaded(runId) {
  const loadToken = Symbol();
  state.edit.loadToken = loadToken;'''),
        ('  state.edit.runDetail = detail;',
         '''  if (state.edit.loadToken !== loadToken) return;
  state.edit.runDetail = detail;'''),
        ('  state.edit.preview = prev;',
         '''  if (state.edit.loadToken !== loadToken) return;
  state.edit.preview = prev;'''),
        ('        if (seq !== previewSeq) return;',
         '        if (seq !== previewSeq || state.edit.runId !== detail.run_id) return;'),
        ('  state.runs = data.runs;',
         '''  const selectedVersions = new Map(state.runs.filter((r) => state.checkedPending.has(r.run_id))
    .map((r) => [r.run_id, r.current_rev + ":" + r.review_hash]));
  state.runs = data.runs;
  for (const r of state.runs) {
    if (selectedVersions.has(r.run_id) && selectedVersions.get(r.run_id) !== r.current_rev + ":" + r.review_hash) {
      state.checkedPending.delete(r.run_id);
    }
  }'''),
        ('return r.calc_status === "failed" || r.workflow_code === "PARTIAL_FAIL";',
         'return r.calc_status === "failed";'),
        ('''id="drReturnAgentBtn">${esc(t("detail.btnReturnAgent"))}''',
         '''id="drReturnDraftBtn">${esc(t("draftReturn.action"))}'''),
        ('''t("detail.replyLabel")''',
         '''t("draftReturn.reasonLabel")'''),
        ('''t("detail.replyPlaceholder")''',
         '''t("draftReturn.reasonPlaceholder")'''),
        ('''<b>${esc(ev.event)}</b>''',
         '''<b>${esc(ev.event === "退回 Agent" ? t("draftReturn.audit") : ev.event)}</b>'''),
        ('''  document.getElementById("drReturnAgentBtn")?.addEventListener("click", async () => {
    const reply = document.getElementById("drHumanReply")?.value || "";
    try {
      await api("/api/return_for_revision", { run_id: r.run_id, human_reply: reply });
      toast(t("toast.returnedNoReceipt"));
      await refreshAll();
    } catch (err) {
      toast(err.message, true);
    }
  });''',
         '''  document.getElementById("drReturnDraftBtn")?.addEventListener("click", () => {
    const reply = document.getElementById("drHumanReply")?.value.trim();
    if (!reply) {
      toast(t("draftReturn.reasonRequired"), true);
      return;
    }
    showModal(`
      <h3 class="card-title">${esc(t("draftReturn.action"))}</h3>
      <div class="notice-banner warn">${esc(t("draftReturn.confirmBody", { run: r.run_id, rev: r.current_rev }))}</div>
      <div class="modal-actions">
        <button class="btn" id="modalCloseBtn">${esc(t("modal.cancelBtn"))}</button>
        <button class="btn btn-warn-outline" id="confirmReturnDraftBtn">${esc(t("draftReturn.confirm"))}</button>
      </div>
    `);
    document.getElementById("modalCloseBtn").addEventListener("click", closeModal);
    const confirm = document.getElementById("confirmReturnDraftBtn");
    confirm.addEventListener("click", async () => {
      confirm.disabled = true;
      try {
        await api("/api/return_for_revision", { run_id: r.run_id, revision: r.current_rev, expected_hash: r.review_hash, human_reply: reply });
        closeModal();
        toast(t("draftReturn.complete"));
        await refreshAll();
      } catch (err) {
        confirm.disabled = false;
        toast(err.message, true);
      }
    });
  });'''),
        ('const val = el.dataset.qeType === "checkbox" ? (el.checked ? "true" : "false") : el.value.trim();',
         'const val = el.dataset.qeType === "checkbox" ? (el.checked ? "true" : "false") : el.value;'),
        ('                if (f.control === "checkbox") {',
         '''                if (f.control === "textarea") {
                  return `<div class="field">
                    <label>${esc(t(f.label_key))}</label>
                    <textarea class="mono" rows="4" data-qe-key="${esc(f.key)}" data-qe-type="textarea">${esc(curVal)}</textarea>
                    <span class="field-hint">${esc(t(f.hint_key))}</span>
                  </div>`;
                }
                if (f.control === "checkbox") {'''),
        ('<button class="btn btn-sm" data-open-detail="${esc(step.run_id)}">${esc(t("steps.btnViewDetail"))}</button>',
         '${step.run_id ? `<button class="btn btn-sm" data-open-detail="${esc(step.run_id)}">${esc(t("steps.btnViewDetail"))}</button>` : ""}'),
    )
    for old, new in substitutions:
        if old in source:
            # If the source already has a textarea for scientific fields, preserve its renderer.
            if 'data-qe-type="textarea"' in new and 'data-qe-type="textarea"' in source:
                continue
            source = source.replace(old, new, 1)
    return source


def frontend_locale(path):
    messages = json.loads(path.read_text(encoding="utf-8"))
    for key, value in ui_locale(path.stem).items():
        *parents, name = key.split(".")
        section = messages
        for part in parents:
            section = section.setdefault(part, {})
        if key in {"nav.steps", "sidebar.stepsMiniTitle", "sidebar.stepsMiniLink", "home.viewStepsBtn",
                   "steps.headerTitle", "steps.workflowSwitchLabel", "steps.stepCountBadge"}:
            section[name] = value
        else:
            section.setdefault(name, value)
    for status in ("cancelled", "unverified"):
        messages.setdefault("calcStatus", {}).setdefault(status, ui_locale(path.stem)["calculation." + status])
    return json.dumps(messages, ensure_ascii=False).encode()


def handler_for(service, port, assets):
    host = f"127.0.0.1:{port}"
    origin = f"http://{host}"
    read_only = getattr(service, "read_only", False)

    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(5)

        def log_message(self, *args):
            pass

        def send_bytes(self, status, data, mime):
            self.send_response(status)
            self.send_header("Content-Type", mime)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy",
                             "default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
                             "connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; "
                             "base-uri 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(data)

        def send_json(self, status, value):
            self.send_bytes(status, json.dumps(value, ensure_ascii=False, allow_nan=False).encode(),
                            "application/json; charset=utf-8")

        def accepted_host(self):
            return self.headers.get_all("Host") == [host] and self.path.startswith("/") and not self.path.startswith("//")

        def do_GET(self):
            if not self.accepted_host():
                self.send_json(403, {"error": "只接受本试用地址的请求。"})
                return
            path = urlsplit(self.path)
            if path.path in assets:
                data, mime = assets[path.path]
                self.send_bytes(200, data, mime)
                return
            try:
                with service.lock:
                    if path.path == "/api/project" and not path.query:
                        result = service.project()
                    elif path.path == "/api/locales":
                        query = parse_qs(path.query, strict_parsing=True, max_num_fields=1)
                        if set(query) != {"locale"} or len(query["locale"]) != 1:
                            raise WorkbenchError("Unsupported locale.")
                        locale = query["locale"][0]
                        result = {"locale": locale, "messages": ui_locale(locale)}
                    elif path.path == "/api/run":
                        query = parse_qs(path.query, strict_parsing=True, max_num_fields=1)
                        if set(query) != {"id"} or len(query["id"]) != 1:
                            raise WorkbenchError("请指定一个模拟轮次。")
                        key = run_id(query["id"][0])
                        result = service.run(key) if read_only else service.decorate(service.work.get(key))
                    elif read_only and path.path in {"/api/live_status", "/api/live_log"}:
                        if self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin":
                            self.send_json(403, {"error": ui_locale()["readOnly.requestRejected"]})
                            return
                        is_log = path.path == "/api/live_log"
                        expected = {"id", "task"} if is_log else {"id"}
                        query = parse_qs(path.query, strict_parsing=True, max_num_fields=len(expected))
                        if query.keys() != expected or any(len(values) != 1 for values in query.values()):
                            raise WorkbenchError("invalid query")
                        key = run_id(query["id"][0])
                        result = service.live_log(key, query["task"][0]) if is_log else service.live_status(key)
                    else:
                        self.send_json(404, {"error": "入口不存在。"})
                        return
                self.send_json(200, result)
            except ValueError as exc:
                self.send_json(400, {"error": ui_locale()["readOnly.badQuery"] if read_only else str(exc)})
            except FileNotFoundError:
                self.send_json(404, {"error": ui_locale()["readOnly.missing"] if read_only else "模拟轮次不存在。"})
            except (OSError, KeyError, TypeError):
                if not read_only:
                    raise
                self.send_json(500, {"error": ui_locale()["readOnly.readFailed"]})

        def do_POST(self):
            if (not self.accepted_host() or self.headers.get_all("Origin") != [origin]
                    or self.headers.get("Sec-Fetch-Site", "same-origin") != "same-origin"):
                self.send_json(403, {"error": "拒绝跨站变更请求。"})
                return
            if read_only:
                # A bounded drain lets the browser receive the rejection before the socket closes.
                length = self.headers.get("Content-Length", "")
                if not self.headers.get("Transfer-Encoding") and re.fullmatch(r"[0-9]{1,6}", length) and int(length) <= MAX_BODY:
                    self.rfile.read(int(length))
                self.send_json(403, {"error": ui_locale()["readOnly.requestRejected"]})
                return
            path = urlsplit(self.path)
            route = path.path.removeprefix("/api/")
            if path.query or path.path != f"/api/{route}" or route not in POST_ROUTES:
                self.send_json(404, {"error": "入口不存在。"})
                return
            length = self.headers.get_all("Content-Length") or []
            if (self.headers.get("Transfer-Encoding") or len(length) != 1
                    or not re.fullmatch(r"[1-9][0-9]{0,5}", length[0]) or int(length[0]) > MAX_BODY):
                self.send_json(413, {"error": "请求体大小无效。"})
                return
            if self.headers.get_all("Content-Type") != ["application/json"]:
                self.send_json(415, {"error": "只接受 application/json。"})
                return
            try:
                def invalid_constant(_):
                    raise WorkbenchError("请求包含无效数值。")

                body = json.loads(self.rfile.read(int(length[0])).decode(), parse_constant=invalid_constant)
                with service.lock:
                    result = service.post(route, body)
                self.send_json(200, result)
            except (ValueError, OverflowError, RecursionError) as exc:
                self.send_json(400, {"error": str(exc)})
            except FileNotFoundError:
                self.send_json(404, {"error": "模拟轮次不存在。"})

    return Handler


def main():
    parser = argparse.ArgumentParser(description="启动 Gemini × Workbench 本地离线试用")
    parser.add_argument("--port", type=int, default=0, help="环回监听端口，默认自动选择")
    parser.add_argument("--no-open", action="store_true", help="仅监听，不打开浏览器")
    parser.add_argument("--project", type=Path, help=ui_locale()["readOnly.projectHelp"])
    args = parser.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    preview = PREVIEW
    html = (preview / "index.html").read_bytes()
    javascript = (preview / "app.js").read_text(encoding="utf-8")
    localized_preview = "/locales/zh-CN.json" in javascript
    served_script = trial_javascript(javascript)
    if args.project is not None:
        if not localized_preview:
            parser.error(ui_locale()["readOnly.previewRequired"])
        served_script += "\n" + (HERE / "hpc_trial_readonly.js").read_text(encoding="utf-8")
    elif localized_preview:
        served_script += "\n" + (HERE / "hpc_trial_policy.js").read_text(encoding="utf-8")
    assets = {
        "/": (html, "text/html; charset=utf-8"),
        "/index.html": (html, "text/html; charset=utf-8"),
        "/styles.css": ((preview / "styles.css").read_bytes(), "text/css; charset=utf-8"),
        "/app.js": (served_script.encode(),
                    "application/javascript; charset=utf-8"),
    }
    if localized_preview:
        assets["/locales/zh-CN.json"] = (frontend_locale(preview / "locales" / "zh-CN.json"),
                                        "application/json; charset=utf-8")
    with ExitStack() as resources:
        if args.project is None:
            folder = resources.enter_context(tempfile.TemporaryDirectory(prefix="hpc-workbench-offline-demo-"))
            service = TrialService(folder, localized_preview=localized_preview)
        else:
            try:
                service = ReadOnlyTrialService(args.project)
            except (OSError, ValueError, KeyError, TypeError):
                parser.error(ui_locale()["readOnly.badProject"])
        with ThreadingHTTPServer(("127.0.0.1", args.port), BaseHTTPRequestHandler) as server:
            port = server.server_address[1]
            server.RequestHandlerClass = handler_for(service, port, assets)
            url = f"http://127.0.0.1:{port}/"
            print(url, flush=True)
            if not args.no_open:
                webbrowser.open(url)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
