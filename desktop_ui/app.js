"use strict";

const QUEUED_STATES = new Set(["PENDING", "CONFIGURING", "RESIZING", "SUSPENDED", "REQUEUE_HOLD", "REQUEUED"]);
const RUNNING_STATES = new Set(["RUNNING", "COMPLETING", "STAGE_OUT"]);
const COMPLETED_STATES = new Set(["COMPLETED"]);
const FAILED_STATES = new Set([
  "FAILED",
  "TIMEOUT",
  "OUT_OF_MEMORY",
  "CANCELLED",
  "NODE_FAIL",
  "PREEMPTED",
  "BOOT_FAIL",
  "DEADLINE",
  "REVOKED",
  "SPECIAL_EXIT"
]);

const CONVERGENCE_ORDER = [
  "maximum_force",
  "rms_force",
  "maximum_displacement",
  "rms_displacement"
];

const KNOWN_REASON_CODES = new Set([
  "optimization_steps_exceeded",
  "scf_not_converged",
  "gaussian_error"
]);

const state = {
  lang: "zh-CN",
  locale: {},
  connections: [],
  connectionsLoaded: false,
  selectedConnectionId: null,
  activeConnectionId: null,
  status: "disconnected",
  lastSuccessAt: null,
  retryAfterSeconds: 30,
  nextPollAt: null,
  errorKey: null,
  jobs: [],
  assocFilter: "project",
  stateFilter: "all",
  search: "",
  selectedJobId: null,
  detailLoading: false,
  detailErrorKey: null,
  detailData: null,
  detailSeq: 0,
  connectionEpoch: 0,
  connecting: false,
  disconnecting: false,
  pollingInFlight: false,
  pollTimer: null,
  countdownTimer: null,
  copiedTimer: null
};

function t(key, vars = {}) {
  const parts = String(key || "").split(".");
  let cur = state.locale;
  for (const part of parts) {
    if (cur && typeof cur === "object" && Object.prototype.hasOwnProperty.call(cur, part)) {
      cur = cur[part];
    } else {
      cur = null;
      break;
    }
  }
  const template = typeof cur === "string" ? cur : key;
  return template.replace(/\{([A-Za-z0-9_]+)\}/g, (_, name) =>
    Object.prototype.hasOwnProperty.call(vars, name) && vars[name] !== null && vars[name] !== undefined
      ? String(vars[name])
      : `{${name}}`
  );
}

function el(tag, className = "", text = null) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== null && text !== undefined) node.textContent = String(text);
  return node;
}

class ApiError extends Error {
  constructor(status, errorKey, payload = null) {
    super(errorKey || "request_failed");
    this.status = status;
    this.errorKey = errorKey || "request_failed";
    this.payload = payload;
  }
}

async function apiGet(relativeUrl) {
  let response;
  try {
    response = await fetch(relativeUrl, { method: "GET", cache: "no-store" });
  } catch {
    throw new ApiError(0, "request_failed");
  }
  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  if (!response.ok) {
    throw new ApiError(response.status, data?.error_key || "request_failed", data);
  }
  return data;
}

async function apiPost(relativeUrl, payload) {
  let response;
  try {
    response = await fetch(relativeUrl, {
      method: "POST",
      cache: "no-store",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload)
    });
  } catch {
    throw new ApiError(0, "request_failed");
  }
  let data = null;
  try {
    data = await response.json();
  } catch {
    data = null;
  }
  if (!response.ok) {
    throw new ApiError(response.status, data?.error_key || "request_failed", data);
  }
  return data;
}

function initialLanguage() {
  const param = new URLSearchParams(window.location.search).get("lang");
  if (param === "en" || param === "zh-CN") return param;
  try {
    const saved = window.localStorage.getItem("hpc_desktop_lang");
    if (saved === "en" || saved === "zh-CN") return saved;
  } catch {
    // Ignore storage unavailability in locked-down webviews.
  }
  return "zh-CN";
}

async function loadLocale(lang) {
  const safeLang = lang === "en" ? "en" : "zh-CN";
  state.lang = safeLang;
  state.locale = await apiGet(`./locales/${safeLang}.json`);
  document.documentElement.lang = safeLang;
  try {
    window.localStorage.setItem("hpc_desktop_lang", safeLang);
  } catch {
    // Ignore storage unavailability.
  }
  document.title = t("app.title");
  document.querySelectorAll("[data-i18n]").forEach((node) => {
    node.textContent = t(node.dataset.i18n);
  });
  document.querySelectorAll("[data-i18n-placeholder]").forEach((node) => {
    node.placeholder = t(node.dataset.i18nPlaceholder);
  });
  const langBtn = document.getElementById("langToggleBtn");
  if (langBtn) {
    langBtn.setAttribute("aria-label", t("app.langSwitchLabel"));
    langBtn.textContent = t("app.langSwitchBtn");
  }
}

function normalizeStateCode(code) {
  const raw = String(code || "UNKNOWN").trim().toUpperCase();
  return raw.split("+", 1)[0].split(" ", 1)[0] || "UNKNOWN";
}

function jobBucket(job) {
  const code = normalizeStateCode(job.scheduler_state);
  if (QUEUED_STATES.has(code)) return "queued";
  if (RUNNING_STATES.has(code)) return "running";
  if (COMPLETED_STATES.has(code)) {
    return job.program_status === "failed" ? "failed" : "completed";
  }
  if (FAILED_STATES.has(code) || job.program_status === "failed") return "failed";
  return "unknown";
}

function hasSilentProgramFailure(job) {
  return normalizeStateCode(job.scheduler_state) === "COMPLETED" && job.program_status === "failed";
}

function schedulerLabel(code) {
  const norm = normalizeStateCode(code);
  const key = `job.scheduler.${norm}`;
  const translated = t(key);
  return translated === key ? norm : translated;
}

function schedulerPillClass(code) {
  const norm = normalizeStateCode(code);
  if (QUEUED_STATES.has(norm)) return "pill-queued";
  if (RUNNING_STATES.has(norm)) return "pill-accent";
  if (COMPLETED_STATES.has(norm)) return "pill-success";
  if (FAILED_STATES.has(norm)) return "pill-danger";
  return "pill-warn";
}

function programLabel(programStatus) {
  const status = programStatus || "unverified";
  const key = `job.program.${status}`;
  const translated = t(key);
  return translated === key ? status : translated;
}

function programPillClass(programStatus) {
  if (programStatus === "succeeded") return "pill-success";
  if (programStatus === "failed") return "pill-danger";
  if (programStatus === "running") return "pill-accent";
  return "pill-neutral";
}

function sourceLabel(source) {
  const key = `job.source.${source || "unconfirmed"}`;
  const translated = t(key);
  return translated === key ? String(source || "") : translated;
}

