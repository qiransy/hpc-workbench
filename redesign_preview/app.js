"use strict";

const EDITABLE_CODES = new Set(["DRAFT", "PENDING_REVIEW", "NEEDS_INPUT", "REVISION_REQ", "SUBMIT_FAILED"]);
const ACTIVE_CODES = new Set(["QUEUED", "RUNNING", "CANCEL_REQUESTED"]);

const state = {
  locale: {},
  context: null,
  runs: [],
  view: "home",
  filter: "all",
  search: "",
  selectedRunId: "004_gaussian",
  selectedWorkflowId: null,
  checkedPending: new Set(),
  checkedTrash: new Set(),
  checkedArchive: new Set(),
  batchApproveBanner: null,
  edit: {
    runId: "004_gaussian",
    mode: "quick",
    runDetail: null,
    changes: {},
    preview: null,
    fullFile: "scripts/submit.slurm",
    fullFiles: {},
    fullNote: "",
    fullRemoteDir: "",
  },
  drawerRunId: null,
  drawerDetail: null,
  drawerTailTask: null,
};

function t(key, vars = {}) {
  const parts = String(key || "").split(".");
  let cur = state.locale;
  for (const p of parts) {
    if (cur && typeof cur === "object" && p in cur) cur = cur[p];
    else {
      cur = null;
      break;
    }
  }
  const tpl = typeof cur === "string" ? cur : key;
  return tpl.replace(/\{([A-Za-z0-9_]+)\}/g, (_, name) => (name in vars ? String(vars[name]) : `{${name}}`));
}

function esc(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

async function api(path, body = null) {
  const opts = body === null
    ? { method: "GET" }
    : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) };
  const res = await fetch(path, opts);
  const data = await res.json();
  if (!res.ok || data.error) {
    throw new Error(data.error || `HTTP ${res.status}`);
  }
  return data;
}

function toast(msg, isError = false) {
  const stack = document.getElementById("toastStack");
  const el = document.createElement("div");
  el.className = "toast" + (isError ? " error" : "");
  el.textContent = msg;
  stack.appendChild(el);
  setTimeout(() => el.remove(), 4000);
}

function applyStaticTranslations() {
  document.querySelectorAll("[data-i18n]").forEach((el) => {
    el.textContent = t(el.dataset.i18n);
  });
  document.querySelectorAll("[data-i18n-placeholder]").forEach((el) => {
    el.placeholder = t(el.dataset.i18nPlaceholder);
  });
}

function workflowLabel(code) {
  return t(`workflow.${code}`);
}

function slurmLabel(code) {
  return t(`slurmState.${code}`);
}

function calcLabel(code) {
  return t(`calcStatus.${code}`);
}

function stepStatusLabel(code) {
  return t(`stepStatus.${code}`);
}

function workflowPillClass(code) {
  if (code === "ARCHIVED") return "pill-success";
  if (code === "RUNNING" || code === "QUEUED") return "pill-accent";
  if (code === "NEEDS_INPUT" || code === "PENDING_REVIEW" || code === "REVISION_REQ") return "pill-warn";
  if (code === "PARTIAL_FAIL" || code === "SUBMIT_FAILED" || code === "CANCEL_REQUESTED") return "pill-danger";
  return "pill-neutral";
}

function slurmPillClass(code) {
  if (code === "COMPLETED") return "pill-success";
  if (code === "RUNNING" || code === "PENDING") return "pill-accent";
  if (code === "FAILED" || code === "PARTIAL_FAIL" || code === "TIMEOUT") return "pill-danger";
  return "pill-neutral";
}

function calcPillClass(code) {
  if (code === "succeeded") return "pill-success";
  if (code === "running") return "pill-accent";
  if (code === "failed") return "pill-danger";
  if (code === "warning") return "pill-warn";
  return "pill-neutral";
}

function stepPillClass(status) {
  if (status === "completed") return "pill-success";
  if (status === "running") return "pill-accent";
  if (status === "pending_approval") return "pill-warn";
  if (status === "failed" || status === "blocked") return "pill-danger";
  return "pill-neutral";
}

function visibleRuns() {
  return state.runs.filter((r) => (r.visibility || "visible") === "visible");
}

function trashedRuns() {
  return state.runs.filter((r) => r.visibility === "trashed");
}

function archivedRuns() {
  return state.runs.filter((r) => r.visibility === "archived");
}

function isPendingRun(r) {
  return EDITABLE_CODES.has(r.workflow_code);
}

function isFailedRun(r) {
  return r.calc_status === "failed" || r.workflow_code === "PARTIAL_FAIL";
}

function isActiveRun(r) {
  return ACTIVE_CODES.has(r.workflow_code);
}

function isDoneRun(r) {
  return r.workflow_code === "ARCHIVED" && r.calc_status !== "failed";
}

function renderReceiptBox(rcpt, runId, showAction = true) {
  const status = rcpt?.status || "none";
  const hasReceipt = Boolean(rcpt && rcpt.receipt_id && status !== "none");
  const isSim = Boolean(rcpt?.is_simulated);
  const cls = hasReceipt ? "receipt-box active" : "receipt-box none";
  const statusText = hasReceipt ? t(`receipt.${status}`) : t("receipt.none");

  const metaLine = hasReceipt
    ? t("receipt.receiptMeta", {
        actor: rcpt.target_actor || "-",
        id: rcpt.receipt_id,
        at: rcpt.updated_at || rcpt.sent_at || "-",
      })
    : t("receipt.noIdMeta", {
        actor: rcpt?.target_actor || "-",
        trigger: rcpt?.trigger || "-",
      });

  return `
    <div class="${cls}">
      <div class="receipt-head">
        <div class="toolbar-inline">
          <strong>${esc(t("receipt.label"))}：</strong>
          <span class="pill ${hasReceipt ? "pill-accent" : "pill-warn"}">${esc(statusText)}</span>
          ${hasReceipt && isSim ? `<span class="pill pill-warn">${esc(t("receipt.simulatedBadge"))}</span>` : ""}
        </div>
        ${
          showAction && !hasReceipt && runId
            ? `<button class="btn btn-sm btn-danger-outline" data-notify-agent="${esc(runId)}">${esc(t("receipt.notifyBtn"))}</button>`
            : ""
        }
      </div>
      <div class="mono" style="font-size:11px;">${esc(metaLine)}</div>
      ${!hasReceipt ? `<div style="font-size:11.5px;">${esc(rcpt?.detail || t("receipt.noReceiptHint"))}</div>` : `<div style="font-size:11.5px;">${esc(rcpt?.detail || "")}</div>`}
    </div>`;
}

async function refreshAll(preserveSelection = true) {
  const data = await api("/api/project");
  state.context = data.project;
  state.runs = data.runs;

  if (!preserveSelection || !state.runs.some((r) => r.run_id === state.selectedRunId)) {
    const firstVis = visibleRuns()[0] || state.runs[0];
    state.selectedRunId = firstVis ? firstVis.run_id : null;
  }
  const workflows = state.context?.workflows || [];
  if (!state.selectedWorkflowId || !workflows.some((w) => w.workflow_id === state.selectedWorkflowId)) {
    state.selectedWorkflowId = workflows[0]?.workflow_id || null;
  }

  const pendingIds = new Set(visibleRuns().filter(isPendingRun).map((r) => r.run_id));
  state.checkedPending = new Set([...state.checkedPending].filter((id) => pendingIds.has(id)));
  const trashIds = new Set(trashedRuns().map((r) => r.run_id));
  state.checkedTrash = new Set([...state.checkedTrash].filter((id) => trashIds.has(id)));
  const archIds = new Set(archivedRuns().map((r) => r.run_id));
  state.checkedArchive = new Set([...state.checkedArchive].filter((id) => archIds.has(id)));

  if (state.view === "quick-edit") {
    await ensureEditLoaded(state.edit.runId);
  }
  if (state.drawerRunId) {
    try {
      state.drawerDetail = await api(`/api/run?id=${encodeURIComponent(state.drawerRunId)}`);
    } catch {
      closeDrawer();
    }
  }
  renderShell();
  renderMain();
  if (state.drawerRunId) renderDrawer();
}