function formatTimestamp(isoString) {
  if (!isoString) return t("app.neverSynced");
  const ms = Date.parse(isoString);
  if (Number.isNaN(ms)) return String(isoString);
  try {
    return new Intl.DateTimeFormat(state.lang, {
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      second: "2-digit",
      hour12: false
    }).format(new Date(ms));
  } catch {
    return String(isoString);
  }
}

function localizedError(errorKey) {
  if (!errorKey) return "";
  const key = `errors.${errorKey}`;
  const translated = t(key);
  return translated === key ? String(errorKey) : translated;
}

function connectionLabelById(id) {
  const found = state.connections.find((c) => c.id === id);
  return found ? found.label : id || "";
}

function scopedJobs() {
  return state.assocFilter === "all" ? state.jobs :
    state.jobs.filter((job) => projectList.selected && job.project?.id === projectList.selected);
}

function filteredJobs() {
  const q = state.search.trim().toLowerCase();
  return scopedJobs().filter((job) => {
    if (state.stateFilter !== "all" && jobBucket(job) !== state.stateFilter) return false;
    if (!q) return true;
    const haystack = [
      job.id,
      job.scheduler_state,
      schedulerLabel(job.scheduler_state),
      job.exit_code,
      job.source,
      job.program_status,
      job.project?.label,
      job.project?.run_id
    ]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();
    return haystack.includes(q);
  });
}

function knownLogStatus(status) {
  return status === "ok" || status === "unverified" || status === "not_found" || status === "unavailable"
    ? status
    : "unavailable";
}

function parseOptionalInt(value) {
  if (value === null || value === undefined || value === "") return null;
  const num = Number(value);
  return Number.isInteger(num) && num >= 0 ? num : null;
}

function formatMetricValue(value) {
  if (value === null || value === undefined || value === "") return "-";
  const num = Number(value);
  if (!Number.isFinite(num)) return String(value);
  if (num !== 0 && Math.abs(num) < 1e-5) return num.toExponential(3);
  return num.toFixed(6);
}

function reasonTitle(reasonCode) {
  if (!reasonCode) return t("detail.diagnosis.reasons.programFailedGeneric");
  const code = String(reasonCode);
  if (KNOWN_REASON_CODES.has(code)) {
    return t(`detail.diagnosis.reasons.${code}`);
  }
  return t("detail.diagnosis.reasons.unknown", { code });
}

function reasonDescription(reasonCode) {
  if (!reasonCode) return t("detail.diagnosis.reasonDesc.programFailedGeneric");
  const code = String(reasonCode);
  if (KNOWN_REASON_CODES.has(code)) {
    return t(`detail.diagnosis.reasonDesc.${code}`);
  }
  return t("detail.diagnosis.reasonDesc.unknown", { code });
}

function metricLabel(metricKey) {
  const key = `detail.diagnosis.convMetrics.${metricKey}`;
  const translated = t(key);
  return translated === key ? String(metricKey) : translated;
}

function orderedConvergenceEntries(convergenceObj) {
  if (!convergenceObj || typeof convergenceObj !== "object" || Array.isArray(convergenceObj)) {
    return [];
  }
  const keys = Object.keys(convergenceObj).filter((key) => {
    const item = convergenceObj[key];
    return item && typeof item === "object";
  });
  const known = CONVERGENCE_ORDER.filter((key) => keys.includes(key));
  const extra = keys.filter((key) => !CONVERGENCE_ORDER.includes(key));
  return [...known, ...extra].map((key) => ({ key, ...convergenceObj[key] }));
}

function stepProgressText(step, maxSteps) {
  if (step !== null && maxSteps !== null) {
    return t("detail.diagnosis.optStepOfMax", { step, max: maxSteps });
  }
  if (maxSteps !== null) {
    return t("detail.diagnosis.optMaxOnly", { max: maxSteps });
  }
  if (step !== null) {
    return t("detail.diagnosis.optStepOnly", { step });
  }
  return "";
}

function renderOptimizationPanel(step, maxSteps, convergenceEntries, isFailed) {
  const panel = el("div", "opt-diagnosis-panel");

  if (step !== null || maxSteps !== null) {
    const progBlock = el("div", "opt-progress-block");
    const progTop = el("div", "opt-progress-top");
    progTop.appendChild(el("span", "opt-section-label", t("detail.diagnosis.optProgressTitle")));
    progTop.appendChild(el("span", "opt-step-value mono", stepProgressText(step, maxSteps)));
    progBlock.appendChild(progTop);

    if (step !== null && maxSteps !== null && maxSteps > 0) {
      const pct = Math.max(0, Math.min(100, Math.round((step / maxSteps) * 100)));
      const track = el("div", "opt-progress-track");
      const fill = el("div", `opt-progress-fill${isFailed ? " danger" : ""}`);
      fill.style.width = `${pct}%`;
      track.appendChild(fill);
      progBlock.appendChild(track);
    }
    panel.appendChild(progBlock);
  }

  if (convergenceEntries.length > 0) {
    const convBlock = el("div", "convergence-block");
    const convHeader = el("div", "convergence-header");
    convHeader.appendChild(el("span", "opt-section-label", t("detail.diagnosis.convergenceTitle")));

    const passedCount = convergenceEntries.filter((entry) => entry.passed === true).length;
    const allPassed = passedCount === convergenceEntries.length;
    convHeader.appendChild(
      el(
        "span",
        `pill ${allPassed ? "pill-success" : "pill-danger"}`,
        t("detail.diagnosis.convergenceSummary", { passed: passedCount, total: convergenceEntries.length })
      )
    );
    convBlock.appendChild(convHeader);

    const tableWrap = el("div", "convergence-table-wrap");
    const table = el("table", "convergence-table");
    const headRow = table.createTHead().insertRow();
    const columns = [
      { key: "convColMetric", cls: "" },
      { key: "convColValue", cls: "conv-num" },
      { key: "convColThreshold", cls: "conv-num" },
      { key: "convColStatus", cls: "conv-status" }
    ];
    for (const col of columns) {
      const th = el("th", col.cls, t(`detail.diagnosis.${col.key}`));
      th.scope = "col";
      headRow.appendChild(th);
    }

    const tbody = table.createTBody();
    for (const entry of convergenceEntries) {
      const tr = tbody.insertRow();
      if (entry.passed === false) {
        tr.className = "conv-row-fail";
      }
      tr.appendChild(el("td", "conv-metric-name", metricLabel(entry.key)));
      tr.appendChild(el("td", "conv-num mono", formatMetricValue(entry.value)));
      tr.appendChild(el("td", "conv-num mono", formatMetricValue(entry.threshold)));

      const statusTd = el("td", "conv-status");
      const pillCls = entry.passed === true ? "pill-success" : entry.passed === false ? "pill-danger" : "pill-neutral";
      const pillText =
        entry.passed === true
          ? t("detail.diagnosis.convPass")
          : entry.passed === false
            ? t("detail.diagnosis.convFail")
            : t("detail.diagnosis.convUnknown");
      statusTd.appendChild(el("span", `pill ${pillCls}`, pillText));
      tr.appendChild(statusTd);
    }

    tableWrap.appendChild(table);
    convBlock.appendChild(tableWrap);
    panel.appendChild(convBlock);
  }

  return panel;
}

function renderRawEvidenceDetails(logStatus, logText) {
  const details = el("details", "raw-evidence-details");
  const summary = el("summary", "raw-evidence-summary");

  const left = el("span", "raw-evidence-summary-left");
  const chevron = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  chevron.setAttribute("class", "raw-evidence-chevron");
  chevron.setAttribute("viewBox", "0 0 24 24");
  chevron.setAttribute("fill", "none");
  chevron.setAttribute("stroke", "currentColor");
  chevron.setAttribute("stroke-width", "2.2");
  chevron.setAttribute("stroke-linecap", "round");
  chevron.setAttribute("stroke-linejoin", "round");
  chevron.setAttribute("aria-hidden", "true");
  const poly = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
  poly.setAttribute("points", "9 18 15 12 9 6");
  chevron.appendChild(poly);
  left.appendChild(chevron);

  left.appendChild(el("span", "", t("detail.diagnosis.rawEvidenceTitle")));
  left.appendChild(
    el("span", "pill pill-success", `${t("detail.logStatusLabel")}: ${t(`detail.logStatus.${logStatus}`)}`)
  );

  const lineCount = logText ? logText.split(/\r?\n/).filter((line) => line.length > 0).length : 0;
  left.appendChild(
    el(
      "span",
      "pill pill-neutral mono",
      lineCount > 0 ? t("detail.diagnosis.rawEvidenceLines", { count: lineCount }) : t("detail.diagnosis.rawEvidenceEmpty")
    )
  );
  summary.appendChild(left);
  summary.appendChild(el("span", "raw-evidence-toggle-hint", t("detail.diagnosis.rawEvidenceToggle")));
  details.appendChild(summary);

  const body = el("div", "raw-evidence-body");
  if (logText) {
    const toolbar = el("div", "raw-evidence-toolbar");
    toolbar.appendChild(el("span", "raw-evidence-note", t("detail.diagnosis.rawEvidenceScopeNote")));

    const copyBtn = el("button", "btn btn-sm", t("detail.copyLogBtn"));
    copyBtn.type = "button";
    copyBtn.addEventListener("click", async () => {
      try {
        if (navigator.clipboard && navigator.clipboard.writeText) {
          await navigator.clipboard.writeText(logText);
        }
        copyBtn.textContent = t("detail.copiedLogBtn");
        if (state.copiedTimer) window.clearTimeout(state.copiedTimer);
        state.copiedTimer = window.setTimeout(() => {
          copyBtn.textContent = t("detail.copyLogBtn");
        }, 1600);
      } catch {
        // Ignore clipboard failure in restricted webview.
      }
    });
    toolbar.appendChild(copyBtn);
    body.appendChild(toolbar);

    const pre = el("pre", "log-pre");
    pre.textContent = logText;
    body.appendChild(pre);
  } else {
    body.appendChild(el("div", "notice-banner neutral", t("detail.logNotice.emptyOk")));
  }
  details.appendChild(body);
  return details;
}

function applyJobsSnapshot(snapshot, fallbackConnectionId = null) {
  const nextStatus = snapshot?.status || "disconnected";
  const nextConnId = snapshot?.connection_id !== undefined ? snapshot.connection_id : fallbackConnectionId;
  const retrySec = Math.max(30, Math.ceil(Number(snapshot?.retry_after_seconds) || 30));

  if (state.activeConnectionId !== nextConnId) {
    state.jobs = [];
    state.lastSuccessAt = null;
    state.selectedJobId = null;
    state.detailData = null;
  }
  state.activeConnectionId = nextConnId;
  state.status = nextStatus;
  state.retryAfterSeconds = retrySec;
  state.errorKey = snapshot?.error_key || null;

  if (nextStatus === "disconnected") {
    state.lastSuccessAt = null;
    state.jobs = [];
    state.selectedJobId = null;
    state.detailData = null;
    state.detailErrorKey = null;
    stopPolling();
    return;
  }

  if (snapshot?.last_success_at) {
    state.lastSuccessAt = snapshot.last_success_at;
  } else if (nextStatus === "stale" && !snapshot?.last_success_at && (!snapshot?.jobs || !snapshot.jobs.length)) {
    state.lastSuccessAt = null;
  }

  if (nextStatus === "connected") {
    state.jobs = Array.isArray(snapshot?.jobs) ? snapshot.jobs : [];
  } else if (nextStatus === "stale") {
    if (Array.isArray(snapshot?.jobs) && snapshot.jobs.length > 0) {
      state.jobs = snapshot.jobs;
    } else if (!state.lastSuccessAt) {
      state.jobs = [];
    }
  }

  if (state.selectedJobId && !scopedJobs().some((j) => j.id === state.selectedJobId)) {
    state.selectedJobId = null;
    state.detailData = null;
    state.detailErrorKey = null;
  }
  scheduleNextPoll();
}

function stopPolling() {
  if (state.pollTimer) {
    window.clearTimeout(state.pollTimer);
    state.pollTimer = null;
  }
  state.nextPollAt = null;
  renderCountdown();
}

function scheduleNextPoll() {
  if (state.pollTimer) {
    window.clearTimeout(state.pollTimer);
    state.pollTimer = null;
  }
  if (!state.activeConnectionId || state.status === "disconnected") {
    state.nextPollAt = null;
    renderCountdown();
    return;
  }
  const waitMs = Math.max(30, state.retryAfterSeconds) * 1000;
  state.nextPollAt = Date.now() + waitMs;
  state.pollTimer = window.setTimeout(() => {
    pollJobs();
  }, waitMs);
  renderCountdown();
}

function renderCountdown() {
  const countdownEl = document.getElementById("pollCountdownText");
  if (!countdownEl) return;
  if (!state.nextPollAt || state.status === "disconnected") {
    countdownEl.textContent = "";
    return;
  }
  const remaining = Math.max(0, Math.ceil((state.nextPollAt - Date.now()) / 1000));
  countdownEl.textContent = t("connection.nextPollIn", { seconds: remaining });
}