function renderShell() {
  const pol = state.context?.auto_policy || { status: "disabled" };
  document.getElementById("projectNameLabel").textContent = state.context?.project_name || "sample_pair_Demo";
  const topPolicyPill = document.getElementById("topPolicyPill");
  const topPolicyText = document.getElementById("topPolicyText");
  topPolicyPill.className = `policy-pill ${pol.status || "disabled"}`;
  if (pol.status === "enabled") {
    topPolicyText.textContent = t("policy.topSummaryActive", { rem: pol.remaining_submissions, max: pol.max_submissions });
  } else if (pol.status === "paused") {
    topPolicyText.textContent = t("policy.topSummaryPaused", { rem: pol.remaining_submissions, max: pol.max_submissions });
  } else if (pol.status === "revoked") {
    topPolicyText.textContent = t("policy.topSummaryRevoked");
  } else if (pol.status === "expired") {
    topPolicyText.textContent = t("policy.topSummaryExpired");
  } else {
    topPolicyText.textContent = t("policy.topSummaryDisabled");
  }

  const vis = visibleRuns();
  const tr = trashedRuns();
  const ar = archivedRuns();
  document.getElementById("navRecoveryCount").textContent = String(tr.length + ar.length);
  document.getElementById("trashCountBadge").textContent = String(tr.length);
  document.getElementById("archiveCountBadge").textContent = String(ar.length);
  document.getElementById("sidebarCount").textContent = t("sidebar.visibleCount", { count: vis.length });

  const topBtn = document.getElementById("topPrimaryBtn");
  topBtn.textContent = t("nav.batchApproveBtn", { count: state.checkedPending.size });
  topBtn.disabled = state.checkedPending.size === 0;

  document.querySelectorAll(".segmented-nav .seg-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.view === state.view);
  });
  document.querySelectorAll("#sidebarFilters .chip").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.filter === state.filter);
  });

  // Dynamic workflow mini cards from backend workflows
  const workflows = state.context?.workflows || [];
  document.getElementById("sidebarMiniTitle").textContent = t("sidebar.stepsMiniTitle", { wfCount: workflows.length });
  document.getElementById("stageMiniNodes").innerHTML = workflows
    .map((wf) => {
      const failCount = wf.steps.filter((s) => s.status === "failed").length;
      const doneCount = wf.steps.filter((s) => s.status === "completed").length;
      return `
        <div class="stage-mini-node ${failCount ? "bad" : ""}">
          <span>${esc(wf.title)}</span>
          <strong>${doneCount}/${wf.steps.length}${failCount ? ` · ${failCount} ✗` : ""}</strong>
        </div>`;
    })
    .join("");

  const q = state.search.trim().toLowerCase();
  const filtered = vis.filter((r) => {
    if (state.filter === "attention" && !isPendingRun(r)) return false;
    if (state.filter === "failed" && !isFailedRun(r)) return false;
    if (state.filter === "active" && !isActiveRun(r)) return false;
    if (state.filter === "done" && !isDoneRun(r)) return false;
    if (!q) return true;
    return [r.run_id, r.software, r.stage, r.note, workflowLabel(r.workflow_code), r.job_id].some((x) =>
      String(x || "").toLowerCase().includes(q)
    );
  });

  const listEl = document.getElementById("sidebarRunList");
  if (!filtered.length) {
    listEl.innerHTML = `<div class="notice-banner info">${esc(t("sidebar.emptyFiltered"))}</div>`;
    return;
  }
  listEl.innerHTML = filtered
    .map(
      (r) => `
      <div class="rail-item ${state.selectedRunId === r.run_id ? "selected" : ""} ${isFailedRun(r) ? "failed-item" : ""}" data-run-id="${esc(r.run_id)}">
        <div class="rail-row-top">
          <span class="rail-id mono">${esc(r.run_id)}</span>
          <span class="pill ${workflowPillClass(r.workflow_code)}">${esc(workflowLabel(r.workflow_code))}</span>
        </div>
        <div class="rail-note">${esc(r.note)}</div>
        <div class="rail-meta">
          <span class="mono">${esc(r.software || r.stage)} · ${esc(r.current_rev)}</span>
          <span class="mono">${r.slurm_job_id ? t("sidebar.jobPrefix", { id: r.job_id }) : esc(t("sidebar.unsubmitted"))}</span>
        </div>
      </div>`
    )
    .join("");
}

function renderMain() {
  const host = document.getElementById("mainPanel");
  if (state.view === "home") renderHomeView(host);
  else if (state.view === "steps") renderStepsView(host);
  else if (state.view === "quick-edit") renderQuickEditView(host);
  else if (state.view === "recovery") renderRecoveryView(host);
}