function renderTopbarAndConnection() {
  const topPill = document.getElementById("topbarStatusPill");
  const topText = document.getElementById("topbarStatusText");
  const panelPill = document.getElementById("panelStatusPill");
  const panelText = document.getElementById("panelStatusText");

  const statusText = t(`connection.status.${state.status}`);
  topPill.className = `status-pill ${state.status}`;
  topText.textContent = statusText;
  panelPill.className = `status-pill ${state.status}`;
  panelText.textContent = statusText;

  const syncEl = document.getElementById("topbarSyncTime");
  syncEl.textContent = state.lastSuccessAt ? formatTimestamp(state.lastSuccessAt) : t("app.neverSynced");
  syncEl.title = state.lastSuccessAt || "";

  const refreshBtn = document.getElementById("topbarRefreshBtn");
  refreshBtn.disabled = !state.activeConnectionId || state.connecting || state.pollingInFlight;

  const select = document.getElementById("connectionSelect");
  select.innerHTML = "";
  if (state.connections.length === 0) {
    const emptyOpt = el("option", "", t("connection.emptyOption"));
    emptyOpt.value = "";
    select.appendChild(emptyOpt);
    select.disabled = true;
  } else {
    select.disabled = state.connecting || state.disconnecting;
    const placeholderOpt = el("option", "", t("connection.selectPlaceholder"));
    placeholderOpt.value = "";
    select.appendChild(placeholderOpt);
    for (const conn of state.connections) {
      const opt = el("option", "", conn.label);
      opt.value = conn.id;
      select.appendChild(opt);
    }
    select.value = state.selectedConnectionId || "";
  }

  const connectBtn = document.getElementById("connectBtn");
  if (state.connecting) {
    connectBtn.textContent = t("connection.testingBtn");
    connectBtn.disabled = true;
  } else {
    const isSameActive = state.selectedConnectionId && state.selectedConnectionId === state.activeConnectionId && state.status !== "disconnected";
    connectBtn.textContent = t(isSameActive ? "connection.retestBtn" : "connection.testBtn");
    connectBtn.disabled = state.disconnecting || !state.selectedConnectionId || state.connections.length === 0;
  }
  const disconnectBtn = document.getElementById("disconnectBtn");
  disconnectBtn.hidden = !(state.activeConnectionId || state.disconnecting || state.errorKey === "disconnect_unconfirmed");
  disconnectBtn.disabled = state.connecting || state.disconnecting;

  const intervalEl = document.getElementById("pollIntervalText");
  intervalEl.textContent =
    state.status === "disconnected"
      ? t("connection.pollPaused")
      : `${t("connection.pollLabel")}: ${t("connection.pollValue", { seconds: state.retryAfterSeconds })}`;

  const hintEl = document.getElementById("connectionHintText");
  hintEl.textContent =
    state.connectionsLoaded && state.connections.length === 0 ? t("connection.notConfiguredGuide") : t("connection.localHint");

  const errBanner = document.getElementById("connectionErrorBanner");
  if (state.errorKey && state.status !== "stale") {
    errBanner.hidden = false;
    errBanner.textContent = localizedError(state.errorKey);
  } else {
    errBanner.hidden = true;
    errBanner.textContent = "";
  }

  renderCountdown();
}

function renderStaleBanner() {
  const banner = document.getElementById("staleBanner");
  if (state.status === "stale" && state.jobs.length > 0 && state.lastSuccessAt) {
    const syncText = formatTimestamp(state.lastSuccessAt);
    banner.hidden = false;
    banner.textContent = state.errorKey
      ? t("states.staleBanner", { error: localizedError(state.errorKey), time: syncText })
      : t("states.staleBannerNoErr", { time: syncText });
  } else {
    banner.hidden = true;
    banner.textContent = "";
  }
}

function renderKpis() {
  const grid = document.getElementById("kpiGrid");
  const showKpi = state.status === "connected" || (state.status === "stale" && state.jobs.length > 0);
  if (!showKpi) {
    grid.hidden = true;
    grid.innerHTML = "";
    return;
  }

  let queued = 0;
  let running = 0;
  let completed = 0;
  let failed = 0;
  const jobs = scopedJobs();
  for (const job of jobs) {
    const bucket = jobBucket(job);
    if (bucket === "queued") queued += 1;
    else if (bucket === "running") running += 1;
    else if (bucket === "completed") completed += 1;
    else if (bucket === "failed") failed += 1;
  }

  const items = [
    { label: t("kpi.totalLabel"), value: jobs.length, sub: t("kpi.totalSub"), cls: "" },
    { label: t("kpi.queuedLabel"), value: queued, sub: t("kpi.queuedSub"), cls: "queued" },
    { label: t("kpi.runningLabel"), value: running, sub: t("kpi.runningSub"), cls: "accent" },
    { label: t("kpi.completedLabel"), value: completed, sub: t("kpi.completedSub"), cls: "success" },
    { label: t("kpi.failedLabel"), value: failed, sub: t("kpi.failedSub"), cls: failed ? "danger" : "" }
  ];

  grid.hidden = false;
  grid.innerHTML = "";
  for (const item of items) {
    const card = el("div", "kpi-card");
    card.appendChild(el("span", "kpi-label", item.label));
    card.appendChild(el("span", `kpi-value ${item.cls}`.trim(), String(item.value)));
    card.appendChild(el("span", "kpi-sub", item.sub));
    grid.appendChild(card);
  }
}

function renderSidebar() {
  document.querySelectorAll("[data-assoc-filter]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.assocFilter === state.assocFilter);
  });
  document.querySelectorAll("[data-state-filter]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.stateFilter === state.stateFilter);
  });

  const visible = filteredJobs();
  document.getElementById("sidebarCountBadge").textContent = t("filters.visibleCount", {
    visible: visible.length,
    total: scopedJobs().length
  });

  const list = document.getElementById("jobList");
  list.innerHTML = "";

  if (state.status === "disconnected" || (state.status === "stale" && !state.lastSuccessAt && state.jobs.length === 0)) {
    const emptyKey = !state.connectionsLoaded && state.errorKey
      ? "states.serviceUnavailableTitle"
      : state.connectionsLoaded && state.connections.length === 0
        ? "states.notConfiguredTitle"
        : "states.disconnectedTitle";
    const hint = el("div", "inline-list-empty", t(emptyKey));
    list.appendChild(hint);
    return;
  }

  if (state.jobs.length === 0) {
    list.appendChild(el("div", "inline-list-empty", t("states.emptyQueueTitle")));
    return;
  }

  if (visible.length === 0) {
    const key = state.assocFilter === "project" && !scopedJobs().length
      ? (projectList.selected ? "filters.noProjectJobs" : "projects.choose") : "filters.noMatches";
    list.appendChild(el("div", "inline-list-empty", t(key)));
    return;
  }

  for (const job of visible) {
    const btn = el("button", "job-card");
    btn.type = "button";
    btn.dataset.jobId = job.id;
    if (job.id === state.selectedJobId) btn.classList.add("selected");
    if (jobBucket(job) === "failed") btn.classList.add("has-problem");

    const top = el("div", "job-card-top");
    top.appendChild(el("span", "job-id-text mono", t("job.idPrefix", { id: job.id })));
    top.appendChild(el("span", `pill ${schedulerPillClass(job.scheduler_state)}`, schedulerLabel(job.scheduler_state)));
    btn.appendChild(top);

    const projRow = el("div", "job-project-row");
    const projText = job.project
      ? job.project.run_id
        ? t("job.projectDisplay", { label: job.project.label, run: job.project.run_id })
        : t("job.projectLabelOnly", { label: job.project.label })
      : t("job.unlinkedDetail");
    const projName = el("span", `job-project-name${job.project ? "" : " unlinked"}`, projText);
    projName.title = projText;
    projRow.appendChild(projName);
    projRow.appendChild(
      el("span", `pill ${job.project ? "pill-neutral" : "pill-warn"}`, t(job.project ? "job.linkedTag" : "job.unlinkedTag"))
    );
    btn.appendChild(projRow);

    const meta = el("div", "job-meta-row");
    const leftMeta = el("span", "mono");
    const exitPart = job.exit_code ? t("job.exitCodeValue", { code: job.exit_code }) : t("job.exitCodeLabel") + " -";
    leftMeta.textContent = `${sourceLabel(job.source)} · ${exitPart}`;
    meta.appendChild(leftMeta);

    if (hasSilentProgramFailure(job)) {
      meta.appendChild(el("span", "pill pill-danger", t("job.silentFailureBadge")));
    } else {
      meta.appendChild(el("span", `pill ${programPillClass(job.program_status)}`, programLabel(job.program_status)));
    }
    btn.appendChild(meta);

    btn.addEventListener("click", () => {
      selectJob(job.id);
    });
    list.appendChild(btn);
  }
}

function renderEmptyStateCard(title, desc, isError = false) {
  const card = el("section", `state-card${isError ? " error-state" : ""}`);
  const iconWrap = el("div", "state-icon");
  iconWrap.innerHTML = isError
    ? `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="9"></circle><line x1="12" y1="8" x2="12" y2="12"></line><line x1="12" y1="16" x2="12.01" y2="16"></line></svg>`
    : `<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="3" y="4" width="18" height="6" rx="2"></rect><rect x="3" y="14" width="18" height="6" rx="2"></rect></svg>`;
  card.appendChild(iconWrap);
  card.appendChild(el("h3", "state-title", title));
  card.appendChild(el("p", "state-desc", desc));
  return card;
}