function renderHomeView(host) {
  const vis = visibleRuns();
  const failures = vis.filter(isFailedRun);
  const pending = vis.filter(isPendingRun);
  const running = vis.filter(isActiveRun);
  const doneResults = vis.filter(isDoneRun);
  const pol = state.context.auto_policy || { status: "disabled" };

  const batchEligible = pending.filter((r) => r.editable && r.workflow_code !== "REVISION_REQ");
  const polBadgeClass = {
    enabled: "pill-success",
    paused: "pill-warn",
    revoked: "pill-neutral",
    expired: "pill-neutral",
    disabled: "pill-neutral",
  }[pol.status || "disabled"];

  let batchBannerHtml = "";
  if (state.batchApproveBanner) {
    const okCount = state.batchApproveBanner.filter((x) => x.record).length;
    const errCount = state.batchApproveBanner.filter((x) => x.error).length;
    const rowsHtml = state.batchApproveBanner
      .map((item) =>
        item.record
          ? `<div>${esc(t("home.batchItemOk", { run: item.run_id, job: item.record.job_id, rev: item.record.current_rev }))}</div>`
          : `<div>${esc(t("home.batchItemErr", { run: item.run_id, error: item.error }))}</div>`
      )
      .join("");
    batchBannerHtml = `
      <div class="notice-banner ${errCount ? "warn" : "success"}">
        <div style="display:flex;justify-content:space-between;align-items:center;">
          <strong>${esc(t("home.batchBannerTitle", { ok: okCount, err: errCount }))}</strong>
          <button class="btn btn-sm btn-ghost" id="closeBatchBannerBtn">${esc(t("home.btnClose"))}</button>
        </div>
        ${rowsHtml}
      </div>`;
  }

  host.innerHTML = `
    <!-- 1. KPI Strip -->
    <div class="kpi-grid">
      <div class="kpi-card">
        <span class="kpi-label">${esc(t("kpi.failures"))}</span>
        <span class="kpi-value ${failures.length ? "danger" : "success"}">${failures.length}</span>
        <span class="kpi-sub">${esc(t("kpi.failuresSub"))}</span>
      </div>
      <div class="kpi-card">
        <span class="kpi-label">${esc(t("kpi.pending"))}</span>
        <span class="kpi-value warn">${pending.length}</span>
        <span class="kpi-sub">${esc(t("kpi.pendingSub"))}</span>
      </div>
      <div class="kpi-card">
        <span class="kpi-label">${esc(t("kpi.running"))}</span>
        <span class="kpi-value accent">${running.length}</span>
        <span class="kpi-sub">${esc(t("kpi.runningSub"))}</span>
      </div>
      <div class="kpi-card">
        <span class="kpi-label">${esc(t("kpi.policy"))}</span>
        <span class="kpi-value ${pol.status === "enabled" ? "success" : pol.status === "paused" ? "warn" : ""}">
          ${pol.status === "enabled" || pol.status === "paused" ? `${pol.remaining_submissions}/${pol.max_submissions}` : esc(t(`policy.${pol.status || "disabled"}`))}
        </span>
        <span class="kpi-sub">${pol.template_run_id ? esc(t("kpi.policySubTpl", { run: pol.template_run_id, rev: pol.revision })) : esc(t("kpi.policySubNone"))}</span>
      </div>
    </div>

    <!-- 2. Prominent Calculation Failure Highlight + Separate Slurm State + Honest Receipt -->
    ${
      failures.length
        ? `<section class="card failure-card">
             <div class="card-header">
               <div class="card-title-group">
                 <h2 class="card-title" style="color:var(--danger);">${esc(t("home.failuresTitle"))}</h2>
                 <span class="pill pill-danger">${esc(t("home.failuresBadge", { count: failures.length }))}</span>
               </div>
               <span class="card-subtitle">${esc(t("home.failuresSub"))}</span>
             </div>
             <div class="failure-grid">
               ${failures
                 .map(
                   (r) => `
                   <div class="failure-item">
                     <div class="rail-row-top">
                       <div class="toolbar-inline">
                         <span class="mono" style="font-weight:700;font-size:13px;color:var(--text-strong);">${esc(r.run_id)}</span>
                         <span class="pill pill-neutral">${esc(r.software || r.stage)}</span>
                         <span class="pill ${slurmPillClass(r.slurm_state_code)}">${esc(slurmLabel(r.slurm_state_code))}</span>
                         <span class="pill ${calcPillClass(r.calc_status)}">${esc(calcLabel(r.calc_status))}</span>
                       </div>
                       <span class="mono" style="font-size:11.5px;color:var(--muted);">Job ${esc(r.job_id)}</span>
                     </div>
                     <div class="mono" style="font-size:11.5px;color:var(--muted);">${esc(r.slurm_summary)}</div>
                     <div class="failure-reason-box">${esc(r.failure_reason || r.calc_summary)}</div>
                     ${renderReceiptBox(r.agent_notification, r.run_id, true)}
                     <div class="toolbar-inline">
                       <button class="btn btn-sm" data-open-detail="${esc(r.run_id)}">${esc(t("home.btnInspectLog"))}</button>
                       ${r.can_archive ? `<button class="btn btn-sm" data-archive-one="${esc(r.run_id)}">${esc(t("home.btnArchive"))}</button>` : ""}
                     </div>
                   </div>`
                 )
                 .join("")}
             </div>
           </section>`
        : ""
    }

    <!-- 3. Finite Auto-Policy Bar -->
    <div class="policy-banner ${esc(pol.status || "disabled")}">
      <div>
        <div class="policy-headline">
          <span>${esc(t("policy.title"))}</span>
          <span class="pill ${polBadgeClass}">${esc(t(`policy.${pol.status || "disabled"}`))}</span>
          ${pol.policy_id ? `<span class="mono" style="font-size:11.5px;color:var(--muted);">${esc(t("policy.policyId", { id: pol.policy_id }))}</span>` : ""}
        </div>
        <div class="policy-meta-row">
          ${
            pol.template_run_id
              ? `<span>${esc(t("policy.template"))}<b class="mono">${esc(pol.template_run_id)} · ${esc(pol.revision)}</b></span>
                 <span>${esc(t("policy.stages"))}<b>${esc((pol.stages || []).join(", "))}</b></span>
                 <span>${esc(t("policy.partitions"))}<b class="mono">${esc((pol.partitions || []).join(", "))}</b></span>
                 <span>${esc(t("policy.limits"))}<b>${esc(t("policy.limitsFmt", { cpus: pol.limits?.max_cpus_per_task, mem: pol.limits?.max_mem_gb, wall: pol.limits?.max_walltime_hours, arr: pol.limits?.max_array_tasks }))}</b></span>
                 <span>${esc(t("policy.xyzWhitelist"))}<b class="mono">${esc((pol.coordinate_paths || []).join(", ") || t("policy.xyzNone"))}</b></span>`
              : `<span>${esc(t("policy.inactiveDesc"))}</span>`
          }
        </div>
      </div>
      <div class="policy-actions">
        ${pol.status === "enabled" ? `<button class="btn btn-sm btn-warn-outline" id="pausePolicyBtn">${esc(t("policy.pauseBtn"))}</button>` : ""}
        ${pol.status === "paused" ? `<button class="btn btn-sm btn-primary" id="resumePolicyBtn">${esc(t("policy.resumeBtn"))}</button>` : ""}
        ${pol.status === "enabled" || pol.status === "paused" ? `<button class="btn btn-sm btn-danger-outline" id="revokePolicyBtn">${esc(t("policy.revokeBtn"))}</button>` : ""}
        ${pol.status !== "enabled" && pol.status !== "paused" ? `<button class="btn btn-sm btn-primary" id="enablePolicyBtn">${esc(t("policy.enableBtn"))}</button>` : `<button class="btn btn-sm" id="inspectPolicyBtn">${esc(t("policy.inspectBtn"))}</button>`}
      </div>
    </div>

    <!-- 4. Pending Table with Batch Approve + Draft Trash -->
    <section class="card">
      <div class="card-header">
        <div class="card-title-group">
          <h2 class="card-title">${esc(t("home.pendingTitle"))}</h2>
          <span class="pill pill-warn">${esc(t("home.pendingBadge", { count: pending.length }))}</span>
          <span class="card-subtitle">${esc(t("home.pendingSub"))}</span>
        </div>
        <div class="toolbar-inline">
          <button class="btn btn-sm" id="selectAllPendingBtn">${esc(t("home.selectAllBtn", { count: batchEligible.length }))}</button>
          <button class="btn btn-sm" id="clearPendingBtn" ${state.checkedPending.size ? "" : "disabled"}>${esc(t("home.clearSelectBtn"))}</button>
          <button class="btn btn-sm btn-primary" id="batchApproveBtn" ${state.checkedPending.size ? "" : "disabled"}>${esc(t("home.batchApproveBtn", { count: state.checkedPending.size }))}</button>
          <button class="btn btn-sm btn-danger-outline" id="batchTrashBtn" ${state.checkedPending.size ? "" : "disabled"}>${esc(t("home.batchTrashBtn", { count: state.checkedPending.size }))}</button>
        </div>
      </div>
      ${batchBannerHtml}
      <div class="table-wrap" style="margin-top:${batchBannerHtml ? "10px" : "0"}">
        <table class="data-table">
          <thead>
            <tr>
              <th style="width:32px;">${esc(t("home.colSelect"))}</th>
              <th>${esc(t("home.colRun"))}</th>
              <th>${esc(t("home.colSoftware"))}</th>
              <th>${esc(t("home.colWorkflow"))}</th>
              <th>${esc(t("home.colRevHash"))}</th>
              <th>${esc(t("home.colNote"))}</th>
              <th style="text-align:right;">${esc(t("home.colAction"))}</th>
            </tr>
          </thead>
          <tbody>
            ${
              pending.length
                ? pending
                    .map((r) => {
                      const checked = state.checkedPending.has(r.run_id);
                      const isRevReq = r.workflow_code === "REVISION_REQ";
                      return `
                        <tr class="${checked ? "row-checked" : ""}">
                          <td><input type="checkbox" class="chk-pending" data-run-id="${esc(r.run_id)}" ${checked ? "checked" : ""} /></td>
                          <td class="mono" style="font-weight:700;color:var(--text-strong);">${esc(r.run_id)}</td>
                          <td><span class="pill pill-neutral">${esc(r.software || r.stage)}</span></td>
                          <td><span class="pill ${workflowPillClass(r.workflow_code)}">${esc(workflowLabel(r.workflow_code))}</span></td>
                          <td class="mono" style="font-size:11.5px;color:var(--muted);">${esc(r.current_rev)} · ${esc(r.manifest_hash)}</td>
                          <td>
                            <div style="color:var(--text-strong);font-weight:600;">${esc(r.note)}</div>
                            <div style="font-size:11.5px;color:var(--muted);">${esc(r.detail_summary)}</div>
                            ${isRevReq ? `<div style="margin-top:4px;">${renderReceiptBox(r.agent_notification, r.run_id, false)}</div>` : ""}
                          </td>
                          <td style="text-align:right;white-space:nowrap;">
                            <button class="btn btn-sm" data-quick-edit="${esc(r.run_id)}">${esc(t("home.btnQuickEdit"))}</button>
                            <button class="btn btn-sm" data-open-detail="${esc(r.run_id)}">${esc(r.workflow_code === "NEEDS_INPUT" ? t("home.btnDecision") : t("home.btnDetail"))}</button>
                          </td>
                        </tr>`;
                    })
                    .join("")
                : `<tr><td colspan="7" style="text-align:center;color:var(--muted);padding:14px;">${esc(t("home.noPending"))}</td></tr>`
            }
          </tbody>
        </table>
      </div>
    </section>

    <!-- 5. Active Running & Recently Succeeded -->
    <div class="split-grid-2">
      <section class="card">
        <div class="card-header">
          <div class="card-title-group">
            <h2 class="card-title">${esc(t("home.runningTitle"))}</h2>
            <span class="pill pill-accent">${esc(t("home.runningBadge", { count: running.length }))}</span>
          </div>
          <span class="card-subtitle">${esc(t("home.runningSub"))}</span>
        </div>
        ${
          running.length
            ? running
                .map(
                  (r) => `
                  <div class="run-mini-row">
                    <div class="run-mini-main">
                      <div class="run-mini-title">
                        <span class="mono">${esc(r.run_id)}</span>
                        <span class="pill pill-neutral">${esc(r.software || r.stage)}</span>
                        <span class="pill ${slurmPillClass(r.slurm_state_code)}">${esc(slurmLabel(r.slurm_state_code))}</span>
                        <span class="mono" style="font-size:11.5px;color:var(--muted);">Job ${esc(r.job_id)}</span>
                      </div>
                      <div class="run-mini-sub">${esc(r.calc_summary)}</div>
                    </div>
                    <div class="toolbar-inline">
                      <button class="btn btn-sm" data-open-detail="${esc(r.run_id)}">${esc(t("home.btnInspectLog"))}</button>
                      ${
                        r.can_cancel
                          ? `<button class="btn btn-sm btn-danger-outline" data-cancel-modal="${esc(r.run_id)}">${esc(t("home.btnCancelRemote"))}</button>`
                          : `<span class="pill pill-neutral">${esc(workflowLabel(r.workflow_code))}</span>`
                      }
                    </div>
                  </div>`
                )
                .join("")
            : `<div class="notice-banner info">${esc(t("home.noRunning"))}</div>`
        }
      </section>

      <section class="card">
        <div class="card-header">
          <div class="card-title-group">
            <h2 class="card-title">${esc(t("home.resultsTitle"))}</h2>
            <span class="pill pill-success">${esc(t("home.resultsBadge", { count: doneResults.length }))}</span>
          </div>
          <button class="btn btn-sm" data-jump-view="steps">${esc(t("home.viewStepsBtn"))}</button>
        </div>
        ${
          doneResults.length
            ? doneResults
                .map(
                  (r) => `
                  <div class="run-mini-row">
                    <div class="run-mini-main">
                      <div class="run-mini-title">
                        <span class="mono">${esc(r.run_id)}</span>
                        <span class="pill pill-neutral">${esc(r.software || r.stage)}</span>
                        <span class="pill ${slurmPillClass(r.slurm_state_code)}">${esc(slurmLabel(r.slurm_state_code))}</span>
                        <span class="pill ${calcPillClass(r.calc_status)}">${esc(calcLabel(r.calc_status))}</span>
                      </div>
                      <div class="run-mini-sub">${esc(r.calc_summary)} · ${esc(r.verification_state)}</div>
                    </div>
                    <div class="toolbar-inline">
                      <button class="btn btn-sm" data-open-detail="${esc(r.run_id)}">${esc(t("home.btnInspectLog"))}</button>
                      ${r.can_archive ? `<button class="btn btn-sm" data-archive-one="${esc(r.run_id)}">${esc(t("home.btnArchive"))}</button>` : ""}
                    </div>
                  </div>`
                )
                .join("")
            : `<div class="notice-banner info">${esc(t("home.noResults"))}</div>`
        }
      </section>
    </div>
  `;

  document.getElementById("closeBatchBannerBtn")?.addEventListener("click", () => {
    state.batchApproveBanner = null;
    renderMain();
  });
  document.getElementById("pausePolicyBtn")?.addEventListener("click", () => runPolicyAction("pause"));
  document.getElementById("resumePolicyBtn")?.addEventListener("click", () => runPolicyAction("resume"));
  document.getElementById("revokePolicyBtn")?.addEventListener("click", () => runPolicyAction("revoke"));
  document.getElementById("enablePolicyBtn")?.addEventListener("click", openEnablePolicyModal);
  document.getElementById("inspectPolicyBtn")?.addEventListener("click", openPolicyDetailModal);

  host.querySelectorAll(".chk-pending").forEach((chk) => {
    chk.addEventListener("change", (e) => {
      const rid = e.target.dataset.runId;
      if (e.target.checked) state.checkedPending.add(rid);
      else state.checkedPending.delete(rid);
      renderShell();
      renderMain();
    });
  });

  document.getElementById("selectAllPendingBtn")?.addEventListener("click", () => {
    batchEligible.forEach((r) => state.checkedPending.add(r.run_id));
    renderShell();
    renderMain();
  });
  document.getElementById("clearPendingBtn")?.addEventListener("click", () => {
    state.checkedPending.clear();
    renderShell();
    renderMain();
  });
  document.getElementById("batchApproveBtn")?.addEventListener("click", handleBatchApprove);
  document.getElementById("batchTrashBtn")?.addEventListener("click", () => handleBatchVisibility("trash", [...state.checkedPending]));

  host.querySelectorAll("[data-quick-edit]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      state.view = "quick-edit";
      state.edit.mode = "quick";
      state.edit.runId = btn.dataset.quickEdit;
      state.edit.changes = {};
      await ensureEditLoaded(state.edit.runId);
      renderShell();
      renderMain();
    });
  });

  host.querySelectorAll("[data-open-detail]").forEach((btn) => {
    btn.addEventListener("click", () => openDrawer(btn.dataset.openDetail));
  });
  host.querySelectorAll("[data-cancel-modal]").forEach((btn) => {
    btn.addEventListener("click", () => openCancelConfirmModal(btn.dataset.cancelModal));
  });
  host.querySelectorAll("[data-archive-one]").forEach((btn) => {
    btn.addEventListener("click", () => handleBatchVisibility("archive", [btn.dataset.archiveOne]));
  });
  host.querySelectorAll("[data-notify-agent]").forEach((btn) => {
    btn.addEventListener("click", () => handleNotifyAgent(btn.dataset.notifyAgent));
  });
  host.querySelectorAll("[data-jump-view]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.view = btn.dataset.jumpView;
      renderShell();
      renderMain();
    });
  });
}