function renderWorkspaceContent() {
  const host = document.getElementById("workspaceContent");
  host.innerHTML = "";

  if (state.status === "disconnected") {
    if (!state.connectionsLoaded && state.errorKey) {
      host.appendChild(
        renderEmptyStateCard(
          t("states.serviceUnavailableTitle"),
          t("states.serviceUnavailableDesc", { error: localizedError(state.errorKey) }),
          true
        )
      );
    } else if (state.connectionsLoaded && state.connections.length === 0) {
      host.appendChild(renderEmptyStateCard(t("states.notConfiguredTitle"), t("states.notConfiguredDesc")));
    } else {
      host.appendChild(renderEmptyStateCard(t("states.disconnectedTitle"), t("states.disconnectedDesc")));
    }
    return;
  }

  if (state.status === "stale" && !state.lastSuccessAt && state.jobs.length === 0) {
    const errMsg = localizedError(state.errorKey || "connection_unavailable");
    host.appendChild(renderEmptyStateCard(t("states.firstFailureTitle"), t("states.firstFailureDesc", { error: errMsg }), true));
    return;
  }

  if (state.status === "connected" && state.jobs.length === 0) {
    host.appendChild(
      renderEmptyStateCard(
        t("states.emptyQueueTitle"),
        t("states.emptyQueueDesc", { connection: connectionLabelById(state.activeConnectionId) })
      )
    );
    return;
  }

  const job = scopedJobs().find((j) => j.id === state.selectedJobId);
  if (!job) {
    host.appendChild(renderEmptyStateCard(t("states.noSelectionTitle"), t("states.noSelectionDesc")));
    return;
  }

  const hasDetailForJob = state.detailData?.job?.id === job.id;
  const detailJob = hasDetailForJob ? state.detailData.job : job;
  const logObj = hasDetailForJob ? state.detailData.log : null;
  const progStatus = logObj?.program_status || detailJob.program_status || "unverified";
  const logStatus = knownLogStatus(logObj?.status || (detailJob.project ? "unavailable" : "unverified"));
  const logText = typeof logObj?.text === "string" ? logObj.text : "";
  const candidate = typeof logObj?.candidate === "string" && logObj.candidate.trim() ? logObj.candidate.trim() : "";
  const reasonCode = typeof logObj?.reason_code === "string" && logObj.reason_code.trim() ? logObj.reason_code.trim() : null;
  const step = parseOptionalInt(logObj?.step);
  const maxSteps = parseOptionalInt(logObj?.max_steps);
  const convergenceEntries = orderedConvergenceEntries(logObj?.convergence);
  const hasOptMetrics = step !== null || maxSteps !== null || convergenceEntries.length > 0;

  const isConnectionFailure =
    state.detailErrorKey === "connection_unavailable" ||
    state.detailErrorKey === "request_failed" ||
    (state.status === "stale" && state.errorKey === "connection_unavailable" && logStatus !== "ok");
  const isOtherDetailError = Boolean(state.detailErrorKey) && !isConnectionFailure;
  const isCalcFailure = !isConnectionFailure && !isOtherDetailError && (progStatus === "failed" || Boolean(reasonCode));
  const isLogUnavailable =
    !state.detailLoading && !isConnectionFailure && !isOtherDetailError && !isCalcFailure && logStatus !== "ok";

  const card = el("section", "card");

  const header = el("div", "card-header");
  const titleGroup = el("div", "card-title-group");
  titleGroup.appendChild(el("h3", "card-title mono", t("job.idPrefix", { id: detailJob.id })));
  titleGroup.appendChild(el("span", "pill pill-neutral", t("detail.readonlyPill")));
  titleGroup.appendChild(el("span", `pill ${schedulerPillClass(detailJob.scheduler_state)}`, schedulerLabel(detailJob.scheduler_state)));
  if (candidate) {
    titleGroup.appendChild(el("span", "pill pill-candidate mono", t("detail.diagnosis.candidateBadge", { candidate })));
  }
  if (hasSilentProgramFailure({ ...detailJob, program_status: progStatus })) {
    titleGroup.appendChild(el("span", "pill pill-danger", t("job.silentFailureBadge")));
  }
  header.appendChild(titleGroup);

  const actions = el("div", "topbar-right");
  const refreshDetailBtn = el("button", "btn btn-sm", t("detail.refreshBtn"));
  refreshDetailBtn.type = "button";
  refreshDetailBtn.disabled = state.detailLoading;
  refreshDetailBtn.addEventListener("click", () => loadJobDetail(detailJob.id));
  actions.appendChild(refreshDetailBtn);
  header.appendChild(actions);
  card.appendChild(header);

  // Prominent Diagnosis / Connection / Log-Availability Slot (above summary tiles)
  if (state.detailLoading) {
    card.appendChild(el("div", "notice-banner info", t("detail.loading")));
  } else if (isConnectionFailure) {
    const callout = el("div", "diagnosis-callout conn-failed");
    const diagHeader = el("div", "diagnosis-header");
    const diagTitleRow = el("div", "diagnosis-title-row");
    diagTitleRow.appendChild(el("span", "pill pill-warn-solid", t("detail.diagnosis.catConnFailed")));
    diagTitleRow.appendChild(el("h4", "diagnosis-title", t("detail.diagnosis.connFailedTitle")));
    diagHeader.appendChild(diagTitleRow);
    callout.appendChild(diagHeader);

    const connDesc = state.detailErrorKey
      ? t("detail.diagnosis.connFailedDesc", { error: localizedError(state.detailErrorKey) })
      : t("detail.diagnosis.connFailedStaleDesc");
    callout.appendChild(el("p", "diagnosis-desc", connDesc));

    if (progStatus !== "unverified") {
      const cachedRow = el("div", "diagnosis-cached-note");
      cachedRow.appendChild(
        el("span", `pill ${programPillClass(progStatus)}`, t("detail.diagnosis.connFailedCachedHint", { status: programLabel(progStatus) }))
      );
      callout.appendChild(cachedRow);
    }
    card.appendChild(callout);
  } else if (isOtherDetailError) {
    card.appendChild(
      el("div", "notice-banner danger", t("detail.loadError", { error: localizedError(state.detailErrorKey) }))
    );
  } else if (isCalcFailure) {
    const callout = el("div", "diagnosis-callout calc-failed");
    const diagHeader = el("div", "diagnosis-header");
    const diagTitleRow = el("div", "diagnosis-title-row");
    diagTitleRow.appendChild(el("span", "pill pill-danger-solid", t("detail.diagnosis.catCalcFailed")));
    diagTitleRow.appendChild(el("h4", "diagnosis-title", reasonTitle(reasonCode)));
    diagHeader.appendChild(diagTitleRow);

    const metaPills = el("div", "diagnosis-meta-pills");
    if (candidate) {
      metaPills.appendChild(el("span", "pill pill-candidate mono", t("detail.diagnosis.candidateBadge", { candidate })));
    }
    const stepBadgeText = stepProgressText(step, maxSteps);
    if (stepBadgeText) {
      metaPills.appendChild(el("span", "pill pill-danger mono", stepBadgeText));
    }
    if (metaPills.childNodes.length > 0) {
      diagHeader.appendChild(metaPills);
    }
    callout.appendChild(diagHeader);
    callout.appendChild(el("p", "diagnosis-desc", reasonDescription(reasonCode)));

    if (hasOptMetrics) {
      callout.appendChild(renderOptimizationPanel(step, maxSteps, convergenceEntries, true));
    }
    card.appendChild(callout);
  } else if (isLogUnavailable) {
    const callout = el("div", "diagnosis-callout log-unavailable");
    const diagHeader = el("div", "diagnosis-header");
    const diagTitleRow = el("div", "diagnosis-title-row");
    diagTitleRow.appendChild(el("span", "pill pill-muted-solid", t("detail.diagnosis.catLogUnavailable")));
    diagTitleRow.appendChild(el("h4", "diagnosis-title", t(`detail.diagnosis.logUnavailableTitle.${logStatus}`)));
    diagHeader.appendChild(diagTitleRow);
    diagHeader.appendChild(
      el(
        "span",
        `pill ${logStatus === "unverified" ? "pill-warn" : "pill-neutral"}`,
        `${t("detail.logStatusLabel")}: ${t(`detail.logStatus.${logStatus}`)}`
      )
    );
    callout.appendChild(diagHeader);
    callout.appendChild(el("p", "diagnosis-desc", t(`detail.diagnosis.logUnavailableDesc.${logStatus}`)));

    if (FAILED_STATES.has(normalizeStateCode(detailJob.scheduler_state))) {
      callout.appendChild(
        el(
          "p",
          "diagnosis-caution",
          t("detail.diagnosis.logUnavailableFailedExitCaution", {
            state: `${schedulerLabel(detailJob.scheduler_state)} (${normalizeStateCode(detailJob.scheduler_state)})`
          })
        )
      );
    }
    card.appendChild(callout);
  } else if (hasOptMetrics) {
    const callout = el("div", "diagnosis-callout opt-neutral");
    callout.appendChild(renderOptimizationPanel(step, maxSteps, convergenceEntries, false));
    card.appendChild(callout);
  }

  const grid = el("div", "detail-summary-grid");

  // 1. Scheduler state & exit code
  const tileSched = el("div", "detail-tile");
  tileSched.appendChild(el("span", "detail-tile-label", t("detail.sectionScheduler")));
  const schedVal = el("div", "detail-tile-value");
  schedVal.appendChild(el("span", `pill ${schedulerPillClass(detailJob.scheduler_state)}`, schedulerLabel(detailJob.scheduler_state)));
  schedVal.appendChild(el("span", "mono", detailJob.scheduler_state || "UNKNOWN"));
  tileSched.appendChild(schedVal);
  tileSched.appendChild(
    el(
      "div",
      "detail-tile-sub mono",
      `${t("job.exitCodeLabel")}: ${detailJob.exit_code ? detailJob.exit_code : t("job.exitCodeEmpty")}`
    )
  );
  grid.appendChild(tileSched);

  // 2. Program termination
  const tileProg = el("div", `detail-tile${progStatus === "failed" ? " alert" : ""}`);
  tileProg.appendChild(el("span", "detail-tile-label", t("detail.sectionProgram")));
  const progVal = el("div", "detail-tile-value");
  progVal.appendChild(el("span", `pill ${programPillClass(progStatus)}`, programLabel(progStatus)));
  tileProg.appendChild(progVal);
  tileProg.appendChild(
    el("div", "detail-tile-sub", reasonCode ? reasonTitle(reasonCode) : t(`detail.programDesc.${progStatus}`))
  );
  grid.appendChild(tileProg);

  // 3. Project association & source
  const tileProj = el("div", "detail-tile");
  tileProj.appendChild(el("span", "detail-tile-label", t("detail.sectionProject")));
  const projVal = el("div", "detail-tile-value");
  projVal.appendChild(
    el("span", `pill ${detailJob.project ? "pill-neutral" : "pill-warn"}`, t(detailJob.project ? "job.linkedTag" : "job.unlinkedTag"))
  );
  if (detailJob.project) {
    const name = detailJob.project.run_id
      ? t("job.projectDisplay", { label: detailJob.project.label, run: detailJob.project.run_id })
      : t("job.projectLabelOnly", { label: detailJob.project.label });
    projVal.appendChild(el("span", "", name));
  }
  tileProj.appendChild(projVal);
  const projMetaParts = [
    `${t("job.sourceLabel")}: ${sourceLabel(detailJob.source)}`,
    `${t("detail.metaConnection")}: ${connectionLabelById(state.activeConnectionId)}`
  ];
  if (candidate) {
    projMetaParts.unshift(`${t("detail.diagnosis.candidateLabel")}: ${candidate}`);
  }
  tileProj.appendChild(el("div", "detail-tile-sub", projMetaParts.join(" · ")));
  grid.appendChild(tileProj);

  card.appendChild(grid);

  // Raw diagnostic evidence (default collapsed when available; calm notice if failed job has unavailable log)
  if (!state.detailLoading && !isConnectionFailure && !isOtherDetailError) {
    if (logStatus === "ok") {
      card.appendChild(renderRawEvidenceDetails(logStatus, logText));
    } else if (isCalcFailure) {
      const logBar = el("div", "log-header-bar");
      const logTitleGroup = el("div", "card-title-group");
      logTitleGroup.appendChild(el("strong", "", t("detail.sectionLog")));
      logTitleGroup.appendChild(
        el(
          "span",
          `pill ${logStatus === "unverified" ? "pill-warn" : "pill-neutral"}`,
          `${t("detail.logStatusLabel")}: ${t(`detail.logStatus.${logStatus}`)}`
        )
      );
      logBar.appendChild(logTitleGroup);
      card.appendChild(logBar);
      card.appendChild(el("div", `notice-banner ${logStatus === "unverified" ? "warn" : "neutral"}`, t(`detail.logNotice.${logStatus}`)));
    }
  }

  host.appendChild(card);
}