function renderStepsView(host) {
  const workflows = state.context?.workflows || [];
  const activeWf = workflows.find((w) => w.workflow_id === state.selectedWorkflowId) || workflows[0];
  if (!activeWf) {
    host.innerHTML = `<div class="card">${esc(t("sidebar.emptyFiltered"))}</div>`;
    return;
  }

  host.innerHTML = `
    <section class="card">
      <div class="card-header">
        <div class="card-title-group">
          <h2 class="card-title">${esc(t("steps.headerTitle"))}</h2>
          <span class="pill pill-accent">${esc(t("steps.stepCountBadge", { count: activeWf.steps.length }))}</span>
        </div>
        <span class="card-subtitle">${esc(t("steps.headerSub"))}</span>
      </div>
      <div class="toolbar-inline" style="margin-bottom:8px;">
        <span style="font-weight:700;">${esc(t("steps.workflowSwitchLabel"))}</span>
        ${workflows
          .map(
            (wf) => `
            <button class="chip ${wf.workflow_id === activeWf.workflow_id ? "active" : ""}" data-pick-wf="${esc(wf.workflow_id)}">
              ${esc(wf.title)}
            </button>`
          )
          .join("")}
      </div>
      <div class="notice-banner info">
        <div><b>${esc(activeWf.title)}</b> — ${esc(activeWf.description)}</div>
        <div>${esc(t("steps.readonlyNotice"))}</div>
      </div>
    </section>

    <div class="steps-list">
      ${activeWf.steps
        .map((step) => {
          const isFailed = step.status === "failed" || step.calc_status === "failed";
          const barClass = isFailed ? "bad" : step.status === "completed" ? "ok" : "";
          return `
            <section class="step-card ${esc(step.status)}">
              <div class="step-head">
                <div class="step-title-row">
                  <span class="step-num-badge">${esc(t("steps.stepPrefix", { order: step.order }))}</span>
                  <strong style="font-size:14px;color:var(--text-strong);">${esc(step.title)}</strong>
                  <span class="pill pill-neutral">${esc(step.software)}</span>
                  <span class="pill ${stepPillClass(step.status)}">${esc(stepStatusLabel(step.status))}</span>
                  <span class="mono" style="font-size:11.5px;color:var(--muted);">${esc(step.run_id)}</span>
                </div>
                <div class="toolbar-inline">
                  <button class="btn btn-sm" data-open-detail="${esc(step.run_id)}">${esc(t("steps.btnViewDetail"))}</button>
                  ${step.editable ? `<button class="btn btn-sm" data-step-edit="${esc(step.run_id)}">${esc(t("steps.btnQuickEdit"))}</button>` : ""}
                  ${step.approvable ? `<button class="btn btn-sm btn-primary" data-step-approve="${esc(step.run_id)}">${esc(t("steps.btnApproveStep"))}</button>` : ""}
                </div>
              </div>

              <div class="step-meta-grid">
                <div class="step-cell">
                  <span class="step-cell-label">${esc(t("steps.inputLabel"))}</span>
                  <span class="mono" style="font-size:12px;">${esc(step.input_source)}</span>
                </div>
                <div class="step-cell">
                  <span class="step-cell-label">${esc(t("steps.progressLabel"))}</span>
                  <strong>${esc(t("steps.progressValue", { done: step.progress.done, total: step.progress.total, pct: step.progress.percent }))}</strong>
                  <div class="progress-track"><div class="progress-fill ${barClass}" style="width:${step.progress.percent}%;"></div></div>
                </div>
                <div class="step-cell">
                  <span class="step-cell-label">${esc(t("steps.slurmLabel"))}</span>
                  <div><span class="pill ${slurmPillClass(step.slurm_state_code)}">${esc(slurmLabel(step.slurm_state_code))}</span></div>
                  <span class="mono" style="font-size:11.5px;color:var(--muted);">${esc(step.slurm_summary)}</span>
                </div>
                <div class="step-cell ${isFailed ? "failed-cell" : ""}">
                  <span class="step-cell-label">${esc(t("steps.calcLabel"))}</span>
                  <div><span class="pill ${calcPillClass(step.calc_status)}">${esc(calcLabel(step.calc_status))}</span></div>
                  <div><b>${esc(isFailed ? step.failure_reason || step.calc_summary : step.calc_summary)}</b></div>
                </div>
              </div>

              ${isFailed || step.workflow_code === "REVISION_REQ" ? renderReceiptBox(step.agent_notification, step.run_id, true) : ""}
            </section>`;
        })
        .join("")}
    </div>
  `;

  host.querySelectorAll("[data-pick-wf]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.selectedWorkflowId = btn.dataset.pickWf;
      renderMain();
    });
  });
  host.querySelectorAll("[data-open-detail]").forEach((btn) => {
    btn.addEventListener("click", () => openDrawer(btn.dataset.openDetail));
  });
  host.querySelectorAll("[data-step-edit]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      state.view = "quick-edit";
      state.edit.mode = "quick";
      state.edit.runId = btn.dataset.stepEdit;
      state.edit.changes = {};
      await ensureEditLoaded(state.edit.runId);
      renderShell();
      renderMain();
    });
  });
  host.querySelectorAll("[data-step-approve]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const rid = btn.dataset.stepApprove;
      const run = state.runs.find((x) => x.run_id === rid);
      if (!run) return;
      try {
        const res = await api("/api/batch_approve", { items: [{ run_id: run.run_id, revision: run.current_rev, hash: run.review_hash }] });
        const first = res.results[0];
        if (first.error) toast(first.error, true);
        else toast(t("toast.stepApproved", { run: rid, job: first.record.job_id }));
        await refreshAll();
      } catch (err) {
        toast(err.message, true);
      }
    });
  });
  host.querySelectorAll("[data-notify-agent]").forEach((btn) => {
    btn.addEventListener("click", () => handleNotifyAgent(btn.dataset.notifyAgent));
  });
}

async function ensureEditLoaded(runId) {
  const drafts = visibleRuns().filter((r) => r.editable);
  if (!drafts.length) {
    state.edit.runDetail = null;
    state.edit.preview = null;
    return;
  }
  if (!runId || !drafts.some((r) => r.run_id === runId)) {
    state.edit.runId = drafts[0].run_id;
  }
  const detail = await api(`/api/run?id=${encodeURIComponent(state.edit.runId)}`);
  state.edit.runDetail = detail;
  state.edit.fullFiles = { ...detail.working_files };
  state.edit.fullFile = Object.keys(detail.working_files).find((k) => k.startsWith("inputs/")) || "scripts/submit.slurm";
  state.edit.fullNote = detail.note || "";
  state.edit.fullRemoteDir = detail.remote_dir || "";

  const prev = await api("/api/preview_edit", {
    run_id: detail.run_id,
    revision: detail.current_rev,
    expected_hash: detail.review_hash,
    changes: state.edit.changes,
  });
  state.edit.preview = prev;
  if (prev.status === "ready") {
    for (const f of prev.fields || []) {
      if (!(f.key in state.edit.changes)) state.edit.changes[f.key] = f.value;
    }
  }
}

function renderDiffLines(diffText) {
  if (!diffText || !diffText.trim()) {
    return `<div class="diff-ctx">${esc(t("quickEdit.diffEmpty"))}</div>`;
  }
  return diffText
    .split("\n")
    .map((line) => {
      if (line.startsWith("+") && !line.startsWith("+++")) return `<div class="diff-line diff-add">${esc(line)}</div>`;
      if (line.startsWith("-") && !line.startsWith("---")) return `<div class="diff-line diff-del">${esc(line)}</div>`;
      if (line.startsWith("@@") || line.startsWith("---") || line.startsWith("+++")) return `<div class="diff-line diff-hunk">${esc(line)}</div>`;
      return `<div class="diff-line diff-ctx">${esc(line)}</div>`;
    })
    .join("");
}