const projectList = {
  items: [], selected: null, records: null, loading: true, importing: false, feedback: null, revision: 0
};

function renderProjects() {
  const panel = document.getElementById("projectsPanel");
  if (!panel) return;
  const select = document.getElementById("projectSelect");
  select.replaceChildren(new Option(t("projects.select"), ""));
  for (const item of projectList.items) select.add(new Option(item.label, item.id));
  select.value = projectList.selected || "";
  select.disabled = projectList.items.length === 0;
  const button = document.getElementById("projectImport");
  button.disabled = projectList.importing;
  button.textContent = t(projectList.importing ? "projects.picking" : "projects.open");
  const feedback = document.getElementById("projectFeedback");
  feedback.textContent = projectList.feedback ? t("projects." + projectList.feedback) : "";
  const body = document.getElementById("projectRecords");
  body.replaceChildren();
  if (projectList.loading || !projectList.records) {
    body.append(el("p", "project-hint", t(projectList.loading ? "projects.loading" :
      projectList.items.length ? "projects.choose" : "projects.empty")));
    return;
  }
  body.append(el("p", "project-hint", t("projects.local", { count: projectList.records.runs.length })));
  if (!projectList.records.runs.length) {
    body.append(el("p", "project-hint", t("projects.noRuns")));
    return;
  }
  const scroller = el("div", "project-record-scroll");
  const table = el("table", "project-record-table");
  const header = table.createTHead().insertRow();
  for (const field of ["run", "tool", "job", "savedState"]) {
    const th = el("th", "", t("projects." + field));
    th.scope = "col";
    header.append(th);
  }
  const rows = table.createTBody();
  for (const run of projectList.records.runs) {
    const row = rows.insertRow();
    const saved = run.slurm_state_code === "NOT_SUBMITTED" ? t("projects.notSubmitted") : schedulerLabel(run.slurm_state_code);
    for (const value of [run.run_id, run.software, run.job_id || "—", saved]) row.append(el("td", "", value));
  }
  scroller.append(table);
  body.append(scroller);
}

async function selectProject(id) {
  const revision = ++projectList.revision;
  projectList.selected = id || null;
  projectList.records = null;
  projectList.loading = Boolean(id);
  state.assocFilter = "project";
  state.selectedJobId = null;
  state.detailData = null;
  state.detailErrorKey = null;
  renderAll();
  if (!id) return;
  try {
    const result = await apiGet("./api/project?id=" + encodeURIComponent(id));
    if (revision === projectList.revision) projectList.records = result;
  } catch {
    if (revision === projectList.revision) projectList.feedback = "readError";
  } finally {
    if (revision === projectList.revision) {
      projectList.loading = false;
      renderProjects();
    }
  }
}

async function loadProjects(preferred = null) {
  try {
    const response = await apiGet("./api/projects");
    projectList.items = response.projects;
    await selectProject(preferred || projectList.selected || projectList.items[0]?.id);
  } catch {
    projectList.loading = false;
    projectList.feedback = "readError";
    renderProjects();
  }
}

async function importProject() {
  projectList.importing = true;
  projectList.feedback = null;
  renderProjects();
  try {
    const result = await apiPost("./api/projects/pick", {});
    projectList.feedback = result.status;
    if (result.project_id) await loadProjects(result.project_id);
    if (result.status === "added") {
      const connections = await apiGet("./api/connections");
      state.connections = connections.connections;
      // New projects may add choices. Keep the active connection and existing selection.
      renderTopbarAndConnection();
    }
  } catch {
    projectList.feedback = "unavailable";
  } finally {
    projectList.importing = false;
    renderProjects();
  }
}

function renderAll() {
  renderProjects();
  renderTopbarAndConnection();
  renderStaleBanner();
  renderKpis();
  renderSidebar();
  renderWorkspaceContent();
}

async function loadJobDetail(jobId) {
  if (!jobId) return;
  const seq = ++state.detailSeq;
  const epoch = state.connectionEpoch;
  state.detailLoading = true;
  state.detailErrorKey = null;
  renderWorkspaceContent();

  try {
    const detail = await apiGet(`./api/job?id=${encodeURIComponent(jobId)}`);
    if (epoch !== state.connectionEpoch || seq !== state.detailSeq || state.selectedJobId !== jobId) return;
    state.detailData = detail;
    state.detailLoading = false;
    state.detailErrorKey = null;
    let listUpdated = false;
    if (detail?.job?.id && detail.job.program_status) {
      const existing = state.jobs.find((item) => item.id === detail.job.id);
      if (existing && existing.program_status !== detail.job.program_status) {
        existing.program_status = detail.job.program_status;
        listUpdated = true;
      }
    }
    if (listUpdated) {
      renderKpis();
      renderSidebar();
    }
  } catch (err) {
    if (epoch !== state.connectionEpoch || seq !== state.detailSeq || state.selectedJobId !== jobId) return;
    state.detailLoading = false;
    state.detailErrorKey = err.errorKey || "request_failed";
  }
  renderWorkspaceContent();
}

function selectJob(jobId) {
  state.selectedJobId = jobId;
  state.detailData = null;
  state.detailErrorKey = null;
  renderSidebar();
  loadJobDetail(jobId);
}

async function pollJobs(forceDetailRefresh = false) {
  if (state.pollingInFlight) return;
  if (!state.activeConnectionId || state.disconnecting) return;
  const epoch = state.connectionEpoch;
  state.pollingInFlight = true;
  renderTopbarAndConnection();

  try {
    const snapshot = await apiGet("./api/jobs");
    if (epoch !== state.connectionEpoch) return;
    applyJobsSnapshot(snapshot, state.selectedConnectionId || state.activeConnectionId);
    renderAll();
    if (state.selectedJobId && (forceDetailRefresh || state.detailData?.job?.id !== state.selectedJobId)) {
      await loadJobDetail(state.selectedJobId);
    }
  } catch (err) {
    if (epoch !== state.connectionEpoch) return;
    const hasCache = Boolean(state.lastSuccessAt && state.jobs.length > 0);
    state.status = "stale";
    state.errorKey = err.errorKey || "connection_unavailable";
    if (!hasCache) {
      state.jobs = [];
    }
    scheduleNextPoll();
    renderAll();
  } finally {
    state.pollingInFlight = false;
    renderTopbarAndConnection();
  }
}

async function connectSelected() {
  const connId = state.selectedConnectionId;
  if (!connId || state.connecting || state.disconnecting) return;
  state.connecting = true;
  state.errorKey = null;
  renderTopbarAndConnection();

  try {
    const response = await apiPost("./api/connect", { id: connId });
    if (response && ("jobs" in response || "status" in response)) {
      applyJobsSnapshot(response, connId);
      renderAll();
      if (state.selectedJobId) {
        await loadJobDetail(state.selectedJobId);
      }
    } else {
      await pollJobs(true);
    }
  } catch (err) {
    state.errorKey = err.errorKey || "connection_unavailable";
    state.status = "stale";
    if (!state.lastSuccessAt) {
      state.jobs = [];
    }
    scheduleNextPoll();
    renderAll();
  } finally {
    state.connecting = false;
    renderTopbarAndConnection();
  }
}

async function disconnectCurrent() {
  if (state.connecting || state.disconnecting) return;
  state.disconnecting = true;
  state.connectionEpoch++;
  state.detailSeq++;
  state.detailLoading = false;
  applyJobsSnapshot({ status: "disconnected", connection_id: null });
  renderAll();
  try {
    await apiPost("./api/disconnect", {});
  } catch {
    state.errorKey = "disconnect_unconfirmed";
  } finally {
    state.disconnecting = false;
    renderAll();
  }
}

async function loadConnectionsAndSync() {
  stopPolling();
  state.errorKey = null;
  try {
    const data = await apiGet("./api/connections");
    state.connectionsLoaded = true;
    state.connections = Array.isArray(data?.connections) ? data.connections : [];
    state.selectedConnectionId = data?.selected || null;
    state.activeConnectionId = data?.active || null;

    if (!state.connections.length && !state.selectedConnectionId) {
      state.status = "disconnected";
      state.jobs = [];
      state.lastSuccessAt = null;
      state.selectedJobId = null;
      state.detailData = null;
      renderAll();
      return;
    }

    if (state.activeConnectionId) {
      await pollJobs(true);
    } else {
      state.status = "disconnected";
      state.jobs = [];
      state.lastSuccessAt = null;
      state.selectedJobId = null;
      state.detailData = null;
      renderAll();
    }
  } catch (err) {
    state.connectionsLoaded = false;
    state.connections = [];
    state.selectedConnectionId = null;
    state.activeConnectionId = null;
    state.status = "disconnected";
    state.errorKey = err.errorKey || "request_failed";
    state.jobs = [];
    state.lastSuccessAt = null;
    state.selectedJobId = null;
    state.detailData = null;
    renderAll();
  }
}

function wireEvents() {
  document.getElementById("projectImport")?.addEventListener("click", importProject);
  document.getElementById("projectSelect")?.addEventListener("change", (e) => {
    projectList.feedback = null;
    selectProject(e.target.value);
  });
  document.getElementById("connectionSelect").addEventListener("change", (e) => {
    state.selectedConnectionId = e.target.value || null;
    renderTopbarAndConnection();
  });

  document.getElementById("connectBtn").addEventListener("click", () => {
    connectSelected();
  });
  document.getElementById("disconnectBtn").addEventListener("click", disconnectCurrent);

  document.getElementById("topbarRefreshBtn").addEventListener("click", () => {
    pollJobs(true);
  });

  document.getElementById("langToggleBtn").addEventListener("click", async () => {
    const nextLang = state.lang === "zh-CN" ? "en" : "zh-CN";
    try {
      await loadLocale(nextLang);
      renderAll();
    } catch {
      // Retain existing locale if switching fails.
    }
  });

  document.querySelectorAll("[data-assoc-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.assocFilter = btn.dataset.assocFilter;
      if (!scopedJobs().some((job) => job.id === state.selectedJobId)) {
        state.selectedJobId = null;
        state.detailData = null;
      }
      renderAll();
    });
  });

  document.querySelectorAll("[data-state-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.stateFilter = btn.dataset.stateFilter;
      renderSidebar();
    });
  });

  document.getElementById("jobSearchInput").addEventListener("input", (e) => {
    state.search = e.target.value;
    renderSidebar();
  });

  window.addEventListener("workbench:reload", () => {
    state.lastSuccessAt = null;
    state.jobs = [];
    state.selectedJobId = null;
    state.detailData = null;
    state.detailErrorKey = null;
    loadConnectionsAndSync();
  });

  if (state.countdownTimer) window.clearInterval(state.countdownTimer);
  state.countdownTimer = window.setInterval(renderCountdown, 1000);
}

async function boot() {
  wireEvents();
  try {
    await loadLocale(initialLanguage());
  } catch {
    // Allow boot even if locale fetch fails unexpectedly.
  }
  await Promise.all([loadConnectionsAndSync(), document.getElementById("projectsPanel") ? loadProjects() : null]);
}

boot();