function renderQuickEditView(host) {
  const drafts = visibleRuns().filter((r) => r.editable);
  const detail = state.edit.runDetail;
  const prev = state.edit.preview;

  if (!drafts.length || !detail) {
    host.innerHTML = `<div class="card"><div class="notice-banner info">${esc(t("quickEdit.noDrafts"))}</div></div>`;
    return;
  }

  const isQuick = state.edit.mode === "quick";
  const isFullFallback = prev?.status === "full_edit";
  const hasCandidateChange = prev?.status === "ready" && prev.candidate_hash && prev.candidate_hash !== detail.review_hash;

  host.innerHTML = `
    <div class="card">
      <div class="edit-topbar">
        <div class="toolbar-inline">
          <span style="font-weight:700;color:var(--text-strong);">${esc(t("quickEdit.selectDraft"))}</span>
          <div class="draft-pills">
            ${drafts
              .map(
                (d) => `
                  <button class="chip ${d.run_id === detail.run_id ? "active" : ""}" data-pick-edit-run="${esc(d.run_id)}">
                    <span class="mono">${esc(d.run_id)}</span> · ${esc(d.software || d.stage)}
                  </button>`
              )
              .join("")}
          </div>
        </div>
        <div class="segmented-nav">
          <button class="seg-btn ${isQuick ? "active" : ""}" id="modeQuickBtn">${esc(t("quickEdit.modeQuick"))}</button>
          <button class="seg-btn ${!isQuick ? "active" : ""}" id="modeFullBtn">${esc(t("quickEdit.modeFull"))}</button>
        </div>
      </div>
    </div>

    ${
      isQuick
        ? `
      <div class="notice-banner info">
        <div><b>${esc(t("quickEdit.lockedNotice"))}</b>${esc(t("quickEdit.lockedCoordsSlurm"))}</div>
        <div class="mono" style="font-size:11.5px;">${esc(t("quickEdit.targetFile", { file: prev?.target_file || "-" }))}</div>
      </div>
      ${
        isFullFallback
          ? `<div class="notice-banner warn">
               <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;">
                 <div>
                   <strong>${esc(t("quickEdit.fallbackTitle"))}</strong>
                   <div>${esc(t(prev.fallback_reason_key || "quickEdit.fallback.unrecognizedSyntax"))}</div>
                 </div>
                 <button class="btn btn-sm btn-primary" id="switchFullBannerBtn">${esc(t("quickEdit.switchToFullBtn"))}</button>
               </div>
             </div>`
          : ""
      }
      <div class="quick-edit-grid">
        <section class="card">
          <div class="card-header">
            <div class="card-title-group">
              <h3 class="card-title">${esc(detail.software || detail.stage)} · ${esc(detail.run_id)}</h3>
              <span class="pill pill-accent">${esc(prev?.target_file || "")}</span>
            </div>
          </div>
          <div class="form-grid" id="qeFieldsForm">
            ${(prev?.fields || [])
              .map((f) => {
                const curVal = state.edit.changes[f.key] ?? f.value;
                if (f.control === "checkbox") {
                  const on = curVal === "true";
                  return `
                    <div class="checkbox-card">
                      <div>
                        <div style="font-weight:700;font-size:12px;">${esc(t(f.label_key))}</div>
                        <div style="font-size:11px;color:var(--muted);">${esc(t(f.hint_key))}</div>
                      </div>
                      <input type="checkbox" data-qe-key="${esc(f.key)}" data-qe-type="checkbox" ${on ? "checked" : ""} />
                    </div>`;
                }
                if (f.control === "select") {
                  return `
                    <div class="field">
                      <label>${esc(t(f.label_key))}</label>
                      <select class="mono" data-qe-key="${esc(f.key)}" data-qe-type="select">
                        ${(f.options || []).map((opt) => `<option value="${esc(opt)}" ${opt === curVal ? "selected" : ""}>${esc(opt)}</option>`).join("")}
                      </select>
                      <span class="field-hint">${esc(t(f.hint_key))}</span>
                    </div>`;
                }
                return `
                  <div class="field">
                    <label>${esc(t(f.label_key))}</label>
                    <input type="${f.control === "number" ? "number" : "text"}" class="mono"
                           ${f.min !== undefined ? `min="${f.min}"` : ""} ${f.max !== undefined ? `max="${f.max}"` : ""} ${f.step !== undefined ? `step="${f.step}"` : ""}
                           data-qe-key="${esc(f.key)}" data-qe-type="${esc(f.control)}" value="${esc(curVal)}" />
                    <span class="field-hint">${esc(t(f.hint_key))}</span>
                  </div>`;
              })
              .join("")}
          </div>
          <div class="evidence-box" style="margin-top:12px;">
            <div class="mono" style="font-size:11.5px;">${esc(t("quickEdit.currentBaseline", { rev: detail.current_rev, hash: detail.manifest_hash }))}</div>
          </div>
          <div class="toolbar-inline" style="margin-top:12px;">
            <button class="btn btn-sm" id="qeResetBtn" ${isFullFallback ? "disabled" : ""}>${esc(t("quickEdit.btnReset"))}</button>
            <button class="btn btn-sm btn-primary" id="qeApplyBtn" ${hasCandidateChange ? "" : "disabled"}>${esc(t("quickEdit.btnApply"))}</button>
          </div>
        </section>

        <section class="card">
          <div class="card-header">
            <div class="card-title-group">
              <h3 class="card-title">${esc(t("quickEdit.diffTitle"))}</h3>
            </div>
            <span id="qeCandHash" class="mono" style="font-size:11.5px;color:var(--muted);">
              ${prev?.candidate_hash ? esc(t("quickEdit.candHash", { hash: `sha256:${prev.candidate_hash.slice(0, 12)}` })) : esc(t("quickEdit.candNeedFull"))}
            </span>
          </div>
          <div id="qeDiffViewer" class="diff-viewer">${renderDiffLines(prev?.diff || "")}</div>
        </section>
      </div>`
        : `
      <section class="card">
        <div class="card-header">
          <div class="card-title-group">
            <h3 class="card-title">${esc(t("quickEdit.fullTitle", { run: detail.run_id }))}</h3>
            <span class="pill pill-neutral">${esc(t("quickEdit.fullBaseline", { rev: detail.current_rev }))}</span>
          </div>
          <button class="btn btn-sm btn-primary" id="saveFullEditBtn">${esc(t("quickEdit.fullSaveBtn"))}</button>
        </div>
        <div class="form-grid" style="margin-bottom:10px;">
          <div class="field">
            <label>${esc(t("quickEdit.fullRemoteDir"))}</label>
            <input id="feRemoteDir" class="mono" value="${esc(state.edit.fullRemoteDir)}" />
          </div>
          <div class="field">
            <label>${esc(t("quickEdit.fullNote"))}</label>
            <input id="feNote" value="${esc(state.edit.fullNote)}" />
          </div>
        </div>
        <div class="draft-pills" style="margin-bottom:8px;">
          ${Object.keys(state.edit.fullFiles)
            .map(
              (fn) => `
              <button class="chip ${fn === state.edit.fullFile ? "active" : ""}" data-full-file="${esc(fn)}">
                <span class="mono">${esc(fn)}</span>
              </button>`
            )
            .join("")}
        </div>
        <textarea id="feTextarea" class="code-editor">${esc(state.edit.fullFiles[state.edit.fullFile] || "")}</textarea>
      </section>`
    }
  `;

  host.querySelectorAll("[data-pick-edit-run]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      state.edit.runId = btn.dataset.pickEditRun;
      state.edit.mode = "quick";
      state.edit.changes = {};
      await ensureEditLoaded(state.edit.runId);
      renderMain();
    });
  });

  document.getElementById("modeQuickBtn")?.addEventListener("click", () => {
    state.edit.mode = "quick";
    renderMain();
  });
  document.getElementById("modeFullBtn")?.addEventListener("click", () => {
    state.edit.mode = "full";
    renderMain();
  });
  document.getElementById("switchFullBannerBtn")?.addEventListener("click", () => {
    state.edit.mode = "full";
    renderMain();
  });

  if (isQuick) {
    let previewSeq = 0;
    const refreshLive = async (el, showErr) => {
      const key = el.dataset.qeKey;
      const val = el.dataset.qeType === "checkbox" ? (el.checked ? "true" : "false") : el.value.trim();
      state.edit.changes[key] = val;
      const seq = ++previewSeq;
      try {
        const res = await api("/api/preview_edit", {
          run_id: detail.run_id,
          revision: detail.current_rev,
          expected_hash: detail.review_hash,
          changes: state.edit.changes,
        });
        if (seq !== previewSeq) return;
        state.edit.preview = res;
        document.getElementById("qeDiffViewer").innerHTML = renderDiffLines(res.diff || "");
        document.getElementById("qeCandHash").textContent = res.candidate_hash
          ? t("quickEdit.candHash", { hash: `sha256:${res.candidate_hash.slice(0, 12)}` })
          : t("quickEdit.candNeedFull");
        document.getElementById("qeApplyBtn").disabled = !(res.status === "ready" && res.candidate_hash && res.candidate_hash !== detail.review_hash);
      } catch (err) {
        if (seq === previewSeq && showErr) toast(err.message, true);
        document.getElementById("qeApplyBtn").disabled = true;
      }
    };

    host.querySelectorAll("[data-qe-key]").forEach((el) => {
      el.addEventListener("input", () => refreshLive(el, false));
      el.addEventListener("change", () => refreshLive(el, true));
    });

    document.getElementById("qeResetBtn")?.addEventListener("click", async () => {
      state.edit.changes = {};
      await ensureEditLoaded(detail.run_id);
      renderMain();
    });

    document.getElementById("qeApplyBtn")?.addEventListener("click", async () => {
      try {
        const res = await api("/api/apply_edit", {
          run_id: detail.run_id,
          revision: detail.current_rev,
          expected_hash: detail.review_hash,
          changes: state.edit.changes,
          candidate_hash: state.edit.preview.candidate_hash,
        });
        state.edit.changes = {};
        toast(t("toast.quickEditApplied", { rev: res.record.current_rev }));
        await refreshAll();
      } catch (err) {
        toast(err.message, true);
      }
    });
  } else {
    host.querySelectorAll("[data-full-file]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const ta = document.getElementById("feTextarea");
        if (ta) state.edit.fullFiles[state.edit.fullFile] = ta.value;
        state.edit.fullFile = btn.dataset.fullFile;
        renderMain();
      });
    });

    document.getElementById("saveFullEditBtn")?.addEventListener("click", async () => {
      const ta = document.getElementById("feTextarea");
      if (ta) state.edit.fullFiles[state.edit.fullFile] = ta.value;
      try {
        const updated = await api("/api/save_full_edit", {
          run_id: detail.run_id,
          revision: detail.current_rev,
          expected_hash: detail.working_hash,
          working_files: state.edit.fullFiles,
          remote_dir: document.getElementById("feRemoteDir")?.value || detail.remote_dir,
          note: document.getElementById("feNote")?.value || detail.note,
        });
        toast(t("toast.fullEditSaved", { rev: updated.current_rev }));
        state.edit.changes = {};
        await refreshAll();
      } catch (err) {
        toast(err.message, true);
      }
    });
  }
}

function renderRecoveryView(host) {
  const trash = trashedRuns();
  const arch = archivedRuns();

  host.innerHTML = `
    <div class="notice-banner info">
      <strong>${esc(t("recovery.boundaryBannerTitle"))}</strong>
      <div>${esc(t("recovery.boundary1"))}</div>
      <div>${esc(t("recovery.boundary2"))}</div>
      <div>${esc(t("recovery.boundary3"))}</div>
    </div>

    <div class="recovery-grid">
      <section class="card">
        <div class="card-header">
          <div class="card-title-group">
            <h2 class="card-title">${esc(t("recovery.trashTitle"))}</h2>
            <span class="pill pill-warn">${trash.length}</span>
          </div>
          <button class="btn btn-sm btn-primary" id="restoreTrashBtn" ${state.checkedTrash.size ? "" : "disabled"}>${esc(t("recovery.btnRestoreTrash", { count: state.checkedTrash.size }))}</button>
        </div>
        ${
          trash.length
            ? `<table class="data-table">
                <thead><tr><th style="width:32px;">${esc(t("home.colSelect"))}</th><th>${esc(t("home.colRun"))}</th><th>${esc(t("recovery.colSource"))}</th><th>${esc(t("recovery.colRev"))}</th><th style="text-align:right;">${esc(t("recovery.colQuickRestore"))}</th></tr></thead>
                <tbody>
                  ${trash
                    .map(
                      (r) => `
                        <tr>
                          <td><input type="checkbox" class="chk-trash" data-run-id="${esc(r.run_id)}" ${state.checkedTrash.has(r.run_id) ? "checked" : ""} /></td>
                          <td><div class="mono" style="font-weight:700;">${esc(r.run_id)}</div><div style="font-size:11.5px;color:var(--muted);">${esc(r.note)}</div></td>
                          <td><span class="pill pill-neutral">${esc(r.source)}</span></td>
                          <td class="mono">${esc(r.current_rev)}</td>
                          <td style="text-align:right;">
                            <button class="btn btn-sm" data-open-detail="${esc(r.run_id)}">${esc(t("home.btnDetail"))}</button>
                            <button class="btn btn-sm btn-primary" data-restore-modal="${esc(r.run_id)}">${esc(t("recovery.btnRestoreOneDraft"))}</button>
                          </td>
                        </tr>`
                    )
                    .join("")}
                </tbody>
              </table>`
            : `<div class="notice-banner info">${esc(t("recovery.emptyTrash"))}</div>`
        }
      </section>

      <section class="card">
        <div class="card-header">
          <div class="card-title-group">
            <h2 class="card-title">${esc(t("recovery.archiveTitle"))}</h2>
            <span class="pill pill-neutral">${arch.length}</span>
          </div>
          <button class="btn btn-sm btn-primary" id="restoreArchiveBtn" ${state.checkedArchive.size ? "" : "disabled"}>${esc(t("recovery.btnRestoreArchive", { count: state.checkedArchive.size }))}</button>
        </div>
        ${
          arch.length
            ? `<table class="data-table">
                <thead><tr><th style="width:32px;">${esc(t("home.colSelect"))}</th><th>${esc(t("home.colRun"))}</th><th>${esc(t("recovery.colJob"))}</th><th>${esc(t("recovery.colVerify"))}</th><th style="text-align:right;">${esc(t("recovery.colQuickRestore"))}</th></tr></thead>
                <tbody>
                  ${arch
                    .map(
                      (r) => `
                        <tr>
                          <td><input type="checkbox" class="chk-arch" data-run-id="${esc(r.run_id)}" ${state.checkedArchive.has(r.run_id) ? "checked" : ""} /></td>
                          <td><div class="mono" style="font-weight:700;">${esc(r.run_id)}</div><div style="font-size:11.5px;color:var(--muted);">${esc(r.note)}</div></td>
                          <td class="mono">${esc(r.job_id)}</td>
                          <td><span class="pill ${workflowPillClass(r.workflow_code)}">${esc(r.verification_state)}</span></td>
                          <td style="text-align:right;">
                            <button class="btn btn-sm" data-open-detail="${esc(r.run_id)}">${esc(t("home.btnDetail"))}</button>
                            <button class="btn btn-sm btn-primary" data-restore-modal="${esc(r.run_id)}">${esc(t("recovery.btnRestoreOneArch"))}</button>
                          </td>
                        </tr>`
                    )
                    .join("")}
                </tbody>
              </table>`
            : `<div class="notice-banner info">${esc(t("recovery.emptyArchive"))}</div>`
        }
      </section>
    </div>
  `;

  host.querySelectorAll(".chk-trash").forEach((c) => {
    c.addEventListener("change", (e) => {
      if (e.target.checked) state.checkedTrash.add(e.target.dataset.runId);
      else state.checkedTrash.delete(e.target.dataset.runId);
      renderMain();
    });
  });
  host.querySelectorAll(".chk-arch").forEach((c) => {
    c.addEventListener("change", (e) => {
      if (e.target.checked) state.checkedArchive.add(e.target.dataset.runId);
      else state.checkedArchive.delete(e.target.dataset.runId);
      renderMain();
    });
  });

  document.getElementById("restoreTrashBtn")?.addEventListener("click", () => handleBatchVisibility("restore", [...state.checkedTrash]));
  document.getElementById("restoreArchiveBtn")?.addEventListener("click", () => handleBatchVisibility("restore", [...state.checkedArchive]));
  host.querySelectorAll("[data-restore-modal]").forEach((btn) => {
    btn.addEventListener("click", () => openRestoreConfirmModal(btn.dataset.restoreModal));
  });
  host.querySelectorAll("[data-open-detail]").forEach((btn) => {
    btn.addEventListener("click", () => openDrawer(btn.dataset.openDetail));
  });
}

// ---- Actions & Confirmation Modals ----

async function handleBatchApprove() {
  const checked = visibleRuns().filter((r) => state.checkedPending.has(r.run_id));
  if (!checked.length) return;
  try {
    const res = await api("/api/batch_approve", {
      items: checked.map((r) => ({ run_id: r.run_id, revision: r.current_rev, hash: r.review_hash })),
    });
    state.batchApproveBanner = res.results;
    state.checkedPending.clear();
    const ok = res.results.filter((x) => x.record).length;
    const err = res.results.filter((x) => x.error).length;
    toast(t("toast.batchDone", { ok, err }), err > 0);
    await refreshAll();
  } catch (err) {
    toast(err.message, true);
  }
}

async function handleBatchVisibility(action, runIds) {
  if (!runIds?.length) return;
  try {
    const res = await api("/api/batch_visibility", { action, run_ids: runIds });
    const errs = res.results.filter((x) => x.error);
    const ok = res.results.filter((x) => x.record);
    if (ok.length) {
      toast(t("toast.visMoved", { action, runs: ok.map((x) => x.run_id).join(", ") }));
    }
    if (errs.length) {
      toast(errs.map((x) => `${x.run_id}: ${x.error}`).join("; "), true);
    }
    await refreshAll();
  } catch (err) {
    toast(err.message, true);
  }
}

async function handleNotifyAgent(runId) {
  try {
    const rec = await api("/api/notify_agent", { run_id: runId, mode: "simulated_ack" });
    toast(t("toast.notifiedSimulated", { id: rec.agent_notification?.receipt_id || "-" }));
    await refreshAll();
  } catch (err) {
    toast(err.message, true);
  }
}

async function runPolicyAction(action, payload = null) {
  try {
    const res = await api("/api/auto_policy", { action, payload });
    toast(t("toast.policyUpdated", { status: res.auto_policy.status }));
    await refreshAll();
  } catch (err) {
    toast(err.message, true);
  }
}

function showModal(html) {
  document.getElementById("modalCard").innerHTML = html;
  document.getElementById("modalBackdrop").classList.remove("hidden");
}

function closeModal() {
  document.getElementById("modalBackdrop").classList.add("hidden");
}

function openCancelConfirmModal(runId) {
  const r = state.runs.find((x) => x.run_id === runId);
  if (!r) return;
  showModal(`
    <h3 class="card-title" style="color:var(--danger);">${esc(t("modal.cancelTitle"))}</h3>
    <div class="notice-banner danger">${esc(t("modal.cancelBody", { run: r.run_id, job: r.job_id }))}</div>
    <div class="modal-actions">
      <button class="btn" id="modalCloseBtn">${esc(t("modal.cancelKeepBtn"))}</button>
      <button class="btn btn-danger-outline" id="confirmCancelBtn">${esc(t("modal.cancelConfirmBtn"))}</button>
    </div>
  `);
  document.getElementById("modalCloseBtn").addEventListener("click", closeModal);
  document.getElementById("confirmCancelBtn").addEventListener("click", async () => {
    try {
      await api("/api/cancel_job", { run_id: runId });
      closeModal();
      toast(t("toast.cancelledJob", { run: r.run_id, job: r.job_id }));
      await refreshAll();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function openTrashConfirmModal(runId) {
  showModal(`
    <h3 class="card-title">${esc(t("modal.trashTitle"))}</h3>
    <div class="notice-banner warn">${esc(t("modal.trashBody", { run: runId }))}</div>
    <div class="modal-actions">
      <button class="btn" id="modalCloseBtn">${esc(t("modal.cancelBtn"))}</button>
      <button class="btn btn-warn-outline" id="confirmTrashBtn">${esc(t("modal.trashConfirmBtn"))}</button>
    </div>
  `);
  document.getElementById("modalCloseBtn").addEventListener("click", closeModal);
  document.getElementById("confirmTrashBtn").addEventListener("click", async () => {
    closeModal();
    await handleBatchVisibility("trash", [runId]);
  });
}

function openArchiveConfirmModal(runId) {
  showModal(`
    <h3 class="card-title">${esc(t("modal.archiveTitle"))}</h3>
    <div class="notice-banner info">${esc(t("modal.archiveBody", { run: runId }))}</div>
    <div class="modal-actions">
      <button class="btn" id="modalCloseBtn">${esc(t("modal.cancelBtn"))}</button>
      <button class="btn btn-primary" id="confirmArchiveBtn">${esc(t("modal.archiveConfirmBtn"))}</button>
    </div>
  `);
  document.getElementById("modalCloseBtn").addEventListener("click", closeModal);
  document.getElementById("confirmArchiveBtn").addEventListener("click", async () => {
    closeModal();
    await handleBatchVisibility("archive", [runId]);
  });
}

function openRestoreConfirmModal(runId) {
  const r = state.runs.find((x) => x.run_id === runId);
  const bodyKey = r?.visibility === "trashed" ? "modal.restoreDraftBody" : "modal.restoreArchBody";
  showModal(`
    <h3 class="card-title">${esc(t("modal.restoreTitle"))}</h3>
    <div class="notice-banner info">${esc(t(bodyKey, { run: runId }))}</div>
    <div class="modal-actions">
      <button class="btn" id="modalCloseBtn">${esc(t("modal.cancelBtn"))}</button>
      <button class="btn btn-primary" id="confirmRestoreBtn">${esc(t("modal.restoreConfirmBtn"))}</button>
    </div>
  `);
  document.getElementById("modalCloseBtn").addEventListener("click", closeModal);
  document.getElementById("confirmRestoreBtn").addEventListener("click", async () => {
    closeModal();
    await handleBatchVisibility("restore", [runId]);
  });
}

function openVerifyModal(runId) {
  showModal(`
    <h3 class="card-title">${esc(t("modal.verifyTitle"))}</h3>
    <div class="field">
      <label>${esc(t("modal.verifyLabel"))}</label>
      <input id="verifyNoteInput" placeholder="${esc(t("modal.verifyPlaceholder"))}" />
    </div>
    <div class="modal-actions">
      <button class="btn" id="modalCloseBtn">${esc(t("modal.cancelBtn"))}</button>
      <button class="btn btn-primary" id="confirmVerifyBtn">${esc(t("modal.verifyConfirmBtn"))}</button>
    </div>
  `);
  document.getElementById("modalCloseBtn").addEventListener("click", closeModal);
  document.getElementById("confirmVerifyBtn").addEventListener("click", async () => {
    try {
      await api("/api/mark_verified", { run_id: runId, note: document.getElementById("verifyNoteInput").value });
      closeModal();
      toast(t("toast.verifiedSaved", { run: runId }));
      await refreshAll();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

function openPolicyDetailModal() {
  const pol = state.context.auto_policy;
  showModal(`
    <h3 class="card-title">${esc(t("modal.policyDetailTitle"))}</h3>
    <div class="evidence-box">
      <div>${esc(t("policy.policyId", { id: pol.policy_id || "-" }))} · <b>${esc(t(`policy.${pol.status || "disabled"}`))}</b></div>
      <div>${esc(t("policy.template"))}<b class="mono">${esc(pol.template_run_id || "-")} · ${esc(pol.revision || "-")}</b></div>
      <div>${esc(t("policy.stages"))}<b>${esc((pol.stages || []).join(", "))}</b></div>
      <div>${esc(t("policy.partitions"))}<b class="mono">${esc((pol.partitions || []).join(", "))}</b></div>
      <div>${esc(t("policy.limits"))}<b>${esc(t("policy.limitsFmt", { cpus: pol.limits?.max_cpus_per_task, mem: pol.limits?.max_mem_gb, wall: pol.limits?.max_walltime_hours, arr: pol.limits?.max_array_tasks }))}</b></div>
      <div>${esc(t("policy.xyzWhitelist"))}<b class="mono">${esc((pol.coordinate_paths || []).join(", ") || t("policy.xyzNone"))}</b></div>
    </div>
    <div class="modal-actions">
      <button class="btn" id="modalCloseBtn">${esc(t("modal.closeBtn"))}</button>
    </div>
  `);
  document.getElementById("modalCloseBtn").addEventListener("click", closeModal);
}

function openEnablePolicyModal() {
  const candidates = visibleRuns().filter((r) => r.editable && !r.questions?.length && r.workflow_code !== "REVISION_REQ");
  const defaultCand = candidates.find((r) => r.run_id === "005_crest") || candidates[0];
  if (!defaultCand) return;
  showModal(`
    <h3 class="card-title">${esc(t("modal.policyEnableTitle"))}</h3>
    <div class="card-subtitle">${esc(t("modal.policyEnableDesc"))}</div>
    <div class="form-grid">
      <div class="field">
        <label>${esc(t("modal.policyTemplate"))}</label>
        <select id="polTplSelect">${candidates.map((c) => `<option value="${esc(c.run_id)}" ${c.run_id === defaultCand.run_id ? "selected" : ""}>${esc(c.run_id)} (${esc(c.software || c.stage)})</option>`).join("")}</select>
      </div>
      <div class="field"><label>${esc(t("modal.policyPartitions"))}</label><input id="polPartInput" class="mono" value="demo_cpu" /></div>
      <div class="field"><label>${esc(t("modal.policyMaxSub"))}</label><input id="polCountInput" type="number" min="1" value="5" /></div>
      <div class="field"><label>${esc(t("modal.policyHours"))}</label><input id="polHoursInput" type="number" min="1" value="12" /></div>
      <div class="field"><label>${esc(t("modal.policyCpus"))}</label><input id="max_cpus_per_task" type="number" min="1" value="12" /></div>
      <div class="field"><label>${esc(t("modal.policyMem"))}</label><input id="max_mem_gb" type="number" min="1" value="32" /></div>
      <div class="field"><label>${esc(t("modal.policyWall"))}</label><input id="max_walltime_hours" type="number" min="1" value="24" /></div>
      <div class="field"><label>${esc(t("modal.policyArray"))}</label><input id="max_array_tasks" type="number" min="1" value="16" /></div>
      <div class="field" style="grid-column:1 / -1;"><label>${esc(t("modal.policyXyz"))}</label><input id="polXyzInput" class="mono" value="inputs/cluster_seed.xyz" /></div>
    </div>
    <div class="modal-actions">
      <button class="btn" id="modalCloseBtn">${esc(t("modal.cancelBtn"))}</button>
      <button class="btn btn-primary" id="confirmEnablePolBtn">${esc(t("modal.policyEnableBtn"))}</button>
    </div>
  `);
  document.getElementById("modalCloseBtn").addEventListener("click", closeModal);
  document.getElementById("confirmEnablePolBtn").addEventListener("click", async () => {
    const rid = document.getElementById("polTplSelect").value;
    const cand = candidates.find((x) => x.run_id === rid);
    const xyzRaw = document.getElementById("polXyzInput").value.trim();
    const payload = {
      template_run_id: cand.run_id,
      revision: cand.current_rev,
      hash: cand.review_hash,
      stages: [cand.stage, "Gaussian"],
      partitions: document.getElementById("polPartInput").value.split(",").map((s) => s.trim()).filter(Boolean),
      limits: {
        max_cpus_per_task: Number(document.getElementById("max_cpus_per_task").value),
        max_mem_gb: Number(document.getElementById("max_mem_gb").value),
        max_walltime_hours: Number(document.getElementById("max_walltime_hours").value),
        max_array_tasks: Number(document.getElementById("max_array_tasks").value),
      },
      coordinate_paths: xyzRaw ? xyzRaw.split(",").map((s) => s.trim()).filter(Boolean) : [],
      max_submissions: Number(document.getElementById("polCountInput").value),
      valid_hours: Number(document.getElementById("polHoursInput").value),
    };
    try {
      await api("/api/auto_policy", { action: "enable", payload });
      closeModal();
      toast(t("toast.policyEnabled", { run: cand.run_id, rev: cand.current_rev }));
      await refreshAll();
    } catch (err) {
      toast(err.message, true);
    }
  });
}

async function openDrawer(runId) {
  state.selectedRunId = runId;
  state.drawerRunId = runId;
  state.drawerDetail = await api(`/api/run?id=${encodeURIComponent(runId)}`);
  state.drawerTailTask = state.drawerDetail.tasks?.[0]?.task_id || "0";
  renderShell();
  renderDrawer();
  document.getElementById("drawerBackdrop").classList.remove("hidden");
}

function closeDrawer() {
  state.drawerRunId = null;
  state.drawerDetail = null;
  document.getElementById("drawerBackdrop").classList.add("hidden");
}

function renderDrawer() {
  const r = state.drawerDetail;
  if (!r) return;

  document.getElementById("drawerTitleRow").innerHTML = `
    <span class="mono">${esc(r.run_id)}</span>
    <span class="pill pill-neutral">${esc(r.software || r.stage)}</span>
    <span class="pill ${workflowPillClass(r.workflow_code)}">${esc(workflowLabel(r.workflow_code))}</span>
    <span class="pill ${slurmPillClass(r.slurm_state_code)}">${esc(slurmLabel(r.slurm_state_code))}</span>
    <span class="pill ${calcPillClass(r.calc_status)}">${esc(calcLabel(r.calc_status))}</span>
  `;
  document.getElementById("drawerSubtitle").textContent = t("detail.subtitle", {
    job: r.job_id_full,
    rev: r.current_rev,
    subRev: r.submitted_rev || "-",
    hash: r.manifest_hash,
  });

  // Requirement 2: State-gated lifecycle actions directly in Detail Drawer (NEVER permanent delete!)
  const actions = [];
  if (r.editable) {
    actions.push(`<button class="btn btn-sm btn-primary" id="drQuickEditBtn">${esc(t("detail.btnQuickEdit"))}</button>`);
    actions.push(`<button class="btn btn-sm" id="drFullEditBtn">${esc(t("detail.btnFullEdit"))}</button>`);
  }
  if (r.can_trash) actions.push(`<button class="btn btn-sm btn-warn-outline" id="drTrashBtn">${esc(t("detail.btnTrash"))}</button>`);
  if (r.can_archive) actions.push(`<button class="btn btn-sm" id="drArchiveBtn">${esc(t("detail.btnArchive"))}</button>`);
  if (r.can_cancel) actions.push(`<button class="btn btn-sm btn-danger-outline" id="drCancelBtn">${esc(t("detail.btnCancel"))}</button>`);
  if (r.can_restore) actions.push(`<button class="btn btn-sm btn-primary" id="drRestoreBtn">${esc(t("detail.btnRestore"))}</button>`);
  if (r.can_verify) actions.push(`<button class="btn btn-sm" id="drVerifyBtn">${esc(t("detail.btnVerify"))}</button>`);
  actions.push(`<button class="btn btn-sm" id="drCloseBtn">${esc(t("detail.btnClose"))}</button>`);
  document.getElementById("drawerHeaderActions").innerHTML = actions.join("");

  const needDecision = r.workflow_code === "NEEDS_INPUT";
  const isFailed = isFailedRun(r);
  const showReceipt = isFailed || r.workflow_code === "REVISION_REQ";
  const tailLog = r.logs?.[state.drawerTailTask] || t("detail.logEmpty");

  document.getElementById("drawerBody").innerHTML = `
    ${
      isFailed
        ? `<div class="failure-reason-box">
             <div style="margin-bottom:4px;">${esc(t("detail.failureHighlightTitle"))}</div>
             <div>${esc(r.failure_reason || r.calc_summary)}</div>
           </div>`
        : ""
    }

    <div class="evidence-box">
      <div><b>${esc(t("detail.noteLabel"))}</b>：${esc(r.note)}</div>
      <div><b>${esc(t("detail.slurmLabel"))}</b>：<span class="pill ${slurmPillClass(r.slurm_state_code)}">${esc(slurmLabel(r.slurm_state_code))}</span> · <span class="mono">${esc(r.slurm_summary)}</span></div>
      <div><b>${esc(t("detail.calcLabel"))}</b>：<span class="pill ${calcPillClass(r.calc_status)}">${esc(calcLabel(r.calc_status))}</span> · ${esc(r.calc_summary)}</div>
      <div><b>${esc(t("detail.submittedVerifyLabel"))}</b>：<span class="mono">${esc(r.submitted_rev || "-")} · ${esc(r.submitted_hash ? r.submitted_hash.slice(0, 16) : "-")}</span></div>
    </div>

    ${showReceipt ? renderReceiptBox(r.agent_notification, r.run_id, isFailed) : ""}

    ${
      needDecision
        ? `<div class="notice-banner warn">
             <strong>${esc(t("detail.needsInputTitle"))}</strong>
             ${(r.questions || []).map((q) => `<div>• ${esc(q)}</div>`).join("")}
             <div class="field" style="margin-top:6px;">
               <label>${esc(t("detail.replyLabel"))}</label>
               <input id="drHumanReply" value="" placeholder="${esc(t("detail.replyPlaceholder"))}" />
             </div>
             <div class="toolbar-inline" style="margin-top:6px;">
               <button class="btn btn-sm btn-warn-outline" id="drReturnAgentBtn">${esc(t("detail.btnReturnAgent"))}</button>
             </div>
           </div>`
        : ""
    }

    <div>
      <div style="font-weight:700;margin-bottom:6px;">${esc(t("detail.subtasksTitle"))}</div>
      <table class="data-table">
        <thead>
          <tr><th>${esc(t("detail.colSubId"))}</th><th>${esc(t("detail.colSubInput"))}</th><th>${esc(t("detail.colSubSlurm"))}</th><th>${esc(t("detail.colSubCalc"))}</th><th>${esc(t("detail.colSubVerify"))}</th></tr>
        </thead>
        <tbody>
          ${(r.tasks || [])
            .map(
              (tk) => `
              <tr data-pick-tail="${esc(tk.task_id)}" style="cursor:pointer;${tk.task_id === state.drawerTailTask ? "background:#EFF6FF;" : ""}">
                <td class="mono">${esc(tk.label)}</td>
                <td class="mono" style="font-size:11.5px;">${esc(tk.input_rel)} (${esc(tk.sha)})</td>
                <td><span class="pill ${slurmPillClass(tk.slurm_state)}">${esc(tk.scheduler)}</span></td>
                <td style="${tk.calc_status === "failed" ? "color:var(--danger);font-weight:700;" : ""}">${esc(tk.program)}</td>
                <td>${esc(tk.verification)}</td>
              </tr>`
            )
            .join("")}
        </tbody>
      </table>
    </div>

    <div>
      <div style="font-weight:700;margin-bottom:6px;">${esc(t("detail.logTitle", { task: state.drawerTailTask }))}</div>
      <div class="diff-viewer" style="min-height:80px;max-height:140px;">${esc(tailLog)}</div>
    </div>

    <div>
      <div style="font-weight:700;margin-bottom:6px;">${esc(t("detail.eventsTitle"))}</div>
      <div class="evidence-box">
        ${(r.event_evidence || [])
          .map(
            (ev) => `
            <div style="border-bottom:1px solid var(--border);padding-bottom:4px;margin-bottom:4px;">
              <span class="mono" style="color:var(--muted);">${esc(ev.at)}</span> ·
              <b>${esc(ev.actor)}</b> · <b>${esc(ev.event)}</b> — ${esc(ev.detail)}
              ${ev.manifest_sha256 ? `<div class="mono" style="font-size:11px;color:var(--muted);">sha256=${esc(ev.manifest_sha256.slice(0, 16))}</div>` : ""}
            </div>`
          )
          .join("")}
      </div>
    </div>
  `;

  document.getElementById("drCloseBtn")?.addEventListener("click", closeDrawer);
  document.getElementById("drQuickEditBtn")?.addEventListener("click", async () => {
    const rid = r.run_id;
    closeDrawer();
    state.view = "quick-edit";
    state.edit.mode = "quick";
    state.edit.runId = rid;
    state.edit.changes = {};
    await ensureEditLoaded(rid);
    renderShell();
    renderMain();
  });
  document.getElementById("drFullEditBtn")?.addEventListener("click", async () => {
    const rid = r.run_id;
    closeDrawer();
    state.view = "quick-edit";
    state.edit.mode = "full";
    state.edit.runId = rid;
    state.edit.changes = {};
    await ensureEditLoaded(rid);
    renderShell();
    renderMain();
  });
  document.getElementById("drTrashBtn")?.addEventListener("click", () => openTrashConfirmModal(r.run_id));
  document.getElementById("drArchiveBtn")?.addEventListener("click", () => openArchiveConfirmModal(r.run_id));
  document.getElementById("drCancelBtn")?.addEventListener("click", () => openCancelConfirmModal(r.run_id));
  document.getElementById("drRestoreBtn")?.addEventListener("click", () => openRestoreConfirmModal(r.run_id));
  document.getElementById("drVerifyBtn")?.addEventListener("click", () => openVerifyModal(r.run_id));

  document.getElementById("drReturnAgentBtn")?.addEventListener("click", async () => {
    const reply = document.getElementById("drHumanReply")?.value || "";
    try {
      await api("/api/return_for_revision", { run_id: r.run_id, human_reply: reply });
      toast(t("toast.returnedNoReceipt"));
      await refreshAll();
    } catch (err) {
      toast(err.message, true);
    }
  });
  document.getElementById("drawerBody").querySelectorAll("[data-notify-agent]").forEach((btn) => {
    btn.addEventListener("click", () => handleNotifyAgent(btn.dataset.notifyAgent));
  });
  document.querySelectorAll("[data-pick-tail]").forEach((row) => {
    row.addEventListener("click", () => {
      state.drawerTailTask = row.dataset.pickTail;
      renderDrawer();
    });
  });
}

async function init() {
  state.locale = await api("/locales/zh-CN.json");
  applyStaticTranslations();

  const params = new URLSearchParams(window.location.search);
  const viewParam = params.get("view");
  if (["home", "steps", "quick-edit", "recovery"].includes(viewParam)) state.view = viewParam;
  else if (viewParam === "timeline") state.view = "steps";

  const runParam = params.get("run");
  if (runParam) {
    state.selectedRunId = runParam;
    state.edit.runId = runParam;
  }
  const selectParam = params.get("demo_select");
  if (selectParam) {
    selectParam.split(",").map((s) => s.trim()).filter(Boolean).forEach((id) => state.checkedPending.add(id));
  }
  const changesParam = params.get("demo_changes");
  if (changesParam) {
    changesParam.split(",").forEach((pair) => {
      const [k, ...rest] = pair.split(":");
      if (k && rest.length) state.edit.changes[k.trim()] = rest.join(":").trim();
    });
  }

  document.querySelectorAll(".segmented-nav .seg-btn").forEach((btn) => {
    btn.addEventListener("click", async () => {
      state.view = btn.dataset.view;
      if (state.view === "quick-edit") await ensureEditLoaded(state.edit.runId);
      renderShell();
      renderMain();
    });
  });

  document.getElementById("stageMiniCard").addEventListener("click", () => {
    state.view = "steps";
    renderShell();
    renderMain();
  });

  document.querySelectorAll("#sidebarFooterLinks [data-view]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.view = btn.dataset.view;
      renderShell();
      renderMain();
    });
  });

  document.getElementById("sidebarSearch").addEventListener("input", (e) => {
    state.search = e.target.value;
    renderShell();
  });

  document.querySelectorAll("#sidebarFilters .chip").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.filter = btn.dataset.filter;
      renderShell();
    });
  });

  document.getElementById("sidebarRunList").addEventListener("click", (e) => {
    const item = e.target.closest(".rail-item");
    if (item) openDrawer(item.dataset.runId);
  });

  document.getElementById("topPrimaryBtn").addEventListener("click", handleBatchApprove);
  document.getElementById("topPolicyPill").addEventListener("click", openPolicyDetailModal);
  document.getElementById("resetDemoBtn").addEventListener("click", async () => {
    await api("/api/reset", {});
    state.checkedPending.clear();
    state.checkedTrash.clear();
    state.checkedArchive.clear();
    state.batchApproveBanner = null;
    state.edit.changes = {};
    closeDrawer();
    toast(t("toast.resetDone"));
    await refreshAll(false);
  });

  document.getElementById("drawerBackdrop").addEventListener("click", (e) => {
    if (e.target.id === "drawerBackdrop") closeDrawer();
  });
  document.getElementById("modalBackdrop").addEventListener("click", (e) => {
    if (e.target.id === "modalBackdrop") closeModal();
  });

  await refreshAll();
  const openDetailParam = params.get("open_detail");
  if (openDetailParam) {
    await openDrawer(openDetailParam);
  }
}

init().catch((err) => toast(err.message, true));
