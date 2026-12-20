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

const SOFTWARE_LABELS = {
  crest: "CREST",
  gaussian: "Gaussian",
  orca: "ORCA"
};

const VALID_BATCH_RECEIPT_STATES = new Set([
  "accepted",
  "unconfirmed",
  "not_submitted",
  "no_receipt",
  "not_attempted"
]);

const VALID_LOOKUP_RECEIPT_STATES = new Set([
  "accepted",
  "unconfirmed",
  "not_submitted",
  "no_receipt"
]);

const state = {
  lang: "zh-CN",
  locale: {},
  connections: [],
  connectionsLoaded: false,
  selectedConnectionId: null,
  activeConnectionId: null,
  connectionEpoch: 0,
  status: "disconnected",
  lastSuccessAt: null,
  retryAfterSeconds: 30,
  nextPollAt: null,
  errorKey: null,
  jobs: [],
  batches: [],
  assocFilter: "project",
  stateFilter: "all",
  search: "",
  selectedJobId: null,
  detailLoading: false,
  detailErrorKey: null,
  detailData: null,
  detailSeq: 0,
  detailFoldState: {},
  viewMode: "workspace",
  savedWorkspaceState: null,
  savedApprovalScrollTop: 0,
  popoverOpen: false,
  overviewHistoryOpen: false,
  connecting: false,
  disconnecting: false,
  pollingInFlight: false,
  refreshingAll: false,
  pollTimer: null,
  countdownTimer: null,
  copiedTimer: null,
  feedbackTimer: null
};

const projectList = {
  items: [],
  selected: null,
  records: null,
  loading: true,
  importing: false,
  feedback: null,
  revision: 0
};

const approvalState = {
  projectId: null,
  loading: false,
  errorKey: null,
  data: null,
  activeTab: "pending",
  busyKey: null,
  lastResult: null,
  lastBatchResult: null,
  reviewSession: null,
  batchReviewSession: null,
  returnDraft: null,
  selectedByGroup: {},
  selectionSeq: 0,
  groupFoldState: {},
  builderOpen: false,
  advancedPolicyOpen: false,
  simpleCoordGroupId: null,
  ruleFoldState: {}
};

/* =========================
   Core Utilities & i18n
   ========================= */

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

function createChevronSvg() {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("class", "disclosure-chevron");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "2.2");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  const poly = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
  poly.setAttribute("points", "9 18 15 12 9 6");
  svg.appendChild(poly);
  return svg;
}

function createBackArrowSvg() {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("width", "13");
  svg.setAttribute("height", "13");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("fill", "none");
  svg.setAttribute("stroke", "currentColor");
  svg.setAttribute("stroke-width", "2.2");
  svg.setAttribute("stroke-linecap", "round");
  svg.setAttribute("stroke-linejoin", "round");
  svg.setAttribute("aria-hidden", "true");
  const line = document.createElementNS("http://www.w3.org/2000/svg", "line");
  line.setAttribute("x1", "19");
  line.setAttribute("y1", "12");
  line.setAttribute("x2", "5");
  line.setAttribute("y2", "12");
  const poly = document.createElementNS("http://www.w3.org/2000/svg", "polyline");
  poly.setAttribute("points", "12 19 5 12 12 5");
  svg.append(line, poly);
  return svg;
}

function showToast(message, isError = false) {
  const host = document.getElementById("toastHost");
  if (!host || !message) return;
  const item = el("div", `toast-item${isError ? " error" : ""}`, message);
  host.appendChild(item);
  window.setTimeout(() => {
    item.remove();
  }, isError ? 3600 : 2200);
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
  let parseFailed = false;
  try {
    data = await response.json();
  } catch {
    parseFailed = true;
    data = null;
  }
  if (!response.ok) {
    const errKey = data && typeof data === "object" && !Array.isArray(data) ? data.error_key : null;
    throw new ApiError(response.status, errKey || "request_failed", data);
  }
  if (parseFailed || !data || typeof data !== "object" || Array.isArray(data)) {
    throw new ApiError(response.status, "request_failed", null);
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
  let parseFailed = false;
  try {
    data = await response.json();
  } catch {
    parseFailed = true;
    data = null;
  }
  if (!response.ok) {
    const errKey = data && typeof data === "object" && !Array.isArray(data) ? data.error_key : null;
    throw new ApiError(response.status, errKey || "request_failed", data);
  }
  if (parseFailed || !data || typeof data !== "object" || Array.isArray(data)) {
    throw new ApiError(response.status, "request_failed", null);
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

function applyStaticI18n() {
  document.title = t("app.title");
  document.querySelectorAll("[data-i18n]").forEach((node) => {
    node.textContent = t(node.dataset.i18n);
  });
  document.querySelectorAll("[data-i18n-placeholder]").forEach((node) => {
    node.placeholder = t(node.dataset.i18nPlaceholder);
  });
  document.querySelectorAll("[data-i18n-title]").forEach((node) => {
    node.title = t(node.dataset.i18nTitle);
  });
  const langBtn = document.getElementById("langToggleBtn");
  if (langBtn) {
    langBtn.setAttribute("aria-label", t("app.langSwitchLabel"));
    langBtn.title = t("app.langSwitchLabel");
  }
  const langText = document.getElementById("langToggleText");
  if (langText) {
    langText.textContent = t("app.langSwitchBtn");
  }
}

async function loadLocale(lang) {
  const safeLang = lang === "en" ? "en" : "zh-CN";
  const locale = await apiGet(`./locales/${safeLang}.json`);
  state.lang = safeLang;
  state.locale = locale;
  document.documentElement.lang = safeLang;
  try {
    window.localStorage.setItem("hpc_desktop_lang", safeLang);
  } catch {
    // Ignore storage unavailability.
  }
  applyStaticI18n();
}

/* =========================
   Formatting & Status Helpers
   ========================= */

function softwareDisplay(sw) {
  if (!sw) return "";
  const raw = String(sw).trim();
  const key = raw.toLowerCase();
  return SOFTWARE_LABELS[key] || raw;
}

function normalizeStateCode(code) {
  const raw = String(code || "UNKNOWN").trim().toUpperCase();
  return raw.split("+", 1)[0].split(" ", 1)[0] || "UNKNOWN";
}

function primaryJobStatus(job) {
  if (!job) return "unknown";
  if (job.status && t(`job.status.${job.status}`) !== `job.status.${job.status}`) {
    return job.status;
  }
  const code = normalizeStateCode(job.scheduler_state);
  if (job.program_status === "failed") return "program_failed";
  if (QUEUED_STATES.has(code)) return "queued";
  if (RUNNING_STATES.has(code)) return "running";
  if (code === "CANCELLED") return "cancelled";
  if (COMPLETED_STATES.has(code)) {
    return job.program_status === "succeeded" ? "succeeded" : "completed_unverified";
  }
  if (FAILED_STATES.has(code)) return "scheduler_failed";
  return "unknown";
}

function jobBucket(job) {
  const st = primaryJobStatus(job);
  if (st === "queued") return "queued";
  if (st === "running") return "running";
  if (st === "succeeded" || st === "completed_unverified") return "completed";
  if (st === "program_failed" || st === "scheduler_failed" || st === "cancelled") return "failed";
  return "unknown";
}

function statusInlineClass(statusCode) {
  if (statusCode === "running") return "st-running";
  if (statusCode === "queued") return "st-queued";
  if (statusCode === "succeeded" || statusCode === "completed_unverified") return "st-succeeded";
  if (statusCode === "program_failed" || statusCode === "scheduler_failed") return "st-failed";
  return "st-muted";
}

function statusPillClass(statusCode) {
  if (statusCode === "running") return "pill-accent";
  if (statusCode === "queued") return "pill-queued";
  if (statusCode === "succeeded" || statusCode === "completed_unverified") return "pill-success";
  if (statusCode === "program_failed" || statusCode === "scheduler_failed") return "pill-danger";
  return "pill-neutral";
}

function schedulerLabel(code) {
  const norm = normalizeStateCode(code);
  const key = `job.scheduler.${norm}`;
  const translated = t(key);
  return translated === key ? norm : translated;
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

function workflowLabel(code) {
  const key = `approval.workflow.${code || "DRAFT"}`;
  const translated = t(key);
  return translated === key ? String(code || "") : translated;
}

function workflowPillClass(code) {
  if (code === "QUEUED" || code === "RUNNING") return "pill-accent";
  if (code === "COMPLETED" || code === "ARCHIVED") return "pill-success";
  if (code === "SUBMIT_UNKNOWN" || code === "SUBMITTING" || code === "NEEDS_INPUT" || code === "PENDING_REVIEW" || code === "CANCEL_REQUESTED") {
    return "pill-warn";
  }
  if (code === "SUBMIT_FAILED" || code === "FAILED" || code === "PARTIAL_FAIL" || code === "REVISION_REQ" || code === "TIMEOUT" || code === "OUT_OF_MEMORY" || code === "NODE_FAIL") {
    return "pill-danger";
  }
  return "pill-neutral";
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

function formatShortTime(isoString) {
  if (!isoString) return "";
  const ms = Date.parse(isoString);
  if (Number.isNaN(ms)) return String(isoString);
  try {
    return new Intl.DateTimeFormat(state.lang, {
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

function connectionLabel(connection) {
  if (!connection) return "";
  return connection.id === "simulation" ? t("connection.simulationLabel") : connection.label;
}

function connectionLabelById(id) {
  const found = state.connections.find((c) => c.id === id);
  return found ? connectionLabel(found) : id || "";
}

function isSimulationMode() {
  return approvalState.data?.mode === "simulation" || state.connections.some((c) => c.id === "simulation");
}

function simulationText(value) {
  if (value === null || value === undefined) return "";
  const str = String(value);
  if (!isSimulationMode()) return str;
  const translations = state.locale.simulationText || {};
  return Object.prototype.hasOwnProperty.call(translations, str) ? translations[str] : str;
}

function approvalMessage(response) {
  const message = response?.reason;
  if (!message) return localizedError(response?.error_key || "request_failed");
  if (state.lang !== "en" || !/\p{Script=Han}/u.test(message)) return message;
  const messages = state.locale.approvalMessages || {};
  if (Object.prototype.hasOwnProperty.call(messages, message)) return messages[message];
  for (const [prefix, translation] of Object.entries(messages)) {
    if (prefix.endsWith("。") && message.startsWith(prefix)) return translation;
    if (prefix.endsWith("：") && message.startsWith(prefix)) {
      return translation.replace("{value}", message.slice(prefix.length));
    }
  }
  return t(response?.status === "manual_review" ? "approval.result.reviewFallback" : "approval.result.errorFallback");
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

function policyEffectiveStatus(policy) {
  if (!policy || !policy.status) return "disabled";
  if (policy.status === "enabled" && policy.remaining_submissions === 0) return "exhausted";
  if ((policy.status === "enabled" || policy.status === "paused") && policy.expires_at) {
    const exp = Date.parse(policy.expires_at);
    if (!Number.isNaN(exp) && exp <= Date.now()) return "expired";
  }
  return policy.status;
}

function policyPillClass(status) {
  if (status === "enabled") return "pill-success";
  if (status === "paused" || status === "expired") return "pill-warn";
  if (status === "exhausted") return "pill-danger";
  return "pill-neutral";
}

function scienceFieldLabel(labelKey, fallbackField) {
  if (labelKey) {
    const translated = t(labelKey);
    if (translated !== labelKey) return translated;
  }
  return String(fallbackField || "");
}

function formatScopeText(scope) {
  if (!scope) return t("approval.diff.unauthorized");
  if (scope.kind === "range") {
    return t("approval.diff.range", { min: scope.min, max: scope.max });
  }
  if (scope.kind === "choices" && Array.isArray(scope.values)) {
    return t("approval.diff.choices", { values: scope.values.join(", ") });
  }
  return t("approval.diff.unauthorized");
}

function oneLineValue(val) {
  return String(val ?? "").replace(/\r?\n[ \t]*/g, " ");
}

function parseCsvChoices(raw) {
  return String(raw || "")
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);
}

function jobDisplayTitle(job) {
  const sw = softwareDisplay(job.software);
  const stepTitle = job.step_title ? simulationText(job.step_title) : "";
  const runId = job.project?.run_id && job.project.run_id !== job.id ? job.project.run_id : "";
  const taskLabel = job.task_label && job.task_label !== job.id ? job.task_label : "";

  let base = "";
  if (stepTitle) {
    base = stepTitle;
  } else if (sw && runId) {
    base = `${sw} · ${runId}`;
  } else if (runId) {
    base = runId;
  } else if (taskLabel) {
    base = taskLabel;
  } else if (sw) {
    base = `${sw} · #${job.id}`;
  } else {
    base = t("job.idPrefix", { id: job.id });
  }

  if (job.candidate && !base.includes(job.candidate)) {
    return `${base} · ${job.candidate}`;
  }
  return base;
}

function jobSubLeftText(job, titleText) {
  const parts = [];
  const sw = softwareDisplay(job.software);
  const runId = job.project?.run_id && job.project.run_id !== job.id ? job.project.run_id : "";

  if (state.assocFilter === "all") {
    if (job.project?.label) {
      parts.push(simulationText(job.project.label));
    } else {
      parts.push(t("job.unlinkedTag"));
    }
  }
  if (sw && !titleText.includes(sw)) {
    parts.push(sw);
  }
  if (runId && !titleText.includes(runId)) {
    parts.push(runId);
  }
  if (!parts.length && job.project?.label) {
    parts.push(simulationText(job.project.label));
  }
  if (!parts.length) {
    parts.push(t("job.unlinkedTag"));
  }
  return parts.join(" · ");
}

function scopedJobs() {
  if (state.assocFilter === "all") return state.jobs;
  return state.jobs.filter((job) => projectList.selected && job.project?.id === projectList.selected);
}

function filteredJobs() {
  const q = state.search.trim().toLowerCase();
  return scopedJobs().filter((job) => {
    if (state.stateFilter !== "all" && jobBucket(job) !== state.stateFilter) return false;
    if (!q) return true;
    const st = primaryJobStatus(job);
    const haystack = [
      job.id,
      jobDisplayTitle(job),
      job.step_title,
      simulationText(job.step_title || ""),
      job.software,
      softwareDisplay(job.software),
      job.candidate,
      job.task_label,
      job.scheduler_state,
      schedulerLabel(job.scheduler_state),
      t(`job.status.${st}`),
      job.project?.label,
      simulationText(job.project?.label || ""),
      job.project?.run_id
    ]
      .filter(Boolean)
      .join(" ")
      .toLowerCase();
    return haystack.includes(q);
  });
}

/* =========================
   Topbar & Connection Popover
   ========================= */

function setPopoverOpen(open) {
  state.popoverOpen = Boolean(open);
  const pop = document.getElementById("connectionPopover");
  const pill = document.getElementById("topbarStatusPill");
  if (pop) pop.hidden = !state.popoverOpen;
  if (pill) pill.setAttribute("aria-expanded", state.popoverOpen ? "true" : "false");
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

function activeProjectPendingCount() {
  if (
    approvalState.projectId === projectList.selected &&
    approvalState.data?.status === "ok" &&
    Array.isArray(approvalState.data.pending)
  ) {
    return approvalState.data.pending.length;
  }
  const item = projectList.items.find((i) => i.id === projectList.selected);
  if (item && Number.isInteger(item.pending_count) && item.pending_count >= 0) {
    return item.pending_count;
  }
  return 0;
}

function formatResourceSummary(res) {
  if (!res || typeof res !== "object") return t("approval.batch.resourceUnknown");
  const parts = [];
  if (res.partition) parts.push(String(res.partition));
  if (Number.isInteger(res.cpus_per_task)) parts.push(`${res.cpus_per_task} CPU`);
  if (res.memory) parts.push(String(res.memory));
  if (res.time) parts.push(String(res.time));
  if (res.array) parts.push(`array=${res.array}`);
  return parts.length ? parts.join(" · ") : t("approval.batch.resourceUnknown");
}

function batchFieldLabel(fieldName) {
  if (!fieldName) return "";
  const directKey = `approval.batch.fields.${fieldName}`;
  const direct = t(directKey);
  if (direct !== directKey) return direct;
  return String(fieldName);
}

function failureSummaryLabel(reasonKey) {
  if (!reasonKey) return "";
  const raw = String(reasonKey);
  if (raw === "failure.scf") return t("overview.failureReason.scf");
  if (raw === "failure.input_verification") return t("overview.failureReason.input_verification");
  if (raw === "failure.program_exit") return t("overview.failureReason.program_exit");
  if (raw.startsWith("failure.scheduler.")) {
    return schedulerLabel(raw.slice("failure.scheduler.".length));
  }
  return raw;
}

function batchItemsKey(items) {
  return JSON.stringify((items || []).map((i) => [i.run_id, i.revision, i.hash]));
}

function isNonEmptyString(val) {
  return typeof val === "string" && val.trim().length > 0;
}

function isApprovalActionLocked() {
  return Boolean(
    approvalState.busyKey ||
    approvalState.batchReviewSession?.submitting ||
    approvalState.batchReviewSession?.coordSubmitting ||
    approvalState.reviewSession?.submitting ||
    approvalState.returnDraft?.submitting
  );
}

function acquireApprovalLock(lockKey) {
  if (isApprovalActionLocked()) return false;
  approvalState.busyKey = lockKey;
  return true;
}

function releaseApprovalLock(lockKey) {
  if (approvalState.busyKey === lockKey) {
    approvalState.busyKey = null;
  }
}

function isBatchReviewCurrent(ctx, apData = approvalState.data) {
  if (!ctx) return false;
  if (projectList.selected !== ctx.projectId) return false;
  if (ctx.projectRevision !== undefined && projectList.revision !== ctx.projectRevision) return false;
  if (ctx.connEpoch !== undefined && state.connectionEpoch !== ctx.connEpoch) return false;
  if (ctx.activeConnId !== undefined && state.activeConnectionId !== ctx.activeConnId) return false;
  if (ctx.selectionSeq !== undefined && approvalState.selectionSeq !== ctx.selectionSeq) return false;

  const expectedItems = Array.isArray(ctx.items) ? ctx.items : [];
  if (!expectedItems.length) return false;

  if (ctx.bindGroupSelection) {
    const currentSelected = approvalState.selectedByGroup[ctx.groupId];
    if (!Array.isArray(currentSelected) || currentSelected.length !== expectedItems.length) return false;
    for (let i = 0; i < expectedItems.length; i++) {
      if (currentSelected[i] !== expectedItems[i].run_id) return false;
    }
  }

  if (ctx.reviewRes) {
    const expectedConn = ctx.reviewRes.connection?.id ?? ctx.reviewRes.approval?.connection_id ?? null;
    const currentConn = apData?.connection?.id ?? null;
    if (expectedConn !== currentConn) return false;
    if (ctx.reviewRes.group_id && ctx.reviewRes.group_id !== ctx.groupId) return false;
    const approvalItems = ctx.reviewRes.approval?.items;
    if (!Array.isArray(approvalItems) || batchItemsKey(approvalItems) !== ctx.itemsKey) return false;
  }

  const groups = Array.isArray(apData?.groups) ? apData.groups : [];
  const pending = Array.isArray(apData?.pending) ? apData.pending : [];
  if (!groups.some((g) => g.group_id === ctx.groupId)) return false;
  const byRunId = new Map(pending.map((p) => [p.run_id, p]));
  for (const item of expectedItems) {
    const cur = byRunId.get(item.run_id);
    if (!cur || cur.current_rev !== item.revision || cur.review_hash !== item.hash || cur.group_id !== ctx.groupId) {
      return false;
    }
  }
  return true;
}

function isSingleReviewCurrent(sess, apData = approvalState.data) {
  if (!sess) return false;
  if (projectList.selected !== sess.projectId) return false;
  if (sess.projectRevision !== undefined && projectList.revision !== sess.projectRevision) return false;
  if (sess.connEpoch !== undefined && state.connectionEpoch !== sess.connEpoch) return false;
  if (sess.activeConnId !== undefined && state.activeConnectionId !== sess.activeConnId) return false;
  const expectedConn = sess.reviewRes?.connection?.id ?? null;
  const currentConn = apData?.connection?.id ?? null;
  if (expectedConn !== currentConn) return false;
  const pending = Array.isArray(apData?.pending) ? apData.pending : [];
  const cur = pending.find((p) => p.run_id === sess.reviewRes?.run_id);
  if (cur && (cur.current_rev !== sess.reviewRes.revision || cur.review_hash !== sess.reviewRes.hash)) {
    return false;
  }
  return true;
}

function validateBatchApproveResponse(res, expectedItems) {
  if (!res || typeof res !== "object" || Array.isArray(res) || !isNonEmptyString(res.status)) {
    return { kind: "unknown" };
  }
  if (res.status === "ok" || res.status === "stopped") {
    if (!Array.isArray(res.results) || res.results.length !== expectedItems.length) {
      return { kind: "unknown" };
    }
    const normalized = [];
    for (let i = 0; i < expectedItems.length; i++) {
      const r = res.results[i];
      const exp = expectedItems[i];
      if (!r || typeof r !== "object" || Array.isArray(r)) return { kind: "unknown" };
      if (r.run_id !== exp.run_id || r.revision !== exp.revision) return { kind: "unknown" };
      if (r.hash !== undefined && r.hash !== exp.hash) return { kind: "unknown" };
      if (!VALID_BATCH_RECEIPT_STATES.has(r.receipt_state)) return { kind: "unknown" };
      if (r.receipt_state === "accepted" && !isNonEmptyString(r.job_id)) return { kind: "unknown" };
      if (res.status === "ok" && (r.receipt_state !== "accepted" || !isNonEmptyString(r.job_id))) {
        return { kind: "unknown" };
      }
      normalized.push({ ...r, hash: exp.hash });
    }
    return { kind: "results", results: normalized };
  }
  if (
    (res.status === "offline" || res.status === "rejected" || res.status === "unavailable") &&
    (isNonEmptyString(res.error_key) || isNonEmptyString(res.reason))
  ) {
    return { kind: "preflight_error" };
  }
  return { kind: "unknown" };
}

function validateSingleSubmitResponse(res, expectedRunId, expectedRevision, expectedHash, allowManualReview = false) {
  if (!res || typeof res !== "object" || Array.isArray(res) || !isNonEmptyString(res.status)) {
    return { kind: "unknown" };
  }
  if (res.run_id !== undefined && res.run_id !== expectedRunId) return { kind: "unknown" };
  if (res.revision !== undefined && res.revision !== expectedRevision) return { kind: "unknown" };
  if (res.hash !== undefined && res.hash !== expectedHash) return { kind: "unknown" };

  if (res.status === "ok") {
    if (res.run_id !== expectedRunId || res.revision !== expectedRevision) return { kind: "unknown" };
    if (res.receipt_state === "accepted" && isNonEmptyString(res.job_id)) return { kind: "valid" };
    if (res.receipt_state === "unconfirmed" && !res.job_id) return { kind: "valid" };
    return { kind: "unknown" };
  }
  if (res.status === "rejected") {
    if (res.receipt_state === "not_submitted") return { kind: "valid" };
    if (isNonEmptyString(res.error_key) || isNonEmptyString(res.reason)) return { kind: "valid" };
    return { kind: "unknown" };
  }
  if (res.status === "offline" || res.status === "unavailable") {
    if (isNonEmptyString(res.error_key) || isNonEmptyString(res.reason)) return { kind: "valid" };
    return { kind: "unknown" };
  }
  if (allowManualReview && res.status === "manual_review") {
    if (isNonEmptyString(res.reason) || Array.isArray(res.changes) || Array.isArray(res.changed_files)) {
      return { kind: "valid" };
    }
    return { kind: "unknown" };
  }
  return { kind: "unknown" };
}

function applyReconciledRowToBatchResult(projectId, recRow, verifiedHash) {
  const batchRes = approvalState.lastBatchResult;
  if (!batchRes || batchRes.projectId !== projectId || !Array.isArray(batchRes.results)) return false;
  if (!recRow || !isNonEmptyString(recRow.run_id) || !isNonEmptyString(recRow.revision) || !isNonEmptyString(verifiedHash)) {
    return false;
  }
  if (!VALID_LOOKUP_RECEIPT_STATES.has(recRow.receipt_state)) return false;
  if (recRow.receipt_state === "accepted" && !isNonEmptyString(recRow.job_id)) return false;

  let updated = false;
  for (const row of batchRes.results) {
    if (
      row.run_id === recRow.run_id &&
      row.revision === recRow.revision &&
      isNonEmptyString(row.hash) &&
      row.hash === verifiedHash
    ) {
      row.receipt_state = recRow.receipt_state;
      row.job_id = recRow.receipt_state === "accepted" ? recRow.job_id : null;
      row.error_key = null;
      updated = true;
    }
  }
  if (
    updated &&
    batchRes.results.length > 0 &&
    batchRes.results.every((r) => r.receipt_state === "accepted" && isNonEmptyString(r.job_id))
  ) {
    batchRes.mode = "ok";
  }
  return updated;
}

function findVerifiedHashForReconcile(res, apData, targetRow = null) {
  if (isNonEmptyString(res?.hash)) return res.hash;
  const runId = res?.run_id;
  const rev = res?.revision;
  if (!isNonEmptyString(runId) || !isNonEmptyString(rev) || !apData) return null;

  const hist = Array.isArray(apData.history) ? apData.history : [];
  const exactHist = hist.find((h) =>
    h.run_id === runId &&
    h.revision === rev &&
    isNonEmptyString(h.hash) &&
    (!targetRow?.hash || h.hash === targetRow.hash) &&
    (!res.receipt_state || h.receipt_state === res.receipt_state) &&
    (!res.job_id || h.job_id === res.job_id)
  );
  if (exactHist) return exactHist.hash;

  const sameRevHist = hist.find((h) => h.run_id === runId && h.revision === rev && isNonEmptyString(h.hash));
  if (sameRevHist) return sameRevHist.hash;

  const pend = Array.isArray(apData.pending) ? apData.pending : [];
  const pendRow = pend.find((p) => p.run_id === runId && p.current_rev === rev && isNonEmptyString(p.review_hash));
  if (pendRow) return pendRow.review_hash;

  return null;
}

function syncBatchSelectionAndReview(apData) {
  const groups = Array.isArray(apData?.groups) ? apData.groups : [];
  const pending = Array.isArray(apData?.pending) ? apData.pending : [];
  const activeGroupIds = new Set(groups.map((g) => g.group_id));

  for (const gid of Object.keys(approvalState.selectedByGroup)) {
    if (!activeGroupIds.has(gid)) {
      delete approvalState.selectedByGroup[gid];
    }
  }

  for (const g of groups) {
    const validIds = Array.isArray(g.run_ids) ? g.run_ids : [];
    const existing = approvalState.selectedByGroup[g.group_id];
    if (!Array.isArray(existing)) {
      // Majority/normal groups default selected; differing variant groups stay unchecked until reviewed.
      approvalState.selectedByGroup[g.group_id] = g.compare_to ? [] : [...validIds];
    } else {
      const validSet = new Set(validIds);
      approvalState.selectedByGroup[g.group_id] = existing.filter((rid) => validSet.has(rid));
    }
    if (!Object.prototype.hasOwnProperty.call(approvalState.groupFoldState, g.group_id)) {
      approvalState.groupFoldState[g.group_id] = validIds.length <= 6;
    }
  }

  // Keep projectList pending_count in sync with fresh /api/approval response
  const projItem = projectList.items.find((i) => i.id === projectList.selected);
  if (projItem && apData?.status === "ok" && Array.isArray(apData.pending)) {
    projItem.pending_count = apData.pending.length;
  }

  // Keep lastBatchResult rows consistent with authoritative persistent history (exact project + run_id + revision + hash)
  const batchRes = approvalState.lastBatchResult;
  const hist = Array.isArray(apData?.history) ? apData.history : [];
  if (batchRes && batchRes.projectId === projectList.selected && Array.isArray(batchRes.results) && hist.length > 0) {
    for (const row of batchRes.results) {
      if (row.receipt_state === "accepted" || !isNonEmptyString(row.hash)) continue;
      if (!["unconfirmed", "no_receipt", "unknown"].includes(row.receipt_state)) continue;
      const acceptedHit = hist.find((h) =>
        h.run_id === row.run_id &&
        h.revision === row.revision &&
        h.hash === row.hash &&
        h.receipt_state === "accepted" &&
        isNonEmptyString(h.job_id)
      );
      if (acceptedHit) {
        applyReconciledRowToBatchResult(projectList.selected, acceptedHit, acceptedHit.hash);
        continue;
      }
      const failedHit = hist.find((h) =>
        h.run_id === row.run_id &&
        h.revision === row.revision &&
        h.hash === row.hash &&
        h.receipt_state === "not_submitted"
      );
      if (failedHit) {
        applyReconciledRowToBatchResult(projectList.selected, failedHit, failedHit.hash);
      }
    }
  }

  // Invalidate open batchReviewSession if selection, version, hash, group, project, or connection changed
  const bs = approvalState.batchReviewSession;
  if (bs && bs.projectId === projectList.selected && !isBatchReviewCurrent(bs, apData)) {
    bs.stale = true;
    bs.confirmed = false;
  }

  // Invalidate open single reviewSession if version, hash, project, or connection changed
  const rs = approvalState.reviewSession;
  if (rs && rs.projectId === projectList.selected && !isSingleReviewCurrent(rs, apData)) {
    rs.stale = true;
    rs.confirmed = false;
  }
}

function updateTopbar() {
  // Project switcher
  const select = document.getElementById("projectSelect");
  if (select) {
    const prevValue = projectList.selected || "";
    const sig = projectList.items
      .map((i) => `${i.id}:${simulationText(i.label)}:${i.pending_count ?? ""}`)
      .join("|") + `::${state.lang}`;
    if (select.dataset.sig !== sig) {
      select.dataset.sig = sig;
      select.replaceChildren();
      if (!projectList.items.length) {
        select.add(new Option(t("projects.empty"), ""));
        select.disabled = true;
      } else {
        select.disabled = false;
        for (const item of projectList.items) {
          const base = simulationText(item.label);
          const lbl = Number.isInteger(item.pending_count) && item.pending_count > 0 ? `${base} (${item.pending_count})` : base;
          select.add(new Option(lbl, item.id));
        }
      }
    }
    if (projectList.items.length) {
      select.value = prevValue;
    }
  }

  const dot = document.getElementById("projectDot");
  if (dot) {
    dot.classList.toggle("empty", !projectList.selected);
  }

  const importBtn = document.getElementById("projectImport");
  const importText = document.getElementById("projectImportText");
  if (importBtn) importBtn.disabled = projectList.importing;
  if (importText) {
    importText.textContent = t(projectList.importing ? "projects.picking" : "nav.importShort");
  }

  const simChip = document.getElementById("simModeBadge");
  if (simChip) {
    simChip.hidden = !isSimulationMode();
  }

  // Connection pill
  const topPill = document.getElementById("topbarStatusPill");
  const topText = document.getElementById("topbarStatusText");
  const statusText = t(`connection.status.${state.status}`);
  if (topPill) {
    topPill.className = `status-pill ${state.status} status-pill-btn`;
    topPill.setAttribute("aria-expanded", state.popoverOpen ? "true" : "false");
  }
  if (topText) {
    if (state.status === "connected" && state.activeConnectionId) {
      const connName = connectionLabelById(state.activeConnectionId);
      topText.textContent = connName && connName.length <= 18 ? connName : statusText;
    } else {
      topText.textContent = statusText;
    }
  }

  // Approval Center permanent button + numeric badge (uses pending_count from /api/projects or live pending)
  const approvalBtn = document.getElementById("approvalCenterBtn");
  const approvalBadge = document.getElementById("approvalBadge");
  if (approvalBtn) {
    approvalBtn.classList.toggle("active", state.viewMode === "approval");
  }
  if (approvalBadge) {
    const pendingCount = activeProjectPendingCount();
    approvalBadge.hidden = pendingCount <= 0;
    approvalBadge.textContent = String(pendingCount);
  }

  // Refresh button
  const refreshBtn = document.getElementById("topbarRefreshBtn");
  if (refreshBtn) {
    const busy = state.connecting || state.pollingInFlight || state.refreshingAll;
    refreshBtn.disabled = busy;
    const icon = refreshBtn.querySelector(".refresh-icon");
    if (icon) icon.classList.toggle("spinning", busy);
  }
}

function updateConnectionPopover() {
  const panelPill = document.getElementById("panelStatusPill");
  const panelText = document.getElementById("panelStatusText");
  const statusText = t(`connection.status.${state.status}`);
  if (panelPill) panelPill.className = `status-pill ${state.status}`;
  if (panelText) panelText.textContent = statusText;

  const syncEl = document.getElementById("topbarSyncTime");
  if (syncEl) {
    syncEl.textContent = state.lastSuccessAt ? formatShortTime(state.lastSuccessAt) : t("app.neverSynced");
    syncEl.title = state.lastSuccessAt ? formatTimestamp(state.lastSuccessAt) : "";
  }

  const select = document.getElementById("connectionSelect");
  if (select) {
    select.replaceChildren();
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
        const opt = el("option", "", connectionLabel(conn));
        opt.value = conn.id;
        select.appendChild(opt);
      }
      select.value = state.selectedConnectionId || "";
    }
  }

  const connectBtn = document.getElementById("connectBtn");
  if (connectBtn) {
    if (state.connecting) {
      connectBtn.textContent = t("connection.testingBtn");
      connectBtn.disabled = true;
    } else {
      const isSameActive =
        state.selectedConnectionId &&
        state.selectedConnectionId === state.activeConnectionId &&
        state.status !== "disconnected";
      connectBtn.textContent = t(isSameActive ? "connection.retestBtn" : "connection.testBtn");
      connectBtn.disabled = state.disconnecting || !state.selectedConnectionId || state.connections.length === 0;
    }
  }

  const disconnectBtn = document.getElementById("disconnectBtn");
  if (disconnectBtn) {
    disconnectBtn.hidden = !(state.activeConnectionId || state.disconnecting || state.errorKey === "disconnect_unconfirmed");
    disconnectBtn.disabled = state.connecting || state.disconnecting;
  }

  const intervalEl = document.getElementById("pollIntervalText");
  if (intervalEl) {
    intervalEl.textContent =
      state.status === "disconnected"
        ? t("connection.pollPaused")
        : `${t("connection.pollLabel")}: ${t("connection.pollValue", { seconds: state.retryAfterSeconds })}`;
  }

  const hintEl = document.getElementById("connectionHintText");
  if (hintEl) {
    hintEl.textContent =
      state.connectionsLoaded && state.connections.length === 0
        ? t("connection.notConfiguredGuide")
        : t("connection.localHint");
  }

  const errBanner = document.getElementById("connectionErrorBanner");
  if (errBanner) {
    if (state.errorKey && state.status !== "stale") {
      errBanner.hidden = false;
      errBanner.textContent = localizedError(state.errorKey);
    } else {
      errBanner.hidden = true;
      errBanner.textContent = "";
    }
  }

  renderCountdown();
}

function updateStaleBanner() {
  const banner = document.getElementById("staleBanner");
  if (banner) {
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

  const fbBanner = document.getElementById("projectFeedbackBanner");
  if (fbBanner) {
    if (projectList.feedback) {
      fbBanner.hidden = false;
      fbBanner.textContent = t(`projects.${projectList.feedback}`);
    } else {
      fbBanner.hidden = true;
      fbBanner.textContent = "";
    }
  }
}

function updateSidebarFooter() {
  const dot = document.getElementById("sidebarFooterDot");
  const text = document.getElementById("sidebarFooterText");
  if (dot) {
    dot.classList.toggle("offline", state.status !== "connected");
  }
  if (text) {
    if (state.status === "connected" && state.lastSuccessAt) {
      text.textContent = t("app.footerSynced", { time: formatShortTime(state.lastSuccessAt) });
    } else {
      text.textContent = t("app.footerNote");
    }
  }
}

/* =========================
   Left Sidebar — Job List
   ========================= */

function updateSidebarSelectionHighlight() {
  const list = document.getElementById("jobList");
  if (!list) return;
  list.querySelectorAll(".job-card").forEach((card) => {
    const active = state.viewMode === "workspace" && card.dataset.jobId === state.selectedJobId;
    card.classList.toggle("selected", active);
  });
}

function updateSidebarList() {
  document.querySelectorAll("[data-assoc-filter]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.assocFilter === state.assocFilter);
  });
  document.querySelectorAll("[data-state-filter]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.stateFilter === state.stateFilter);
  });

  const visible = filteredJobs();
  const countBadge = document.getElementById("sidebarCountBadge");
  if (countBadge) {
    countBadge.textContent = t("filters.visibleCount", {
      visible: visible.length,
      total: scopedJobs().length
    });
  }

  const list = document.getElementById("jobList");
  if (!list) return;

  const scrollTop = list.scrollTop;
  const focusedId = list.contains(document.activeElement) ? document.activeElement?.dataset?.jobId : null;
  const frag = document.createDocumentFragment();

  if (state.status === "disconnected" || (state.status === "stale" && !state.lastSuccessAt && state.jobs.length === 0)) {
    const emptyKey = !state.connectionsLoaded && state.errorKey
      ? "states.serviceUnavailableTitle"
      : state.connectionsLoaded && state.connections.length === 0
        ? "states.notConfiguredTitle"
        : "states.disconnectedTitle";
    frag.appendChild(el("div", "inline-list-empty", t(emptyKey)));
    list.replaceChildren(frag);
    return;
  }

  if (state.jobs.length === 0) {
    frag.appendChild(el("div", "inline-list-empty", t("states.emptyQueueTitle")));
    list.replaceChildren(frag);
    return;
  }

  if (visible.length === 0) {
    const key =
      state.assocFilter === "project" && !scopedJobs().length
        ? (projectList.selected ? "filters.noProjectJobs" : "projects.choose")
        : "filters.noMatches";
    frag.appendChild(el("div", "inline-list-empty", t(key)));
    list.replaceChildren(frag);
    return;
  }

  for (const job of visible) {
    const st = primaryJobStatus(job);
    const btn = el("button", "job-card");
    btn.type = "button";
    btn.dataset.jobId = job.id;

    if (state.viewMode === "workspace" && job.id === state.selectedJobId) {
      btn.classList.add("selected");
    }
    if (st === "program_failed" || st === "scheduler_failed") {
      btn.classList.add("has-problem");
    } else if (st === "running") {
      btn.classList.add("is-running");
    } else if (st === "succeeded" || st === "completed_unverified" || st === "cancelled") {
      btn.classList.add("is-quiet");
    }

    const titleText = jobDisplayTitle(job);
    const top = el("div", "job-card-top");
    const titleSpan = el("span", "job-title-text", titleText);
    titleSpan.title = titleText;

    const statusSpan = el("span", `job-status-inline ${statusInlineClass(st)}`);
    statusSpan.append(el("span", "job-status-dot"), el("span", "", t(`job.status.${st}`)));
    top.append(titleSpan, statusSpan);

    const sub = el("div", "job-sub-row");
    const subLeft = el("span", "job-sub-left", jobSubLeftText(job, titleText));
    sub.appendChild(subLeft);

    if (!titleText.includes(String(job.id))) {
      sub.appendChild(el("span", "job-sub-id mono", `#${job.id}`));
    }

    btn.append(top, sub);
    btn.addEventListener("click", () => {
      selectJob(job.id);
    });
    frag.appendChild(btn);
  }

  list.replaceChildren(frag);
  list.scrollTop = scrollTop;
  if (focusedId) {
    const restored = list.querySelector(`[data-job-id="${CSS.escape(focusedId)}"]`);
    if (restored) restored.focus({ preventScroll: true });
  }
}

/* =========================
   View Routing & State Memory
   ========================= */

function syncVisiblePane() {
  const ws = document.getElementById("workspaceView");
  const overview = document.getElementById("overviewHost");
  const detail = document.getElementById("detailHost");
  const center = document.getElementById("approvalCenterView");

  const inApproval = state.viewMode === "approval";
  if (ws) ws.hidden = inApproval;
  if (center) center.hidden = !inApproval;
  if (!inApproval) {
    const showDetail = Boolean(state.selectedJobId);
    if (overview) overview.hidden = showDetail;
    if (detail) detail.hidden = !showDetail;
  }
  updateTopbar();
  updateSidebarSelectionHighlight();
}

function openApprovalCenter(options = {}) {
  const panel = document.getElementById("mainPanel");
  if (state.viewMode !== "approval") {
    state.savedWorkspaceState = {
      scrollTop: panel ? panel.scrollTop : 0,
      selectedJobId: state.selectedJobId,
      assocFilter: state.assocFilter,
      stateFilter: state.stateFilter,
      search: state.search
    };
    state.viewMode = "approval";
  }

  if (options.tab) {
    approvalState.activeTab = options.tab;
  }
  if (options.closeReview) {
    approvalState.reviewSession = null;
  }
  if (options.openBuilder) {
    approvalState.activeTab = "policy";
    approvalState.builderOpen = true;
  }

  syncVisiblePane();
  renderApprovalCenter();
  if (panel) {
    panel.scrollTop = options.scrollTop !== undefined ? options.scrollTop : state.savedApprovalScrollTop;
  }

  if (options.reviewRunId) {
    const pending = Array.isArray(approvalState.data?.pending) ? approvalState.data.pending : [];
    const target = pending.find((r) => r.run_id === options.reviewRunId);
    if (target) {
      const needsReconcile = target.workflow_code === "SUBMITTING" || target.workflow_code === "SUBMIT_UNKNOWN";
      if (!needsReconcile) {
        openInlineFrozenReview({
          run_id: target.run_id,
          revision: target.current_rev,
          hash: target.review_hash,
          software: target.software || target.stage || "",
          note: target.note || ""
        });
      }
    }
  }
}

function closeApprovalCenter() {
  const panel = document.getElementById("mainPanel");
  if (state.viewMode === "approval" && panel) {
    state.savedApprovalScrollTop = panel.scrollTop;
  }
  state.viewMode = "workspace";

  if (state.savedWorkspaceState) {
    const saved = state.savedWorkspaceState;
    state.assocFilter = saved.assocFilter;
    state.stateFilter = saved.stateFilter;
    state.search = saved.search;
    const searchInput = document.getElementById("jobSearchInput");
    if (searchInput) searchInput.value = state.search;
    if (saved.selectedJobId && state.jobs.some((j) => j.id === saved.selectedJobId)) {
      state.selectedJobId = saved.selectedJobId;
    } else {
      state.selectedJobId = null;
    }
    updateSidebarList();
  }

  syncVisiblePane();
  if (state.selectedJobId) {
    renderJobDetail();
  } else {
    renderOverview();
  }

  if (panel && state.savedWorkspaceState) {
    panel.scrollTop = state.savedWorkspaceState.scrollTop;
  }
}

function returnToOverview() {
  state.viewMode = "workspace";
  state.selectedJobId = null;
  state.detailErrorKey = null;
  syncVisiblePane();
  renderOverview();
  const panel = document.getElementById("mainPanel");
  if (panel) panel.scrollTop = 0;
}

function jumpToJobById(jobId) {
  if (!jobId) return;
  const target = state.jobs.find((j) => String(j.id) === String(jobId));
  if (!target) {
    showToast(t("overview.offlineJumpHint"));
    return;
  }
  if (!scopedJobs().some((j) => String(j.id) === String(jobId))) {
    state.assocFilter = "all";
  }
  if (state.stateFilter !== "all" && jobBucket(target) !== state.stateFilter) {
    state.stateFilter = "all";
  }
  state.search = "";
  const searchInput = document.getElementById("jobSearchInput");
  if (searchInput) searchInput.value = "";
  selectJob(target.id);
}

/* =========================
   Workspace Overview (Home)
   ========================= */

function workflowStepPresentation(step) {
  if (step.blocked) {
    return { cls: "st-blocked", statusText: t("overview.stepBlocked"), subText: "" };
  }
  const run = step.run;
  if (!run) {
    return { cls: "st-waiting", statusText: t("overview.stepWaiting"), subText: "" };
  }
  const prog = run.progress || {};
  const total = Number(prog.total) || 0;
  const done = Number(prog.done) || 0;
  const failed = Number(prog.failed) || 0;
  const running = Number(prog.running) || 0;
  const queued = Number(prog.queued) || 0;
  const unverified = Number(prog.completed_unverified) || 0;
  const wc = run.workflow_code || "";

  const subParts = [];
  if (total > 1) {
    subParts.push(t("overview.progressDoneOfTotal", { done, total }));
  }
  if (failed > 0) {
    subParts.push(t("overview.progressFailed", { count: failed }));
  }
  if (running > 0) {
    subParts.push(t("overview.progressRunning", { count: running }));
  }
  if (run.run_id && !subParts.length) {
    subParts.push(run.run_id);
  }
  const subText = subParts.join(" · ");

  if (wc === "PENDING_REVIEW" || wc === "NEEDS_INPUT" || wc === "DRAFT" || wc === "SUBMIT_UNKNOWN" || wc === "SUBMIT_FAILED") {
    return { cls: "st-pending", statusText: workflowLabel(wc), subText };
  }
  if (running > 0 || wc === "RUNNING") {
    return { cls: "st-running", statusText: t("overview.stepRunning"), subText };
  }
  if (queued > 0 || wc === "QUEUED") {
    return { cls: "st-running", statusText: t("overview.stepQueued"), subText };
  }
  if (failed > 0 || wc === "FAILED" || wc === "PARTIAL_FAIL") {
    return { cls: "st-failed", statusText: t("overview.stepFailed"), subText };
  }
  if (unverified > 0) {
    return { cls: "st-done", statusText: t("overview.stepUnconfirmed"), subText };
  }
  if (wc === "COMPLETED" || wc === "ARCHIVED" || (total > 0 && done >= total && failed === 0)) {
    return { cls: "st-done", statusText: t("overview.stepDone"), subText };
  }
  return { cls: "st-waiting", statusText: workflowLabel(wc) || t("overview.stepWaiting"), subText };
}

function decisionKindMeta(kind) {
  if (kind === "investigate") return { pill: "pill-danger", label: t("overview.investigateLabel") };
  if (kind === "confirm_input") return { pill: "pill-warn", label: t("overview.confirmInputLabel") };
  if (kind === "check_receipt") return { pill: "pill-warn", label: t("overview.checkReceiptLabel") };
  if (kind === "submission_failed") return { pill: "pill-danger", label: t("overview.submitFailedLabel") };
  return { pill: "pill-accent", label: t("overview.reviewLabel") };
}

function renderOverview() {
  const host = document.getElementById("overviewHost");
  if (!host) return;
  if (state.viewMode !== "workspace" || state.selectedJobId) return;

  const panel = document.getElementById("mainPanel");
  const prevScroll = panel ? panel.scrollTop : 0;

  if (!projectList.selected) {
    const emptyCard = el("section", "state-card");
    emptyCard.append(
      el("h3", "state-title", t("overview.noProjectTitle")),
      el("p", "state-desc", t("overview.noProjectDesc"))
    );
    const btn = el("button", "btn btn-primary", t("projects.open"));
    btn.type = "button";
    btn.disabled = projectList.importing;
    btn.addEventListener("click", importProject);
    emptyCard.appendChild(btn);
    host.replaceChildren(emptyCard);
    return;
  }

  if (projectList.loading && !projectList.records) {
    host.replaceChildren(el("div", "notice-banner info", t("projects.loading")));
    return;
  }

  const records = projectList.records || { label: "", runs: [], overview: {} };
  const overview = records.overview || {};
  const decisions = Array.isArray(overview.decisions) ? overview.decisions : [];
  const activeRuns = Array.isArray(overview.active) ? overview.active : [];
  const recentResults = Array.isArray(overview.recent_results) ? overview.recent_results : [];
  const workflows = Array.isArray(overview.workflows) ? overview.workflows : [];
  const allRuns = Array.isArray(records.runs) ? records.runs : [];
  const pendingList = Array.isArray(approvalState.data?.pending) ? approvalState.data.pending : [];
  const pendingCountVal = activeProjectPendingCount();
  const projectLiveJobs = state.jobs.filter((j) => j.project?.id === projectList.selected);
  const projectBatches = state.batches.filter((b) => b.project_id === projectList.selected);

  const stack = el("div", "overview-stack");

  // 1. Project Header Bar + Explicit Local/Live Source Distinction
  const headerBar = el("div", "overview-header-bar");
  const selectedItem = projectList.items.find((i) => i.id === projectList.selected);
  const projTitle = simulationText(records.label || selectedItem?.label || projectList.selected);
  headerBar.appendChild(el("h2", "overview-project-title", projTitle));

  const sourceRow = el("div", "overview-source-row");
  sourceRow.appendChild(el("span", "pill pill-neutral", t("overview.sourceLocalBadge")));
  if (state.status === "connected") {
    sourceRow.appendChild(el("span", "pill pill-success", t("overview.sourceLiveBadge")));
  } else if (state.status === "stale") {
    sourceRow.appendChild(el("span", "pill pill-warn", t("overview.sourceStaleBadge")));
  }
  headerBar.appendChild(sourceRow);
  stack.appendChild(headerBar);

  const hintText =
    state.status === "connected" && state.activeConnectionId
      ? t("overview.sourceLiveHint", { connection: connectionLabelById(state.activeConnectionId) })
      : t("overview.sourceOfflineHint");
  stack.appendChild(el("div", "card-sub", hintText));

  // 2. Compact Single-Row Metrics Strip (Replaces Tall 5-Card KPI Grid)
  const failedLocal = decisions.filter((d) => d.kind === "investigate").length;
  const failedLive = projectLiveJobs.filter((j) => jobBucket(j) === "failed").length;
  const failedDisplay = state.status === "connected" ? Math.max(failedLive, failedLocal) : failedLocal;
  const activeLive = projectLiveJobs.filter((j) => {
    const b = jobBucket(j);
    return b === "running" || b === "queued";
  }).length;
  const activeDisplay = state.status === "connected" ? Math.max(activeLive, activeRuns.length) : activeRuns.length;

  const strip = el("div", "metrics-strip");
  const metricDefs = [
    {
      label: t("overview.metricPending"),
      value: String(pendingCountVal),
      cls: pendingCountVal > 0 ? "accent" : "",
      onClick: () => openApprovalCenter({ tab: "pending" })
    },
    {
      label: t("overview.metricActive"),
      value: String(activeDisplay),
      cls: activeDisplay > 0 ? "accent" : "",
      onClick: state.status === "connected"
        ? () => {
            state.assocFilter = "project";
            state.stateFilter = "running";
            updateSidebarList();
          }
        : null
    },
    {
      label: t("overview.metricFailed"),
      value: String(failedDisplay),
      cls: failedDisplay > 0 ? "danger" : "",
      onClick: state.status === "connected"
        ? () => {
            state.assocFilter = "project";
            state.stateFilter = "failed";
            updateSidebarList();
          }
        : null
    },
    {
      label: t("overview.metricCompleted"),
      value: String(recentResults.length),
      cls: recentResults.length > 0 ? "success" : "",
      onClick: null
    },
    {
      label: t("overview.metricLiveQueue"),
      value: state.status === "connected" || (state.status === "stale" && state.jobs.length > 0)
        ? String(projectLiveJobs.length)
        : "—",
      cls: "",
      onClick: null
    }
  ];

  for (const m of metricDefs) {
    const cell = el("button", `metric-cell${m.onClick ? " clickable" : ""}`);
    cell.type = "button";
    if (m.onClick) {
      cell.addEventListener("click", m.onClick);
    } else {
      cell.tabIndex = -1;
    }
    cell.append(
      el("span", "metric-label", m.label),
      el("span", `metric-value ${m.cls}`.trim(), m.value)
    );
    strip.appendChild(cell);
  }
  stack.appendChild(strip);

  // 3. Needs Your Attention (Pending Approvals Summary + Failed/Abnormal Items)
  const decCard = el("section", "card");
  const decHead = el("div", "card-header");
  const decTitleGroup = el("div", "card-title-group");
  decTitleGroup.appendChild(el("h3", "card-title", t("overview.decisionsTitle")));
  const investigateItems = decisions.filter((d) => d.kind === "investigate");
  const urgentApprovalItems = decisions.filter(
    (d) => d.kind === "check_receipt" || d.kind === "confirm_input" || d.kind === "submission_failed"
  );
  decHead.appendChild(decTitleGroup);
  decCard.appendChild(decHead);

  let hasAnyDecisionUi = false;
  if (pendingCountVal > 0) {
    hasAnyDecisionUi = true;
    const banner = el("div", "decision-banner-row");
    const bText = el("div", "decision-banner-text");
    bText.append(
      el("strong", "", t("overview.decisionsPendingBanner", { count: pendingCountVal })),
      el("span", "", t("overview.decisionsPendingSub"))
    );
    const goBtn = el("button", "btn btn-primary btn-sm", t("overview.openApprovalCenter"));
    goBtn.type = "button";
    goBtn.addEventListener("click", () => openApprovalCenter({ tab: "pending" }));
    banner.append(bText, goBtn);
    decCard.appendChild(banner);
  }

  const surfaceRows = [...investigateItems, ...urgentApprovalItems];
  if (surfaceRows.length > 0) {
    hasAnyDecisionUi = true;
    const list = el("div", "item-list");
    for (const item of surfaceRows) {
      const row = el("div", "item-row");
      const main = el("div", "item-row-main");
      const tLine = el("div", "item-row-title-line");
      const km = decisionKindMeta(item.kind);
      tLine.append(
        el("span", `pill ${km.pill}`, km.label),
        el("span", "item-row-title", simulationText(item.title || item.run_id))
      );
      const meta = el("div", "item-row-meta");
      const metaParts = [softwareDisplay(item.software), item.run_id];
      if (item.job_id) metaParts.push(`#${item.job_id}`);
      if (item.progress?.failed > 0 && item.progress?.total > 1) {
        metaParts.push(t("overview.progressFailed", { count: item.progress.failed }));
      }
      meta.appendChild(el("span", "mono", metaParts.filter(Boolean).join(" · ")));
      main.append(tLine, meta);

      const actions = el("div", "item-row-actions");
      if (item.kind === "investigate") {
        const inspectBtn = el("button", "btn btn-sm", t("overview.viewJobDetail"));
        inspectBtn.type = "button";
        inspectBtn.addEventListener("click", () => jumpToJobById(item.job_id));
        actions.appendChild(inspectBtn);
      } else {
        const goItemBtn = el("button", "btn btn-sm", t("overview.viewInApproval"));
        goItemBtn.type = "button";
        goItemBtn.addEventListener("click", () => openApprovalCenter({ tab: "pending", reviewRunId: item.run_id }));
        actions.appendChild(goItemBtn);
      }
      row.append(main, actions);
      list.appendChild(row);
    }
    decCard.appendChild(list);
  }

  if (!hasAnyDecisionUi) {
    decCard.appendChild(el("div", "card-sub", t("overview.decisionsEmpty")));
  }
  stack.appendChild(decCard);

  // 4. Calculation Workflows (Dynamic from overview.workflows; never fabricated)
  const wfCard = el("section", "card");
  const wfHead = el("div", "card-header");
  const wfTitleGroup = el("div", "card-title-group");
  wfTitleGroup.appendChild(el("h3", "card-title", t("overview.workflowsTitle")));
  wfHead.appendChild(wfTitleGroup);
  wfCard.appendChild(wfHead);

  if (!workflows.length) {
    wfCard.appendChild(el("div", "card-sub", t("overview.workflowsEmpty")));
  } else {
    const buildStepNode = (step) => {
      const pres = workflowStepPresentation(step);
      const liveJobId = step.run?.job_id || null;
      const isPendingRun = Boolean(step.run?.run_id && pendingList.some((p) => p.run_id === step.run.run_id));
      const clickable = Boolean(liveJobId || isPendingRun);

      const stepEl = el(clickable ? "button" : "div", `workflow-step ${pres.cls}${clickable ? " clickable" : ""}`);
      if (clickable) {
        stepEl.type = "button";
        stepEl.addEventListener("click", () => {
          if (isPendingRun) {
            openApprovalCenter({ tab: "pending", reviewRunId: step.run.run_id });
          } else if (liveJobId) {
            jumpToJobById(liveJobId);
          }
        });
      }

      const sHead = el("div", "workflow-step-head");
      const sTitle = el("span", "workflow-step-title", simulationText(step.title || step.step_id));
      sTitle.title = simulationText(step.title || step.step_id);
      sHead.append(sTitle, el("span", "workflow-step-sw", softwareDisplay(step.software)));

      stepEl.append(sHead, el("div", "workflow-step-status", pres.statusText));
      if (pres.subText) {
        stepEl.appendChild(el("div", "workflow-step-sub mono", pres.subText));
      }
      if (step.input_source && Array.isArray(step.input_source.files) && step.input_source.files.length > 0) {
        const filesJoined = step.input_source.files.join(", ");
        const srcText =
          step.input_source.kind === "upstream" && step.input_source.run_id
            ? t("overview.inputSourceUpstream", { run: step.input_source.run_id, files: filesJoined })
            : t("overview.inputSourceInput", { files: filesJoined });
        const srcEl = el("div", "workflow-step-source mono", srcText);
        srcEl.title = srcText;
        stepEl.appendChild(srcEl);
      }
      if (step.failure_summary && typeof step.failure_summary === "object") {
        const entries = Object.entries(step.failure_summary);
        if (entries.length > 0) {
          const fWrap = el("div", "workflow-step-failures");
          for (const [fKey, fCount] of entries) {
            fWrap.appendChild(el("span", "pill pill-danger", `${failureSummaryLabel(fKey)} \u00d7${fCount}`));
          }
          stepEl.appendChild(fWrap);
        }
      }
      return stepEl;
    };

    const multiStepFlows = workflows.filter((wf) => Array.isArray(wf.steps) && wf.steps.length > 1);
    const singleStepFlows = workflows.filter((wf) => Array.isArray(wf.steps) && wf.steps.length === 1);
    const wfStack = el("div", "workflows-stack");

    for (const wf of multiStepFlows) {
      const steps = wf.steps;
      const group = el("div", "workflow-group");
      const gHead = el("div", "workflow-group-head");
      const wfTitle = wf.title ? simulationText(wf.title) : wf.workflow_id || "";
      gHead.append(
        el("span", "", wfTitle),
        el("span", "mono", t("overview.workflowStepsCount", { count: steps.length }))
      );
      group.appendChild(gHead);

      const chain = el("div", "workflow-chain");
      steps.forEach((step, idx) => {
        if (idx > 0) {
          chain.appendChild(el("span", "workflow-arrow", "\u2192"));
        }
        chain.appendChild(buildStepNode(step));
      });
      group.appendChild(chain);
      wfStack.appendChild(group);
    }

    if (singleStepFlows.length > 0) {
      const grid = el("div", "workflow-singles-grid");
      for (const wf of singleStepFlows) {
        grid.appendChild(buildStepNode(wf.steps[0]));
      }
      wfStack.appendChild(grid);
    }

    wfCard.appendChild(wfStack);
  }
  stack.appendChild(wfCard);

  // 5. In Progress & Live Array Batches (shown whenever active runs or live batches exist)
  if (activeRuns.length > 0 || projectBatches.length > 0) {
    const actCard = el("section", "card");
    const actHead = el("div", "card-header");
    actHead.appendChild(el("h3", "card-title", t("overview.activeTitle")));
    actCard.appendChild(actHead);

    const list = el("div", "item-list");
    for (const batch of projectBatches) {
      const row = el("div", "item-row");
      const main = el("div", "item-row-main");
      const tLine = el("div", "item-row-title-line");
      tLine.append(
        el("span", "item-row-title", t("overview.batchArrayTitle", {
          software: softwareDisplay(batch.software),
          arrayId: batch.array_id
        }))
      );
      if (batch.failed > 0) {
        tLine.appendChild(el("span", "pill pill-danger", t("overview.progressFailed", { count: batch.failed })));
      }
      const meta = el("div", "item-row-meta");
      meta.appendChild(el("span", "", t("overview.batchSummary", {
        done: batch.done,
        total: batch.total,
        running: batch.running,
        queued: batch.queued,
        failed: batch.failed
      })));
      for (const [code, cnt] of Object.entries(batch.reasons || {})) {
        meta.appendChild(el("span", "pill pill-danger", `${reasonTitle(code)} \u00d7${cnt}`));
      }
      main.append(tLine, meta);
      row.appendChild(main);
      list.appendChild(row);
    }

    for (const run of activeRuns) {
      const row = el("div", "item-row");
      const main = el("div", "item-row-main");
      const tLine = el("div", "item-row-title-line");
      tLine.append(
        el("span", "item-row-title", simulationText(run.title || run.run_id)),
        el("span", `pill ${workflowPillClass(run.workflow_code)}`, workflowLabel(run.workflow_code))
      );
      const metaParts = [softwareDisplay(run.software), run.run_id, run.job_id ? `#${run.job_id}` : ""].filter(Boolean);
      main.append(tLine, el("div", "item-row-meta mono", metaParts.join(" · ")));

      const actions = el("div", "item-row-actions");
      if (run.job_id) {
        const btn = el("button", "btn btn-sm", t("overview.viewJobDetail"));
        btn.type = "button";
        btn.addEventListener("click", () => jumpToJobById(run.job_id));
        actions.appendChild(btn);
      }
      row.append(main, actions);
      list.appendChild(row);
    }
    actCard.appendChild(list);
    stack.appendChild(actCard);
  }

  // 6. Recent Results + Collapsible Full Local Calculation History
  const recCard = el("section", "card");
  const recHead = el("div", "card-header");
  recHead.appendChild(el("h3", "card-title", t("overview.recentTitle")));
  recCard.appendChild(recHead);

  if (!recentResults.length) {
    recCard.appendChild(el("div", "card-sub", t("overview.recentEmpty")));
  } else {
    const list = el("div", "item-list");
    for (const res of recentResults) {
      const row = el("div", "item-row");
      const main = el("div", "item-row-main");
      const tLine = el("div", "item-row-title-line");
      tLine.append(
        el("span", "item-row-title", simulationText(res.title || res.run_id)),
        el("span", `pill ${workflowPillClass(res.workflow_code)}`, workflowLabel(res.workflow_code))
      );
      const metaParts = [softwareDisplay(res.software), res.run_id, res.job_id ? `#${res.job_id}` : ""].filter(Boolean);
      main.append(tLine, el("div", "item-row-meta mono", metaParts.join(" · ")));

      const actions = el("div", "item-row-actions");
      if (res.job_id) {
        const btn = el("button", "btn btn-sm", t("overview.viewJobDetail"));
        btn.type = "button";
        btn.addEventListener("click", () => jumpToJobById(res.job_id));
        actions.appendChild(btn);
      }
      row.append(main, actions);
      list.appendChild(row);
    }
    recCard.appendChild(list);
  }
  stack.appendChild(recCard);

  // Full Local Calculation History (Default Collapsed, Preserved Open State Across Polling)
  if (allRuns.length > 0) {
    const histDet = el("details", "disclosure-panel");
    histDet.open = state.overviewHistoryOpen;
    histDet.addEventListener("toggle", () => {
      state.overviewHistoryOpen = histDet.open;
    });
    const histSummary = el("summary", "");
    const hLeft = el("span", "disclosure-left");
    hLeft.append(createChevronSvg(), el("span", "", t("overview.allHistorySummary", { count: allRuns.length })));
    histSummary.append(hLeft, el("span", "card-sub", t("overview.sourceLocalBadge")));
    histDet.appendChild(histSummary);

    const histBody = el("div", "disclosure-body");
    histBody.appendChild(el("div", "card-sub", t("projects.local", { count: allRuns.length })));

    const wrap = el("div", "data-table-wrap");
    const table = el("table", "data-table");
    const hRow = table.createTHead().insertRow();
    for (const field of ["run", "tool", "job", "savedState"]) {
      const th = el("th", "", t(`projects.${field}`));
      th.scope = "col";
      hRow.appendChild(th);
    }
    const tbody = table.createTBody();
    for (const run of allRuns) {
      const tr = tbody.insertRow();
      const saved = run.slurm_state_code === "NOT_SUBMITTED"
        ? t("projects.notSubmitted")
        : schedulerLabel(run.slurm_state_code);
      tr.append(
        el("td", "mono", run.run_id),
        el("td", "", softwareDisplay(run.software)),
        el("td", "mono", run.job_id || "—"),
        el("td", "", saved)
      );
    }
    wrap.appendChild(table);
    histBody.appendChild(wrap);
    histDet.appendChild(histBody);
    stack.appendChild(histDet);
  }

  host.replaceChildren(stack);
  if (panel) panel.scrollTop = prevScroll;
}

/* =========================
   Job Detail & Failure Diagnosis
   ========================= */

function renderOptimizationMetrics(step, maxSteps, convergenceEntries, isFailed) {
  const frag = document.createDocumentFragment();

  if (step !== null || maxSteps !== null) {
    const wrap = el("div", "opt-progress-wrap");
    const head = el("div", "opt-progress-head");
    head.append(
      el("span", "field-label", t("detail.diagnosis.optProgressTitle")),
      el("span", "mono", stepProgressText(step, maxSteps))
    );
    wrap.appendChild(head);

    if (step !== null && maxSteps !== null && maxSteps > 0) {
      const pct = Math.max(0, Math.min(100, Math.round((step / maxSteps) * 100)));
      const track = el("div", "opt-progress-track");
      const fill = el("div", `opt-progress-fill${isFailed ? " danger" : ""}`);
      fill.style.width = `${pct}%`;
      track.appendChild(fill);
      wrap.appendChild(track);
    }
    frag.appendChild(wrap);
  }

  if (convergenceEntries.length > 0) {
    const convHead = el("div", "opt-progress-head");
    convHead.appendChild(el("span", "field-label", t("detail.diagnosis.convergenceTitle")));
    const passedCount = convergenceEntries.filter((e) => e.passed === true).length;
    const allPassed = passedCount === convergenceEntries.length;
    convHead.appendChild(
      el(
        "span",
        `pill ${allPassed ? "pill-success" : "pill-danger"}`,
        t("detail.diagnosis.convergenceSummary", { passed: passedCount, total: convergenceEntries.length })
      )
    );
    frag.appendChild(convHead);

    const wrap = el("div", "data-table-wrap");
    const table = el("table", "data-table");
    const headRow = table.createTHead().insertRow();
    const cols = [
      { key: "convColMetric", cls: "" },
      { key: "convColValue", cls: "num" },
      { key: "convColThreshold", cls: "num" },
      { key: "convColStatus", cls: "center" }
    ];
    for (const c of cols) {
      const th = el("th", c.cls, t(`detail.diagnosis.${c.key}`));
      th.scope = "col";
      headRow.appendChild(th);
    }
    const tbody = table.createTBody();
    for (const entry of convergenceEntries) {
      const tr = tbody.insertRow();
      if (entry.passed === false) tr.className = "row-fail";
      tr.append(
        el("td", "", metricLabel(entry.key)),
        el("td", "num mono", formatMetricValue(entry.value)),
        el("td", "num mono", formatMetricValue(entry.threshold))
      );
      const tdSt = el("td", "center");
      const pCls = entry.passed === true ? "pill-success" : entry.passed === false ? "pill-danger" : "pill-neutral";
      const pTxt =
        entry.passed === true
          ? t("detail.diagnosis.convPass")
          : entry.passed === false
            ? t("detail.diagnosis.convFail")
            : t("detail.diagnosis.convUnknown");
      tdSt.appendChild(el("span", `pill ${pCls}`, pTxt));
      tr.appendChild(tdSt);
    }
    wrap.appendChild(table);
    frag.appendChild(wrap);
  }

  return frag;
}

function getFoldState(jobId) {
  if (!state.detailFoldState[jobId]) {
    state.detailFoldState[jobId] = { logOpen: false, techOpen: false };
  }
  return state.detailFoldState[jobId];
}

function renderJobDetail() {
  const host = document.getElementById("detailHost");
  if (!host) return;
  if (state.viewMode !== "workspace" || !state.selectedJobId) return;

  const job = state.jobs.find((j) => j.id === state.selectedJobId);
  if (!job) {
    returnToOverview();
    return;
  }

  const panel = document.getElementById("mainPanel");
  const prevScroll = panel ? panel.scrollTop : 0;

  const hasDetailForJob = state.detailData?.job?.id === job.id;
  const detailJob = hasDetailForJob ? state.detailData.job : job;
  const logObj = hasDetailForJob ? state.detailData.log : null;
  const normSched = normalizeStateCode(detailJob.scheduler_state);
  const progStatus = logObj?.program_status || detailJob.program_status || "unverified";
  const logStatus = knownLogStatus(logObj?.status || (detailJob.project ? "unavailable" : "unverified"));
  const logText = typeof logObj?.text === "string" ? logObj.text : "";
  const candidate =
    (typeof logObj?.candidate === "string" && logObj.candidate.trim()) ||
    (typeof detailJob.candidate === "string" && detailJob.candidate.trim()) ||
    "";
  const reasonCode =
    (typeof logObj?.reason_code === "string" && logObj.reason_code.trim()) ||
    (typeof detailJob.reason_code === "string" && detailJob.reason_code.trim()) ||
    null;
  const step = parseOptionalInt(logObj?.step);
  const maxSteps = parseOptionalInt(logObj?.max_steps);
  const convergenceEntries = orderedConvergenceEntries(logObj?.convergence);
  const hasOptMetrics = step !== null || maxSteps !== null || convergenceEntries.length > 0;

  const stCode = primaryJobStatus({ ...detailJob, program_status: progStatus });
  const isConnectionFailure =
    state.detailErrorKey === "connection_unavailable" ||
    state.detailErrorKey === "request_failed" ||
    (state.status === "stale" && state.errorKey === "connection_unavailable" && logStatus !== "ok");
  const isOtherDetailError = Boolean(state.detailErrorKey) && !isConnectionFailure;
  const isCalcFailure = !isConnectionFailure && !isOtherDetailError && (progStatus === "failed" || Boolean(reasonCode) || stCode === "program_failed");
  const isSchedFailure = !isConnectionFailure && !isOtherDetailError && !isCalcFailure && (stCode === "scheduler_failed" || (FAILED_STATES.has(normSched) && normSched !== "CANCELLED"));
  const isLogUnavailable = !state.detailLoading && !isConnectionFailure && !isOtherDetailError && !isCalcFailure && !isSchedFailure && logStatus !== "ok" && (COMPLETED_STATES.has(normSched) || stCode === "completed_unverified" || stCode === "unknown");

  const stack = el("div", "detail-stack");

  // Top Navigation Bar
  const navBar = el("div", "view-nav-bar");
  const backBtn = el("button", "btn btn-sm", "");
  backBtn.type = "button";
  backBtn.append(createBackArrowSvg(), el("span", "", t("nav.backToOverview")));
  backBtn.addEventListener("click", returnToOverview);

  const rightBar = el("div", "item-row-actions");
  if (state.detailLoading) {
    rightBar.appendChild(el("span", "card-sub", hasDetailForJob ? t("detail.refreshing") : t("detail.loading")));
  }
  const refBtn = el("button", "btn btn-sm", t("detail.refreshBtn"));
  refBtn.type = "button";
  refBtn.disabled = state.detailLoading;
  refBtn.addEventListener("click", () => loadJobDetail(detailJob.id));
  rightBar.appendChild(refBtn);

  navBar.append(backBtn, rightBar);
  stack.appendChild(navBar);

  // Main Detail Card
  const card = el("section", "card");

  const heroHead = el("div", "detail-hero-head");
  const heroLeft = el("div", "");
  const sw = softwareDisplay(detailJob.software);
  const stepTitle = detailJob.step_title ? simulationText(detailJob.step_title) : "";
  const titleParts = [];
  if (sw) titleParts.push(sw);
  if (stepTitle && !stepTitle.toLowerCase().includes(sw.toLowerCase())) titleParts.push(stepTitle);
  if (candidate) titleParts.push(t("detail.diagnosis.candidateBadge", { candidate }));
  const heroTitle = titleParts.length ? titleParts.join(" · ") : jobDisplayTitle(detailJob);

  heroLeft.appendChild(el("h2", "detail-hero-title", heroTitle));

  const subParts = [];
  if (detailJob.project?.label) subParts.push(simulationText(detailJob.project.label));
  if (detailJob.project?.run_id) subParts.push(detailJob.project.run_id);
  subParts.push(t("job.idPrefix", { id: detailJob.id }));
  const heroSub = el("div", "detail-hero-sub mono", subParts.join(" · "));
  heroLeft.appendChild(heroSub);

  const heroRight = el("div", "item-row-actions");
  heroRight.appendChild(el("span", `pill ${statusPillClass(stCode)}`, t(`job.status.${stCode}`)));
  heroHead.append(heroLeft, heroRight);
  card.appendChild(heroHead);

  // Scientific Conclusion / Diagnosis Block (strictly distinguishing 5+ categories)
  if (!hasDetailForJob && state.detailLoading) {
    card.appendChild(el("div", "notice-banner info", t("detail.loading")));
  } else if (isConnectionFailure) {
    const diag = el("div", "diagnosis-block conn-failed");
    const tLine = el("div", "diagnosis-title-line");
    tLine.append(
      el("h3", "diagnosis-headline", t("detail.diagnosis.connFailedTitle")),
      el("span", "pill pill-warn-solid", t("detail.diagnosis.catConnFailed"))
    );
    diag.appendChild(tLine);
    const desc = state.detailErrorKey
      ? t("detail.diagnosis.connFailedDesc", { error: localizedError(state.detailErrorKey) })
      : t("detail.diagnosis.connFailedStaleDesc");
    diag.appendChild(el("p", "diagnosis-desc", desc));
    if (progStatus !== "unverified") {
      diag.appendChild(
        el("div", "", t("detail.diagnosis.connFailedCachedHint", { status: programLabel(progStatus) }))
      );
    }
    card.appendChild(diag);
  } else if (isOtherDetailError) {
    card.appendChild(el("div", "notice-banner danger", t("detail.loadError", { error: localizedError(state.detailErrorKey) })));
  } else if (isCalcFailure) {
    const diag = el("div", "diagnosis-block calc-failed");
    const tLine = el("div", "diagnosis-title-line");
    tLine.append(
      el("h3", "diagnosis-headline", reasonTitle(reasonCode)),
      el("span", "pill pill-danger-solid", t("detail.diagnosis.catCalcFailed"))
    );
    diag.append(tLine, el("p", "diagnosis-desc", reasonDescription(reasonCode)));
    if (hasOptMetrics) {
      diag.appendChild(renderOptimizationMetrics(step, maxSteps, convergenceEntries, true));
    }
    card.appendChild(diag);
  } else if (isSchedFailure) {
    const diag = el("div", "diagnosis-block sched-failed");
    const tLine = el("div", "diagnosis-title-line");
    tLine.append(
      el("h3", "diagnosis-headline", t("detail.diagnosis.schedFailedTitle", { state: schedulerLabel(normSched) })),
      el("span", "pill pill-warn-solid", t("detail.diagnosis.catSchedFailed"))
    );
    diag.append(
      tLine,
      el("p", "diagnosis-desc", t("detail.diagnosis.schedFailedDesc", {
        exitCode: detailJob.exit_code || t("job.exitCodeEmpty")
      }))
    );
    if (logStatus !== "ok") {
      diag.appendChild(
        el("p", "diagnosis-desc", t("detail.diagnosis.logUnavailableFailedExitCaution", {
          state: `${schedulerLabel(normSched)} (${normSched})`
        }))
      );
    }
    card.appendChild(diag);
  } else if (isLogUnavailable) {
    const diag = el("div", "diagnosis-block neutral-state");
    const tLine = el("div", "diagnosis-title-line");
    tLine.append(
      el("h3", "diagnosis-headline", t(`detail.diagnosis.logUnavailableTitle.${logStatus}`)),
      el("span", "pill pill-muted-solid", t("detail.diagnosis.catLogUnavailable"))
    );
    diag.append(tLine, el("p", "diagnosis-desc", t(`detail.diagnosis.logUnavailableDesc.${logStatus}`)));
    card.appendChild(diag);
  } else if (stCode === "succeeded") {
    const diag = el("div", "diagnosis-block ok-state");
    const tLine = el("div", "diagnosis-title-line");
    tLine.append(
      el("h3", "diagnosis-headline", t("detail.diagnosis.catSucceeded")),
      el("span", "pill pill-success", programLabel(progStatus))
    );
    diag.append(tLine, el("p", "diagnosis-desc", t("detail.diagnosis.succeededDesc")));
    if (hasOptMetrics) {
      diag.appendChild(renderOptimizationMetrics(step, maxSteps, convergenceEntries, false));
    }
    card.appendChild(diag);
  } else if (stCode === "running" || stCode === "queued") {
    const diag = el("div", "diagnosis-block active-state");
    const tLine = el("div", "diagnosis-title-line");
    tLine.append(
      el("h3", "diagnosis-headline", t(stCode === "running" ? "detail.diagnosis.catRunning" : "detail.diagnosis.catQueued")),
      el("span", `pill ${statusPillClass(stCode)}`, schedulerLabel(normSched))
    );
    diag.append(tLine, el("p", "diagnosis-desc", t(stCode === "running" ? "detail.diagnosis.runningDesc" : "detail.diagnosis.queuedDesc")));
    if (hasOptMetrics) {
      diag.appendChild(renderOptimizationMetrics(step, maxSteps, convergenceEntries, false));
    }
    card.appendChild(diag);
  } else if (stCode === "cancelled") {
    const diag = el("div", "diagnosis-block neutral-state");
    const tLine = el("div", "diagnosis-title-line");
    tLine.append(
      el("h3", "diagnosis-headline", t("detail.diagnosis.catCancelled")),
      el("span", "pill pill-neutral", schedulerLabel(normSched))
    );
    diag.append(tLine, el("p", "diagnosis-desc", t("detail.diagnosis.cancelledDesc")));
    card.appendChild(diag);
  } else {
    const diag = el("div", "diagnosis-block neutral-state");
    const tLine = el("div", "diagnosis-title-line");
    tLine.append(
      el("h3", "diagnosis-headline", t("detail.diagnosis.unconfirmedTitle")),
      el("span", "pill pill-warn", t("detail.diagnosis.catUnconfirmed"))
    );
    diag.append(tLine, el("p", "diagnosis-desc", t("detail.diagnosis.unconfirmedDesc")));
    card.appendChild(diag);
  }

  stack.appendChild(card);

  // Collapsible Disclosure 1: View Log (Default Collapsed, Preserved Across Polling)
  const foldState = getFoldState(detailJob.id);
  if (!isConnectionFailure && !isOtherDetailError) {
    const logDet = el("details", "disclosure-panel");
    logDet.open = foldState.logOpen;
    logDet.addEventListener("toggle", () => {
      foldState.logOpen = logDet.open;
    });

    const logSum = el("summary", "");
    const lLeft = el("span", "disclosure-left");
    lLeft.append(
      createChevronSvg(),
      el("span", "", t("detail.sectionLog")),
      el("span", `pill ${logStatus === "ok" ? "pill-success" : "pill-neutral"}`, t(`detail.logStatus.${logStatus}`))
    );
    const lineCount = logText ? logText.split(/\r?\n/).filter((line) => line.length > 0).length : 0;
    if (logStatus === "ok") {
      lLeft.appendChild(
        el("span", "card-sub mono", lineCount > 0 ? t("detail.diagnosis.rawEvidenceLines", { count: lineCount }) : t("detail.diagnosis.rawEvidenceEmpty"))
      );
    }
    logSum.append(lLeft, el("span", "card-sub", t("detail.diagnosis.rawEvidenceToggle")));
    logDet.appendChild(logSum);

    const logBody = el("div", "disclosure-body");
    if (logStatus === "ok" && logText) {
      const bar = el("div", "log-toolbar");
      bar.appendChild(el("span", "card-sub", t("detail.diagnosis.rawEvidenceScopeNote")));
      const copyBtn = el("button", "btn btn-sm", t("detail.copyLogBtn"));
      copyBtn.type = "button";
      copyBtn.addEventListener("click", async () => {
        try {
          if (navigator.clipboard && navigator.clipboard.writeText) {
            await navigator.clipboard.writeText(logText);
          }
          copyBtn.textContent = t("detail.copiedLogBtn");
          showToast(t("detail.copiedLogBtn"));
          if (state.copiedTimer) window.clearTimeout(state.copiedTimer);
          state.copiedTimer = window.setTimeout(() => {
            copyBtn.textContent = t("detail.copyLogBtn");
          }, 1600);
        } catch {
          // Ignore clipboard denial in restricted webview.
        }
      });
      bar.appendChild(copyBtn);
      const pre = el("pre", "log-pre");
      pre.textContent = logText;
      logBody.append(bar, pre);
    } else if (logStatus === "ok") {
      logBody.appendChild(el("div", "notice-banner neutral", t("detail.logNotice.emptyOk")));
    } else {
      logBody.appendChild(el("div", "notice-banner neutral", t(`detail.logNotice.${logStatus}`)));
    }
    logDet.appendChild(logBody);
    stack.appendChild(logDet);
  }

  // Collapsible Disclosure 2: Scheduler & Technical Details (Default Collapsed)
  const techDet = el("details", "disclosure-panel");
  techDet.open = foldState.techOpen;
  techDet.addEventListener("toggle", () => {
    foldState.techOpen = techDet.open;
  });

  const techSum = el("summary", "");
  const tLeft = el("span", "disclosure-left");
  tLeft.append(createChevronSvg(), el("span", "", t("detail.techDetailsSummary")));
  techSum.append(tLeft, el("span", "card-sub mono", `${normSched} · ${detailJob.exit_code || t("job.exitCodeEmpty")}`));
  techDet.appendChild(techSum);

  const techBody = el("div", "disclosure-body");
  const kvGrid = el("div", "tech-kv-grid");
  const kvRows = [
    [t("detail.metaJobId"), detailJob.id, true],
    [t("job.schedulerLabel"), `${schedulerLabel(normSched)} (${detailJob.scheduler_state || "UNKNOWN"})`, false],
    [t("job.exitCodeLabel"), detailJob.exit_code || t("job.exitCodeEmpty"), true],
    [t("job.programLabel"), programLabel(progStatus), false],
    [t("detail.metaSoftware"), softwareDisplay(detailJob.software) || "—", false],
    [
      t("detail.sectionProject"),
      detailJob.project
        ? (detailJob.project.run_id
            ? t("job.projectDisplay", { label: simulationText(detailJob.project.label), run: detailJob.project.run_id })
            : simulationText(detailJob.project.label))
        : t("job.unlinkedDetail"),
      false
    ],
    [t("detail.metaUpdated"), sourceLabel(detailJob.source), false],
    [t("detail.logStatusLabel"), t(`detail.logStatus.${logStatus}`), false],
    [t("detail.metaConnection"), connectionLabelById(state.activeConnectionId) || "—", false]
  ];
  if (candidate) {
    kvRows.splice(5, 0, [t("detail.diagnosis.candidateLabel"), candidate, true]);
  }
  for (const [k, v, isMono] of kvRows) {
    const kv = el("div", "tech-kv");
    kv.append(el("span", "tech-k", k), el("span", `tech-v${isMono ? " mono" : ""}`, v));
    kvGrid.appendChild(kv);
  }
  techBody.appendChild(kvGrid);
  techDet.appendChild(techBody);
  stack.appendChild(techDet);

  host.replaceChildren(stack);
  if (panel) panel.scrollTop = prevScroll;
}

/* =========================
   Independent Approval Center
   ========================= */

async function postApprovalAction(action, data, projectId = projectList.selected) {
  return apiPost("./api/approval", {
    project_id: projectId,
    action,
    data: data || {}
  });
}

async function checkReceiptAfterSubmitError(projectId, runId, revision, hash) {
  try {
    const rec = await postApprovalAction("receipt", { run_id: runId, revision, hash }, projectId);
    if (
      rec &&
      rec.status === "ok" &&
      rec.run_id === runId &&
      rec.revision === revision &&
      (rec.hash === undefined || rec.hash === hash) &&
      VALID_LOOKUP_RECEIPT_STATES.has(rec.receipt_state)
    ) {
      if (rec.receipt_state === "accepted" && isNonEmptyString(rec.job_id)) {
        return rec;
      }
      if (rec.receipt_state === "unconfirmed") {
        return { ...rec, job_id: null };
      }
      if (rec.receipt_state === "not_submitted") {
        return { ...rec, status: "rejected", job_id: null };
      }
      if (rec.receipt_state === "no_receipt") {
        return { status: "interrupted", run_id: runId, revision, receipt_state: "no_receipt", job_id: null };
      }
    }
  } catch {
    // Receipt query itself could not reach local service.
  }
  return { status: "interrupted", run_id: runId, revision, receipt_state: "unknown", error_key: "request_failed" };
}

async function checkBatchReceiptsAfterError(projectId, items) {
  const checked = [];
  for (const item of items || []) {
    try {
      const rec = await postApprovalAction("receipt", {
        run_id: item.run_id,
        revision: item.revision,
        hash: item.hash
      }, projectId);
      if (
        rec &&
        rec.status === "ok" &&
        rec.run_id === item.run_id &&
        rec.revision === item.revision &&
        (rec.hash === undefined || rec.hash === item.hash) &&
        VALID_LOOKUP_RECEIPT_STATES.has(rec.receipt_state) &&
        (rec.receipt_state !== "accepted" || isNonEmptyString(rec.job_id))
      ) {
        checked.push({
          run_id: item.run_id,
          revision: item.revision,
          hash: item.hash,
          job_id: rec.receipt_state === "accepted" ? rec.job_id : null,
          receipt_state: rec.receipt_state
        });
      } else {
        checked.push({
          run_id: item.run_id,
          revision: item.revision,
          hash: item.hash,
          job_id: null,
          receipt_state: "unknown"
        });
      }
    } catch {
      checked.push({
        run_id: item.run_id,
        revision: item.revision,
        hash: item.hash,
        job_id: null,
        receipt_state: "unknown"
      });
    }
  }
  return checked;
}

async function connectTargetCluster(connId) {
  if (!connId || state.connecting || state.disconnecting) return;
  state.selectedConnectionId = connId;
  await connectSelected();
}

async function openInlineFrozenReview(runInfo) {
  const projectId = projectList.selected;
  const lockKey = `review:${runInfo?.run_id || ""}`;
  if (!projectId || !runInfo || !acquireApprovalLock(lockKey)) return;
  const reqProjectRev = projectList.revision;
  const reqConnEpoch = state.connectionEpoch;
  const reqActiveConnId = state.activeConnectionId;
  renderApprovalCenter();

  let reviewRes;
  try {
    reviewRes = await postApprovalAction("review", {
      run_id: runInfo.run_id,
      revision: runInfo.revision,
      hash: runInfo.hash
    }, projectId);
  } catch (err) {
    reviewRes = { status: "offline", error_key: err.errorKey || "request_failed" };
  } finally {
    releaseApprovalLock(lockKey);
  }

  if (projectList.selected !== projectId || projectList.revision !== reqProjectRev) return;
  if (
    !reviewRes ||
    reviewRes.status !== "ok" ||
    reviewRes.run_id !== runInfo.run_id ||
    reviewRes.revision !== runInfo.revision ||
    reviewRes.hash !== runInfo.hash
  ) {
    approvalState.lastResult = {
      projectId,
      runId: runInfo.run_id,
      revision: runInfo.revision,
      hash: runInfo.hash,
      software: runInfo.software,
      note: runInfo.note,
      action: "review",
      response: reviewRes && isNonEmptyString(reviewRes.status) && reviewRes.status !== "ok"
        ? reviewRes
        : { status: "rejected", error_key: "request_failed" }
    };
    renderApprovalCenter();
    return;
  }

  const fileNames = Object.keys(reviewRes.files || {});
  const nextSess = {
    projectId,
    projectRevision: reqProjectRev,
    connEpoch: reqConnEpoch,
    activeConnId: reqActiveConnId,
    runInfo,
    reviewRes,
    activeFile: fileNames[0] || null,
    confirmed: false,
    submitting: false,
    stale: false,
    inlineError: null,
    techOpen: false
  };
  if (!isSingleReviewCurrent(nextSess)) {
    nextSess.stale = true;
    nextSess.confirmed = false;
  }
  approvalState.batchReviewSession = null;
  approvalState.returnDraft = null;
  approvalState.reviewSession = nextSess;
  approvalState.activeTab = "pending";
  renderApprovalCenter();
}

async function openBatchReview(group, selectedRunIds, options = {}) {
  const projectId = projectList.selected;
  if (!projectId || !group || !Array.isArray(selectedRunIds) || !selectedRunIds.length) return;
  const lockKey = `batch_review:${group.group_id}`;
  if (!acquireApprovalLock(lockKey)) return;

  const pending = Array.isArray(approvalState.data?.pending) ? approvalState.data.pending : [];
  const byRunId = new Map(pending.map((p) => [p.run_id, p]));
  const items = [];
  for (const rid of selectedRunIds) {
    const row = byRunId.get(rid);
    if (!row || row.group_id !== group.group_id) continue;
    items.push({ run_id: row.run_id, revision: row.current_rev, hash: row.review_hash });
  }
  if (!items.length) {
    releaseApprovalLock(lockKey);
    return;
  }

  const reqProjectRev = projectList.revision;
  const reqConnEpoch = state.connectionEpoch;
  const reqActiveConnId = state.activeConnectionId;
  const reqSelectionSeq = approvalState.selectionSeq;
  const reqItemsKey = batchItemsKey(items);
  const bindGroupSelection = !options.fromPolicyTab;
  renderApprovalCenter();

  let reviewRes;
  try {
    reviewRes = await postApprovalAction("batch_review", { items }, projectId);
  } catch (err) {
    reviewRes = { status: "offline", error_key: err.errorKey || "request_failed" };
  } finally {
    releaseApprovalLock(lockKey);
  }

  if (projectList.selected !== projectId || projectList.revision !== reqProjectRev) return;
  const validReviewPayload =
    reviewRes &&
    reviewRes.status === "ok" &&
    reviewRes.approval &&
    typeof reviewRes.approval === "object" &&
    Array.isArray(reviewRes.approval.items) &&
    batchItemsKey(reviewRes.approval.items) === reqItemsKey &&
    isNonEmptyString(reviewRes.approval.review_token);

  if (!validReviewPayload) {
    approvalState.lastResult = {
      projectId,
      runId: group.batch_id || group.group_id,
      action: "batch_review",
      response: reviewRes && isNonEmptyString(reviewRes.status) && reviewRes.status !== "ok"
        ? reviewRes
        : { status: "rejected", error_key: "request_failed" }
    };
    renderApprovalCenter();
    return;
  }

  const fileNames = Object.keys(reviewRes.files || {});
  const nextSess = {
    projectId,
    projectRevision: reqProjectRev,
    connEpoch: reqConnEpoch,
    activeConnId: reqActiveConnId,
    selectionSeq: reqSelectionSeq,
    bindGroupSelection,
    fromPolicyTab: Boolean(options.fromPolicyTab),
    groupId: reviewRes.group_id || group.group_id,
    batchId: group.batch_id || "",
    purpose: group.purpose || "",
    software: group.software || "",
    stage: group.stage || "",
    settings: group.settings || {},
    items,
    itemsKey: reqItemsKey,
    reviewRes,
    activeFile: fileNames[0] || null,
    confirmed: false,
    submitting: false,
    coordOpen: Boolean(options.openCoord),
    coordMax: "10",
    coordHours: "24",
    coordSubmitting: false,
    stale: false,
    inlineError: null,
    techOpen: false
  };
  if (!isBatchReviewCurrent(nextSess)) {
    nextSess.stale = true;
    nextSess.confirmed = false;
  }
  approvalState.reviewSession = null;
  approvalState.returnDraft = null;
  approvalState.batchReviewSession = nextSess;
  approvalState.activeTab = "pending";
  renderApprovalCenter();
}

async function submitBatchApproval() {
  const sess = approvalState.batchReviewSession;
  if (!sess || sess.submitting || sess.coordSubmitting || sess.stale || !sess.confirmed || isApprovalActionLocked()) return;
  if (!isBatchReviewCurrent(sess)) {
    sess.stale = true;
    sess.confirmed = false;
    sess.inlineError = t("approval.batch.staleBanner");
    renderApprovalCenter();
    return;
  }
  const { projectId, reviewRes } = sess;
  const targetConn = reviewRes.connection || null;
  if (!targetConn || state.activeConnectionId !== targetConn.id) return;

  const expectedItems = (reviewRes.approval?.items || []).map((i) => ({
    run_id: i.run_id,
    revision: i.revision,
    hash: i.hash
  }));
  if (!expectedItems.length) return;

  const lockKey = `batch_approve:${sess.groupId}`;
  if (!acquireApprovalLock(lockKey)) return;
  sess.submitting = true;
  sess.inlineError = null;
  renderApprovalCenter();

  let shouldRefresh = false;
  let shouldSyncQueue = false;
  try {
    let res = null;
    let needsReceiptCheck = false;
    try {
      // Pass the server-returned approval object verbatim without looping single approve.
      res = await postApprovalAction("batch_approve", reviewRes.approval, projectId);
    } catch {
      needsReceiptCheck = true;
    }

    let validated = needsReceiptCheck ? { kind: "unknown" } : validateBatchApproveResponse(res, expectedItems);

    if (validated.kind === "unknown") {
      // Hold submit lock throughout per-item receipt verification; never auto-retry batch.
      const checked = await checkBatchReceiptsAfterError(projectId, expectedItems);
      if (projectList.selected !== projectId || projectList.revision !== sess.projectRevision) return;
      approvalState.lastBatchResult = {
        projectId,
        mode: "interrupted",
        groupId: sess.groupId,
        batchId: sess.batchId,
        results: checked
      };
      approvalState.lastResult = null;
      approvalState.batchReviewSession = null;
      shouldRefresh = true;
      shouldSyncQueue = checked.some((r) => r.receipt_state === "accepted" && isNonEmptyString(r.job_id));
    } else if (projectList.selected !== projectId || projectList.revision !== sess.projectRevision) {
      return;
    } else if (validated.kind === "results") {
      const normalizedResults = validated.results;
      const acceptedCount = normalizedResults.filter((r) => r.receipt_state === "accepted" && isNonEmptyString(r.job_id)).length;
      approvalState.lastBatchResult = {
        projectId,
        mode: res.status,
        groupId: res.group_id || sess.groupId,
        batchId: sess.batchId,
        results: normalizedResults
      };
      approvalState.lastResult = null;
      approvalState.batchReviewSession = null;
      showToast(
        res.status === "ok"
          ? t("approval.batch.resultOkTitle", { accepted: acceptedCount, total: normalizedResults.length })
          : t("approval.batch.resultStoppedTitle", { accepted: acceptedCount, total: normalizedResults.length }),
        res.status !== "ok"
      );
      shouldRefresh = true;
      shouldSyncQueue = acceptedCount > 0;
    } else {
      sess.inlineError =
        res.status === "offline"
          ? t("approval.result.offlineDesc", { error: localizedError(res.error_key || "connection_unavailable") })
          : approvalMessage(res);
      if (res.error_key === "approval_connection_changed") {
        sess.stale = true;
        sess.confirmed = false;
      }
    }
  } finally {
    sess.submitting = false;
    releaseApprovalLock(lockKey);
    if (projectList.selected === projectId) {
      renderApprovalCenter();
    }
  }

  if (shouldRefresh && projectList.selected === projectId) {
    await refreshProjectData(projectId, shouldSyncQueue);
  }
}

async function submitEnableCoordinates() {
  const sess = approvalState.batchReviewSession;
  if (!sess || sess.coordSubmitting || sess.submitting || sess.stale || isApprovalActionLocked()) return;
  if (!isBatchReviewCurrent(sess)) {
    sess.stale = true;
    sess.confirmed = false;
    sess.inlineError = t("approval.batch.staleBanner");
    renderApprovalCenter();
    return;
  }
  const { projectId, reviewRes } = sess;
  const targetConn = reviewRes.connection || null;
  if (!targetConn || state.activeConnectionId !== targetConn.id) return;

  const maxSubmissions = Number(sess.coordMax);
  const validHours = Number(sess.coordHours);
  if (!Number.isInteger(maxSubmissions) || maxSubmissions < 1 || maxSubmissions > 100 || !Number.isFinite(validHours) || validHours <= 0 || validHours > 168) {
    sess.inlineError = t("approval.builder.invalidQuota");
    renderApprovalCenter();
    return;
  }

  const lockKey = `enable_coordinates:${sess.groupId}`;
  if (!acquireApprovalLock(lockKey)) return;
  sess.coordSubmitting = true;
  sess.inlineError = null;
  renderApprovalCenter();

  let shouldRefresh = false;
  try {
    const res = await postApprovalAction("enable_coordinates", {
      ...reviewRes.approval,
      max_submissions: maxSubmissions,
      valid_hours: validHours
    }, projectId);
    if (projectList.selected !== projectId || projectList.revision !== sess.projectRevision) return;
    if (res.status === "ok" && res.policy) {
      if (approvalState.data) approvalState.data.policy = res.policy;
      showToast(t("approval.batch.coordEnabledToast"));
      approvalState.batchReviewSession = null;
      approvalState.activeTab = "policy";
      shouldRefresh = true;
    } else {
      sess.inlineError =
        res.status === "offline"
          ? t("approval.result.offlineDesc", { error: localizedError(res.error_key || "connection_unavailable") })
          : approvalMessage(res);
      if (res.error_key === "approval_connection_changed") {
        sess.stale = true;
        sess.confirmed = false;
      }
    }
  } catch (err) {
    if (projectList.selected === projectId) {
      sess.inlineError = localizedError(err.errorKey || "request_failed");
    }
  } finally {
    sess.coordSubmitting = false;
    releaseApprovalLock(lockKey);
    if (projectList.selected === projectId) {
      renderApprovalCenter();
    }
  }

  if (shouldRefresh && projectList.selected === projectId) {
    await refreshProjectData(projectId, false);
  }
}

function openReturnDraftBox(runInfo) {
  if (isApprovalActionLocked()) return;
  approvalState.returnDraft = {
    runId: runInfo.run_id,
    revision: runInfo.revision || runInfo.current_rev,
    hash: runInfo.hash || runInfo.review_hash,
    reason: "",
    submitting: false,
    error: null
  };
  renderApprovalCenter();
}

async function submitReturnDraft() {
  const rd = approvalState.returnDraft;
  const projectId = projectList.selected;
  if (!rd || !projectId || rd.submitting || isApprovalActionLocked()) return;
  const trimmed = String(rd.reason || "").trim();
  if (!trimmed || trimmed.length > 1000) {
    rd.error = t("approval.returnDraft.emptyReason");
    renderApprovalCenter();
    return;
  }

  const lockKey = `return_for_revision:${rd.runId}`;
  if (!acquireApprovalLock(lockKey)) return;
  const reqProjectRev = projectList.revision;
  rd.submitting = true;
  rd.error = null;
  renderApprovalCenter();

  let shouldRefresh = false;
  try {
    const res = await postApprovalAction("return_for_revision", {
      run_id: rd.runId,
      revision: rd.revision,
      hash: rd.hash,
      reason: trimmed
    }, projectId);
    if (projectList.selected !== projectId || projectList.revision !== reqProjectRev) return;
    if (res.status === "ok") {
      approvalState.returnDraft = null;
      if (approvalState.reviewSession?.reviewRes?.run_id === rd.runId) {
        approvalState.reviewSession = null;
      }
      approvalState.lastResult = {
        projectId,
        runId: rd.runId,
        revision: rd.revision,
        action: "return_for_revision",
        response: res
      };
      showToast(t("approval.returnDraft.returnedNotice"));
      shouldRefresh = true;
    } else {
      rd.error = approvalMessage(res);
    }
  } catch (err) {
    if (projectList.selected === projectId) {
      rd.error = localizedError(err.errorKey || "request_failed");
    }
  } finally {
    rd.submitting = false;
    releaseApprovalLock(lockKey);
    if (projectList.selected === projectId) {
      renderApprovalCenter();
    }
  }

  if (shouldRefresh && projectList.selected === projectId) {
    await refreshProjectData(projectId, false);
  }
}

async function refreshOpenReviewSessionEpoch() {
  const sess = approvalState.reviewSession;
  if (!sess || sess.projectId !== projectList.selected || sess.submitting || isApprovalActionLocked()) return;
  const reqConnEpoch = state.connectionEpoch;
  const reqActiveConnId = state.activeConnectionId;
  try {
    const res = await postApprovalAction("review", {
      run_id: sess.runInfo.run_id,
      revision: sess.runInfo.revision,
      hash: sess.runInfo.hash
    }, sess.projectId);
    if (res && res.status === "ok" && approvalState.reviewSession === sess) {
      sess.reviewRes = res;
      sess.connEpoch = reqConnEpoch;
      sess.activeConnId = reqActiveConnId;
      sess.stale = !isSingleReviewCurrent(sess);
      sess.confirmed = false;
      sess.inlineError = null;
      if (state.viewMode === "approval") renderApprovalCenter();
    } else if (approvalState.reviewSession === sess) {
      sess.stale = true;
      sess.confirmed = false;
      if (state.viewMode === "approval") renderApprovalCenter();
    }
  } catch {
    if (approvalState.reviewSession === sess) {
      sess.stale = true;
      sess.confirmed = false;
      if (state.viewMode === "approval") renderApprovalCenter();
    }
  }
}

async function submitReviewedDraft() {
  const sess = approvalState.reviewSession;
  if (!sess || sess.submitting || sess.stale || !sess.confirmed || isApprovalActionLocked()) return;
  if (!isSingleReviewCurrent(sess)) {
    sess.stale = true;
    sess.confirmed = false;
    sess.inlineError = localizedError("approval_connection_changed");
    renderApprovalCenter();
    return;
  }
  const { projectId, runInfo, reviewRes } = sess;
  const targetConn = reviewRes.connection || null;
  if (!targetConn || state.activeConnectionId !== targetConn.id) return;

  const lockKey = `approve:${reviewRes.run_id}`;
  if (!acquireApprovalLock(lockKey)) return;
  sess.submitting = true;
  sess.inlineError = null;
  renderApprovalCenter();

  let shouldRefresh = false;
  let shouldSyncQueue = false;
  try {
    let res = null;
    let needsReceiptCheck = false;
    try {
      res = await postApprovalAction("approve", {
        run_id: reviewRes.run_id,
        revision: reviewRes.revision,
        hash: reviewRes.hash,
        connection_id: targetConn.id,
        connection_epoch: reviewRes.connection_epoch
      }, projectId);
    } catch {
      needsReceiptCheck = true;
    }

    if (
      needsReceiptCheck ||
      validateSingleSubmitResponse(res, reviewRes.run_id, reviewRes.revision, reviewRes.hash, false).kind === "unknown"
    ) {
      // CRITICAL: Never claim "not submitted" on transport/truncation/malformed error; verify local receipt first while holding lock!
      res = await checkReceiptAfterSubmitError(projectId, reviewRes.run_id, reviewRes.revision, reviewRes.hash);
    }

    if (projectList.selected !== projectId || projectList.revision !== sess.projectRevision) return;

    approvalState.lastResult = {
      projectId,
      runId: reviewRes.run_id,
      revision: reviewRes.revision,
      hash: reviewRes.hash,
      software: runInfo.software,
      note: runInfo.note,
      action: "approve",
      response: res
    };

    if (res.status === "ok" && isNonEmptyString(res.job_id)) {
      approvalState.reviewSession = null;
      showToast(res.existing ? t("approval.result.existingTitle") : t("approval.result.submittedTitle"));
      shouldRefresh = true;
      shouldSyncQueue = true;
    } else if ((res.status === "ok" && !res.job_id) || res.status === "interrupted" || res.receipt_state === "not_submitted") {
      approvalState.reviewSession = null;
      shouldRefresh = true;
      shouldSyncQueue = false;
    } else {
      sess.inlineError =
        res.status === "offline"
          ? t("approval.result.offlineDesc", { error: localizedError(res.error_key || "connection_unavailable") })
          : approvalMessage(res);
      if (res.error_key === "approval_connection_changed") {
        sess.stale = true;
        sess.confirmed = false;
      }
    }
  } finally {
    sess.submitting = false;
    releaseApprovalLock(lockKey);
    if (projectList.selected === projectId) {
      renderApprovalCenter();
    }
  }

  if (shouldRefresh && projectList.selected === projectId) {
    await refreshProjectData(projectId, shouldSyncQueue);
  }
}

async function runSubmitAuto(run) {
  const projectId = projectList.selected;
  const lockKey = `auto:${run?.run_id || ""}`;
  if (!projectId || !run || !acquireApprovalLock(lockKey)) return;
  const reqProjectRev = projectList.revision;
  renderApprovalCenter();

  let shouldRefresh = false;
  let shouldSyncQueue = false;
  try {
    let res = null;
    let needsReceiptCheck = false;
    try {
      res = await postApprovalAction("submit_auto", {
        run_id: run.run_id,
        revision: run.current_rev,
        hash: run.review_hash
      }, projectId);
    } catch {
      needsReceiptCheck = true;
    }

    if (
      needsReceiptCheck ||
      validateSingleSubmitResponse(res, run.run_id, run.current_rev, run.review_hash, true).kind === "unknown"
    ) {
      // Hold lock throughout receipt verification on truncated/invalid/failed response.
      res = await checkReceiptAfterSubmitError(projectId, run.run_id, run.current_rev, run.review_hash);
    }

    if (projectList.selected !== projectId || projectList.revision !== reqProjectRev) return;

    approvalState.lastResult = {
      projectId,
      runId: run.run_id,
      revision: run.current_rev,
      hash: run.review_hash,
      software: run.software,
      note: run.note,
      action: "submit_auto",
      response: res
    };

    if (res.status === "ok" && isNonEmptyString(res.job_id)) {
      showToast(res.existing ? t("approval.result.existingTitle") : t("approval.result.submittedTitle"));
      shouldRefresh = true;
      shouldSyncQueue = true;
    } else if ((res.status === "ok" && !res.job_id) || res.status === "interrupted" || res.receipt_state === "not_submitted") {
      shouldRefresh = true;
      shouldSyncQueue = false;
    }
  } finally {
    releaseApprovalLock(lockKey);
    if (projectList.selected === projectId) {
      renderApprovalCenter();
    }
  }

  if (shouldRefresh && projectList.selected === projectId) {
    await refreshProjectData(projectId, shouldSyncQueue);
  }
}

async function runReconcile(runId, rowCtx = null) {
  const projectId = projectList.selected;
  const lockKey = `reconcile:${runId}`;
  if (!projectId || !runId || !acquireApprovalLock(lockKey)) return;
  const reqProjectRev = projectList.revision;
  renderApprovalCenter();

  let res = null;
  let shouldSyncQueue = false;
  try {
    try {
      res = await postApprovalAction("reconcile", { run_id: runId }, projectId);
      if (!isNonEmptyString(res.status)) {
        res = { status: "interrupted", error_key: "request_failed" };
      }
    } catch (err) {
      res = { status: "interrupted", error_key: err.errorKey || "request_failed" };
    }

    if (projectList.selected !== projectId || projectList.revision !== reqProjectRev) return;
    approvalState.lastResult = {
      projectId,
      runId,
      action: "reconcile",
      response: res
    };

    if (res.status === "ok" || (res.status === "rejected" && res.receipt_state === "not_submitted")) {
      shouldSyncQueue = Boolean(res.status === "ok" && isNonEmptyString(res.job_id));
      await refreshProjectData(projectId, false);
      if (projectList.selected !== projectId || projectList.revision !== reqProjectRev) return;

      const batchRes = approvalState.lastBatchResult;
      if (batchRes && batchRes.projectId === projectId && Array.isArray(batchRes.results)) {
        const targetRow = batchRes.results.find((r) =>
          r.run_id === (res.run_id || runId) &&
          r.revision === res.revision &&
          (!rowCtx?.hash || r.hash === rowCtx.hash)
        ) || null;

        let recUpdate = res;
        let verifiedHash = findVerifiedHashForReconcile(res, approvalState.data, targetRow);

        // Fallback only when refreshed approval history/pending did not carry the hash yet:
        // verify exact (run_id, revision, hash) locally via read-only receipt lookup.
        if (!verifiedHash && targetRow && isNonEmptyString(targetRow.hash)) {
          try {
            const rec = await postApprovalAction("receipt", {
              run_id: targetRow.run_id,
              revision: targetRow.revision,
              hash: targetRow.hash
            }, projectId);
            if (
              projectList.selected === projectId &&
              projectList.revision === reqProjectRev &&
              rec &&
              rec.status === "ok" &&
              rec.run_id === targetRow.run_id &&
              rec.revision === targetRow.revision &&
              VALID_LOOKUP_RECEIPT_STATES.has(rec.receipt_state)
            ) {
              verifiedHash = targetRow.hash;
              recUpdate = rec;
            }
          } catch {
            // Leave row untouched if hash match cannot be confirmed.
          }
        }

        if (verifiedHash) {
          applyReconciledRowToBatchResult(projectId, recUpdate, verifiedHash);
        }
      }
    }
  } finally {
    releaseApprovalLock(lockKey);
    if (projectList.selected === projectId) {
      renderApprovalCenter();
    }
  }

  if (shouldSyncQueue && projectList.selected === projectId && state.activeConnectionId && state.status !== "disconnected") {
    await pollJobs(true);
  }
}

async function runPolicyLifecycle(action, ruleId = null) {
  const projectId = projectList.selected;
  const lockKey = `policy:${action}:${ruleId || "all"}`;
  if (!projectId || !acquireApprovalLock(lockKey)) return;
  const reqProjectRev = projectList.revision;
  renderApprovalCenter();
  try {
    const payload = ruleId ? { rule_id: ruleId } : {};
    const res = await postApprovalAction(action, payload, projectId);
    if (projectList.selected !== projectId || projectList.revision !== reqProjectRev) return;
    if (res.status === "ok" && res.policy && approvalState.data) {
      approvalState.data.policy = res.policy;
      approvalState.errorKey = null;
      const actKey = `approval.policy.eventAction.${action}`;
      showToast(t(actKey) === actKey ? action : t(actKey));
    } else if (res.status !== "ok") {
      approvalState.lastResult = { projectId, runId: null, action, response: res };
      showToast(approvalMessage(res), true);
    }
  } catch (err) {
    if (projectList.selected === projectId) {
      approvalState.errorKey = err.errorKey || "request_failed";
    }
  } finally {
    releaseApprovalLock(lockKey);
    if (projectList.selected === projectId) {
      renderApprovalCenter();
    }
  }
}

function renderApprovalResultCard(entry) {
  const res = entry.response || {};

  // Case 1: Out-of-bounds manual review — Crisp 3-Column Contrast Card
  if (res.status === "manual_review") {
    const card = el("div", "oob-card");
    const top = el("div", "card-header");
    top.style.marginBottom = "0";
    const tGroup = el("div", "card-title-group");
    tGroup.append(
      el("span", "pill pill-danger-solid", t("approval.result.manualTitle")),
      entry.runId ? el("span", "mono", entry.runId) : el("span", "", "")
    );
    const closeBtn = el("button", "btn btn-sm", t("approval.reviewModal.closeBtn"));
    closeBtn.type = "button";
    closeBtn.addEventListener("click", () => {
      approvalState.lastResult = null;
      renderApprovalCenter();
    });
    top.append(tGroup, closeBtn);
    card.appendChild(top);

    card.appendChild(el("div", "diagnosis-desc", approvalMessage(res)));
    if (res.template_run_id) {
      card.appendChild(el("div", "card-sub mono", t("approval.result.manualTemplate", { template: res.template_run_id })));
    }

    const changes = Array.isArray(res.changes) ? res.changes : [];
    const changedFiles = Array.isArray(res.changed_files) ? res.changed_files : [];
    if (changes.length > 0) {
      for (const row of changes) {
        const paramLabel = scienceFieldLabel(row.label_key, row.field);
        const paramHead = el("div", "item-row-title-line");
        paramHead.appendChild(el("strong", "", paramLabel));
        if (row.path) paramHead.appendChild(el("span", "card-sub mono", row.path));
        card.appendChild(paramHead);

        const grid = el("div", "oob-contrast-grid");
        const colBefore = el("div", "oob-col");
        colBefore.append(
          el("span", "oob-col-label", t("approval.diff.colBefore")),
          el("span", "oob-col-val mono", oneLineValue(row.before))
        );

        const colAfter = el("div", "oob-col");
        colAfter.append(
          el("span", "oob-col-label", t("approval.diff.colAfter")),
          el("span", "oob-col-val after mono", oneLineValue(row.after))
        );

        const colScope = el("div", "oob-col");
        colScope.append(
          el("span", "oob-col-label", t("approval.diff.colAllowed")),
          el("span", `oob-col-val${row.scope ? "" : " unauth"} mono`, formatScopeText(row.scope))
        );

        grid.append(colBefore, colAfter, colScope);
        card.appendChild(grid);
      }
    } else if (changedFiles.length > 0) {
      card.appendChild(el("div", "field-label", t("approval.result.changedFilesLabel")));
      const ul = el("ul", "mono");
      ul.style.margin = "0";
      ul.style.paddingLeft = "18px";
      for (const file of changedFiles) {
        ul.appendChild(el("li", "", file));
      }
      card.appendChild(ul);
    }

    if (entry.runId && entry.revision && entry.hash) {
      const actions = el("div", "item-row-actions");
      const openBtn = el("button", "btn btn-primary btn-sm", t("approval.openFrozenBtn"));
      openBtn.type = "button";
      openBtn.disabled = isApprovalActionLocked();
      openBtn.addEventListener("click", () =>
        openInlineFrozenReview({
          run_id: entry.runId,
          revision: entry.revision,
          hash: entry.hash,
          software: entry.software,
          note: entry.note
        })
      );
      actions.appendChild(openBtn);
      card.appendChild(actions);
    }
    return card;
  }

  // Case 1b: Single draft returned for revision (strictly no claim that Agent received it)
  if (entry.action === "return_for_revision" && res.status === "ok") {
    const box = el("div", "diagnosis-block neutral-state");
    const head = el("div", "diagnosis-title-line");
    const titleGroup = el("div", "card-title-group");
    titleGroup.appendChild(el("h3", "diagnosis-headline", t("approval.returnDraft.returnedNotice")));
    if (entry.runId) titleGroup.appendChild(el("span", "pill pill-neutral mono", entry.runId));
    const closeBtn = el("button", "btn btn-sm", t("approval.reviewModal.closeBtn"));
    closeBtn.type = "button";
    closeBtn.addEventListener("click", () => {
      approvalState.lastResult = null;
      renderApprovalCenter();
    });
    head.append(titleGroup, closeBtn);
    box.append(head, el("p", "diagnosis-desc", t("approval.returnDraft.hint")));
    return box;
  }

  // Case 2: All other receipt-truthful states
  let diagClass = "conn-failed";
  let titleText = "";
  let descText = "";
  const extraActions = [];

  if (res.status === "ok" && res.job_id) {
    diagClass = "ok-state";
    const stateText = workflowLabel(res.workflow_code);
    if (res.existing) {
      titleText = t("approval.result.existingTitle");
      descText = t("approval.result.existingDesc", { jobId: res.job_id, state: stateText });
    } else {
      titleText = t("approval.result.submittedTitle");
      descText = t("approval.result.submittedDesc", {
        jobId: res.job_id,
        state: stateText,
        reason: res.reason && state.lang !== "en" ? ` · ${res.reason}` : ""
      });
    }
    const jumpBtn = el("button", "btn btn-primary btn-sm", t("approval.jumpJobBtn"));
    jumpBtn.type = "button";
    jumpBtn.addEventListener("click", () => jumpToJobById(res.job_id));
    extraActions.push(jumpBtn);
  } else if (res.status === "ok" && !res.job_id) {
    diagClass = "conn-failed";
    const stateText = workflowLabel(res.workflow_code);
    titleText = t("approval.result.uncertainTitle");
    descText =
      entry.action === "reconcile"
        ? t("approval.result.reconciledNoJob", { state: stateText })
        : t("approval.result.uncertainDesc", { state: stateText });
    if (entry.runId) {
      const recBtn = el(
        "button",
        "btn btn-primary btn-sm",
        approvalState.busyKey === `reconcile:${entry.runId}` ? t("approval.busyBtn") : t("approval.reconcileBtn")
      );
      recBtn.type = "button";
      recBtn.disabled = isApprovalActionLocked();
      recBtn.addEventListener("click", () =>
        runReconcile(entry.runId, {
          projectId: entry.projectId,
          run_id: entry.runId,
          revision: entry.revision,
          hash: entry.hash
        })
      );
      extraActions.push(recBtn);
    }
  } else if (res.status === "interrupted") {
    diagClass = "conn-failed";
    titleText = t("approval.result.interruptedTitle");
    descText = t("approval.result.interruptedDesc");
    const refBtn = el("button", "btn btn-sm", t("approval.refreshBtn"));
    refBtn.type = "button";
    refBtn.addEventListener("click", () => refreshProjectData(projectList.selected, true));
    extraActions.push(refBtn);
  } else if (res.receipt_state === "not_submitted") {
    diagClass = "calc-failed";
    titleText = t("approval.result.notSubmittedTitle");
    descText = t("approval.result.notSubmittedDesc", { reason: approvalMessage(res) });
  } else if (res.status === "offline") {
    diagClass = "conn-failed";
    titleText = t("approval.result.offlineTitle");
    descText = t("approval.result.offlineDesc", { error: localizedError(res.error_key || "connection_unavailable") });
    if (approvalState.data?.connection?.id) {
      const connBtn = el("button", "btn btn-primary btn-sm", t("approval.connectTargetBtn"));
      connBtn.type = "button";
      connBtn.disabled = state.connecting;
      connBtn.addEventListener("click", () => connectTargetCluster(approvalState.data.connection.id));
      extraActions.push(connBtn);
    }
  } else {
    diagClass = "calc-failed";
    titleText = t("approval.result.rejectedTitle");
    descText = approvalMessage(res);
  }

  const box = el("div", `diagnosis-block ${diagClass}`);
  const head = el("div", "diagnosis-title-line");
  const titleGroup = el("div", "card-title-group");
  titleGroup.appendChild(el("h3", "diagnosis-headline", titleText));
  if (entry.runId) {
    titleGroup.appendChild(el("span", "pill pill-neutral mono", entry.runId));
  }
  const closeBtn = el("button", "btn btn-sm", t("approval.reviewModal.closeBtn"));
  closeBtn.type = "button";
  closeBtn.addEventListener("click", () => {
    approvalState.lastResult = null;
    renderApprovalCenter();
  });
  head.append(titleGroup, closeBtn);
  box.append(head, el("p", "diagnosis-desc", descText));

  if (extraActions.length) {
    const actRow = el("div", "item-row-actions");
    actRow.append(...extraActions);
    box.appendChild(actRow);
  }
  return box;
}

function receiptPillMeta(receiptState) {
  if (receiptState === "accepted") return { cls: "pill-success", key: "accepted" };
  if (receiptState === "unconfirmed") return { cls: "pill-warn", key: "unconfirmed" };
  if (receiptState === "not_submitted") return { cls: "pill-danger", key: "not_submitted" };
  if (receiptState === "no_receipt") return { cls: "pill-warn", key: "no_receipt" };
  if (receiptState === "not_attempted") return { cls: "pill-neutral", key: "not_attempted" };
  return { cls: "pill-warn", key: "unknown" };
}

function renderBatchResultCard(batchRes) {
  const results = Array.isArray(batchRes?.results) ? batchRes.results : [];
  const accepted = results.filter((r) => r.receipt_state === "accepted" && r.job_id).length;
  const mode = batchRes.mode;
  const diagClass = mode === "ok" ? "ok-state" : "conn-failed";

  const box = el("div", `diagnosis-block ${diagClass}`);
  const head = el("div", "diagnosis-title-line");
  const titleGroup = el("div", "card-title-group");
  const headline =
    mode === "ok"
      ? t("approval.batch.resultOkTitle", { accepted, total: results.length })
      : mode === "interrupted"
        ? t("approval.batch.resultInterruptedTitle")
        : t("approval.batch.resultStoppedTitle", { accepted, total: results.length });
  titleGroup.appendChild(el("h3", "diagnosis-headline", headline));
  if (batchRes.batchId) {
    titleGroup.appendChild(el("span", "pill pill-neutral mono", batchRes.batchId));
  }
  const closeBtn = el("button", "btn btn-sm", t("approval.reviewModal.closeBtn"));
  closeBtn.type = "button";
  closeBtn.addEventListener("click", () => {
    approvalState.lastBatchResult = null;
    renderApprovalCenter();
  });
  head.append(titleGroup, closeBtn);
  box.appendChild(head);

  if (mode === "interrupted") {
    box.appendChild(el("p", "diagnosis-desc", t("approval.batch.resultInterruptedDesc")));
  } else if (mode === "stopped") {
    box.appendChild(el("p", "diagnosis-desc", t("approval.batch.resultStoppedDesc")));
  }

  const wrap = el("div", "data-table-wrap");
  const table = el("table", "data-table");
  const hRow = table.createTHead().insertRow();
  for (const col of ["colRun", "colRev", "colJob", "colReceipt"]) {
    const th = el("th", "", t(`approval.batch.${col}`));
    th.scope = "col";
    hRow.appendChild(th);
  }
  const tbody = table.createTBody();
  for (const r of results) {
    const tr = tbody.insertRow();
    tr.append(el("td", "mono", r.run_id || ""), el("td", "mono", r.revision || ""));

    const jobTd = el("td", "mono");
    if (r.receipt_state === "accepted" && r.job_id) {
      const jBtn = el("button", "btn btn-subtle btn-sm mono", `#${r.job_id}`);
      jBtn.type = "button";
      jBtn.addEventListener("click", () => jumpToJobById(r.job_id));
      jobTd.appendChild(jBtn);
    } else {
      jobTd.textContent = "—";
    }
    tr.appendChild(jobTd);

    const stTd = el("td", "");
    const meta = receiptPillMeta(r.receipt_state);
    const stWrap = el("div", "item-row-actions");
    stWrap.appendChild(el("span", `pill ${meta.cls}`, t(`approval.batch.receipt.${meta.key}`)));
    if (r.receipt_state === "unconfirmed" && r.run_id) {
      const recBtn = el(
        "button",
        "btn btn-sm",
        approvalState.busyKey === `reconcile:${r.run_id}` ? t("approval.busyBtn") : t("approval.reconcileBtn")
      );
      recBtn.type = "button";
      recBtn.disabled = isApprovalActionLocked();
      recBtn.addEventListener("click", () =>
        runReconcile(r.run_id, {
          projectId: batchRes.projectId,
          run_id: r.run_id,
          revision: r.revision,
          hash: r.hash
        })
      );
      stWrap.appendChild(recBtn);
    }
    if (r.error_key) {
      stWrap.appendChild(el("span", "card-sub", localizedError(r.error_key)));
    }
    stTd.appendChild(stWrap);
    tr.appendChild(stTd);
  }
  wrap.appendChild(table);
  box.appendChild(wrap);
  return box;
}

function renderReturnDraftBox(rd) {
  const locked = isApprovalActionLocked();
  const box = el("div", "return-box");
  box.append(
    el("strong", "", `${t("approval.returnDraft.title")} · ${rd.runId} (${rd.revision})`),
    el("div", "card-sub", t("approval.returnDraft.hint"))
  );
  const ta = el("textarea", "return-textarea");
  ta.maxLength = 1000;
  ta.placeholder = t("approval.returnDraft.placeholder");
  ta.value = rd.reason || "";
  ta.disabled = rd.submitting || locked;
  ta.addEventListener("input", () => {
    rd.reason = ta.value;
    if (rd.error) rd.error = null;
  });
  box.appendChild(ta);

  if (rd.error) {
    box.appendChild(el("div", "notice-banner danger", rd.error));
  }

  const actions = el("div", "review-footer");
  const cancelBtn = el("button", "btn btn-sm", t("approval.returnDraft.cancelBtn"));
  cancelBtn.type = "button";
  cancelBtn.disabled = rd.submitting || locked;
  cancelBtn.addEventListener("click", () => {
    if (isApprovalActionLocked()) return;
    approvalState.returnDraft = null;
    renderApprovalCenter();
  });
  const confirmBtn = el(
    "button",
    "btn btn-danger btn-sm",
    rd.submitting ? t("approval.busyBtn") : t("approval.returnDraft.confirmBtn")
  );
  confirmBtn.type = "button";
  confirmBtn.disabled = rd.submitting || locked;
  confirmBtn.addEventListener("click", submitReturnDraft);
  actions.append(cancelBtn, confirmBtn);
  box.appendChild(actions);
  return box;
}

function renderInlineReviewPanel(apData) {
  const sess = approvalState.reviewSession;
  if (!sess) return null;
  const locked = isApprovalActionLocked();
  const { runInfo, reviewRes } = sess;
  const targetConn = reviewRes.connection || null;
  const targetActive = Boolean(targetConn && state.activeConnectionId === targetConn.id);
  const targetLabel = targetConn ? connectionLabel(targetConn) : t("approval.targetMissing");

  const panel = el("section", "review-panel");

  const head = el("div", "card-header");
  head.style.marginBottom = "0";
  const tGroup = el("div", "card-title-group");
  tGroup.append(
    el("h3", "card-title", t("approval.reviewModal.title")),
    el("span", "pill pill-neutral mono", t("approval.reviewModal.metaLine", {
      run: reviewRes.run_id,
      rev: reviewRes.revision,
      software: softwareDisplay(runInfo.software)
    }))
  );
  const backBtn = el("button", "btn btn-sm", t("approval.reviewModal.cancelBtn"));
  backBtn.type = "button";
  backBtn.disabled = locked;
  backBtn.addEventListener("click", () => {
    if (isApprovalActionLocked()) return;
    approvalState.reviewSession = null;
    renderApprovalCenter();
  });
  head.append(tGroup, backBtn);
  panel.appendChild(head);

  if (sess.stale) {
    const staleBar = el("div", "notice-banner danger");
    staleBar.appendChild(el("span", "", localizedError("approval_connection_changed")));
    const reBtn = el("button", "btn btn-primary btn-sm", t("approval.reviewSubmitBtn"));
    reBtn.type = "button";
    reBtn.disabled = locked;
    reBtn.addEventListener("click", () => {
      const fresh = (apData.pending || []).find((p) => p.run_id === runInfo.run_id);
      if (fresh) {
        openInlineFrozenReview({
          run_id: fresh.run_id,
          revision: fresh.current_rev,
          hash: fresh.review_hash,
          software: fresh.software || fresh.stage || runInfo.software || "",
          note: fresh.note || runInfo.note || ""
        });
      } else {
        approvalState.reviewSession = null;
        renderApprovalCenter();
      }
    });
    staleBar.appendChild(reBtn);
    panel.appendChild(staleBar);
  }

  if (runInfo.note) {
    panel.appendChild(el("div", "card-sub", simulationText(runInfo.note)));
  }

  // Target cluster check banner with 1-click connect when offline
  if (targetConn) {
    const banner = el("div", `notice-banner ${targetActive ? "info" : "warn"}`);
    banner.appendChild(
      el("span", "", targetActive
        ? t("approval.reviewModal.targetRow", { target: targetLabel })
        : `${t("approval.reviewModal.targetRow", { target: targetLabel })} · ${localizedError("approval_connection_required")}`)
    );
    if (!targetActive) {
      const connBtn = el("button", "btn btn-primary btn-sm", t("approval.connectTargetBtn"));
      connBtn.type = "button";
      connBtn.disabled = state.connecting || locked;
      connBtn.addEventListener("click", () => connectTargetCluster(targetConn.id));
      banner.appendChild(connBtn);
    }
    panel.appendChild(banner);
  } else {
    panel.appendChild(el("div", "notice-banner danger", t("approval.reviewModal.targetMissingWarn")));
  }

  // Pending questions
  if (Array.isArray(reviewRes.questions) && reviewRes.questions.length > 0) {
    const qBox = el("div", "notice-banner warn");
    const qInner = el("div", "");
    qInner.appendChild(el("strong", "", t("approval.reviewModal.questionsTitle")));
    const ul = el("ul", "");
    ul.style.margin = "4px 0 0";
    ul.style.paddingLeft = "18px";
    for (const q of reviewRes.questions) {
      ul.appendChild(el("li", "", simulationText(q)));
    }
    qInner.appendChild(ul);
    qBox.appendChild(qInner);
    panel.appendChild(qBox);
  }

  // Frozen Files with clean horizontal File Tabs
  const fileEntries = Object.entries(reviewRes.files || {});
  panel.appendChild(el("div", "field-label", t("approval.reviewModal.filesTitle")));
  if (!fileEntries.length) {
    panel.appendChild(el("div", "notice-banner neutral", t("approval.reviewModal.noFiles")));
  } else {
    if (!sess.activeFile || !Object.prototype.hasOwnProperty.call(reviewRes.files, sess.activeFile)) {
      sess.activeFile = fileEntries[0][0];
    }
    const tabs = el("div", "file-tabs");
    const pre = el("pre", "log-pre");
    pre.textContent = String(reviewRes.files[sess.activeFile] ?? "");

    for (const [fPath] of fileEntries) {
      const fBtn = el("button", `file-tab mono${fPath === sess.activeFile ? " active" : ""}`, fPath);
      fBtn.type = "button";
      fBtn.addEventListener("click", () => {
        sess.activeFile = fPath;
        tabs.querySelectorAll(".file-tab").forEach((b) => b.classList.toggle("active", b === fBtn));
        pre.textContent = String(reviewRes.files[fPath] ?? "");
      });
      tabs.appendChild(fBtn);
    }
    panel.append(tabs, pre);
  }

  // Collapsible Frozen SHA-256 & Verification Metadata (hidden by default)
  const techDet = el("details", "disclosure-panel");
  techDet.open = Boolean(sess.techOpen);
  techDet.addEventListener("toggle", () => {
    sess.techOpen = techDet.open;
  });
  const techSum = el("summary", "");
  const tLeft = el("span", "disclosure-left");
  tLeft.append(createChevronSvg(), el("span", "", t("approval.reviewModal.techSummary")));
  techSum.appendChild(tLeft);
  techDet.appendChild(techSum);
  const techBody = el("div", "disclosure-body");
  techBody.appendChild(el("div", "card-sub mono", `${t("approval.reviewModal.hashLabel")}: ${reviewRes.hash}`));
  techDet.appendChild(techBody);
  panel.appendChild(techDet);

  if (sess.inlineError) {
    panel.appendChild(el("div", "notice-banner danger", sess.inlineError));
  }

  // Explicit Confirmation Checkbox & Submit Footer
  let submitBtn = null;
  if (targetActive && !sess.stale) {
    const checkLabel = el("label", "confirm-check-box");
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = Boolean(sess.confirmed);
    cb.disabled = locked;
    cb.addEventListener("change", () => {
      if (isApprovalActionLocked()) {
        cb.checked = Boolean(sess.confirmed);
        return;
      }
      sess.confirmed = cb.checked;
      if (submitBtn) submitBtn.disabled = !targetActive || sess.stale || !sess.confirmed || isApprovalActionLocked();
    });
    checkLabel.append(
      cb,
      el("span", "", t("approval.reviewModal.confirmCheck", {
        rev: reviewRes.revision,
        target: targetLabel
      }))
    );
    panel.appendChild(checkLabel);
  }

  if (approvalState.returnDraft && approvalState.returnDraft.runId === reviewRes.run_id) {
    panel.appendChild(renderReturnDraftBox(approvalState.returnDraft));
  }

  const footer = el("div", "review-footer");
  const cancelBtn = el("button", "btn", t("approval.reviewModal.cancelBtn"));
  cancelBtn.type = "button";
  cancelBtn.disabled = locked;
  cancelBtn.addEventListener("click", () => {
    if (isApprovalActionLocked()) return;
    approvalState.reviewSession = null;
    approvalState.returnDraft = null;
    renderApprovalCenter();
  });

  const retBtn = el("button", "btn btn-danger", t("approval.returnDraft.btn"));
  retBtn.type = "button";
  retBtn.disabled = locked;
  retBtn.addEventListener("click", () => {
    openReturnDraftBox({
      run_id: reviewRes.run_id,
      revision: reviewRes.revision,
      hash: reviewRes.hash
    });
  });

  submitBtn = el("button", "btn btn-primary", sess.submitting ? t("approval.busyBtn") : t("approval.reviewModal.confirmBtn"));
  submitBtn.type = "button";
  submitBtn.disabled = !targetActive || sess.stale || !sess.confirmed || locked;
  submitBtn.addEventListener("click", submitReviewedDraft);

  footer.append(cancelBtn, retBtn, submitBtn);
  panel.appendChild(footer);

  return panel;
}

function renderBatchReviewPanel(apData) {
  const sess = approvalState.batchReviewSession;
  if (!sess) return null;
  const locked = isApprovalActionLocked();
  const { reviewRes } = sess;
  const items = Array.isArray(reviewRes.approval?.items) ? reviewRes.approval.items : [];
  const targetConn = reviewRes.connection || null;
  const targetActive = Boolean(targetConn && state.activeConnectionId === targetConn.id);
  const targetLabel = targetConn ? connectionLabel(targetConn) : t("approval.targetMissing");
  const policy = apData.policy || { status: "disabled" };
  const effPolicy = policyEffectiveStatus(policy);
  const canConfigurePolicy = ["disabled", "revoked", "expired"].includes(policy.status) || effPolicy === "expired";

  const panel = el("section", "review-panel");

  // Header
  const head = el("div", "card-header");
  head.style.marginBottom = "0";
  const tGroup = el("div", "card-title-group");
  tGroup.append(
    el("h3", "card-title", t("approval.batch.reviewTitle")),
    sess.batchId ? el("span", "pill pill-neutral mono", sess.batchId) : el("span", "", ""),
    sess.software ? el("span", "pill pill-accent", softwareDisplay(sess.software)) : el("span", "", ""),
    sess.purpose ? el("span", "pill pill-neutral", simulationText(sess.purpose)) : el("span", "", "")
  );
  const backBtn = el("button", "btn btn-sm", t("approval.reviewModal.cancelBtn"));
  backBtn.type = "button";
  backBtn.disabled = locked;
  backBtn.addEventListener("click", () => {
    if (isApprovalActionLocked()) return;
    approvalState.batchReviewSession = null;
    renderApprovalCenter();
  });
  head.append(tGroup, backBtn);
  panel.appendChild(head);

  // Stale Re-Review Banner (strictly enforces re-review on selection/order/version/project/connection change)
  if (sess.stale) {
    const staleBar = el("div", "notice-banner danger");
    staleBar.appendChild(el("span", "", t("approval.batch.staleBanner")));
    const reBtn = el("button", "btn btn-primary btn-sm", t("approval.batch.reReviewBtn"));
    reBtn.type = "button";
    reBtn.disabled = locked;
    reBtn.addEventListener("click", () => {
      const grp = (apData.groups || []).find((g) => g.group_id === sess.groupId);
      const selectedIds = sess.fromPolicyTab
        ? (grp?.run_ids?.length ? [grp.run_ids[0]] : [])
        : (approvalState.selectedByGroup[sess.groupId] || []);
      if (grp && selectedIds.length) {
        openBatchReview(grp, selectedIds, { openCoord: sess.coordOpen, fromPolicyTab: sess.fromPolicyTab });
      } else {
        approvalState.batchReviewSession = null;
        renderApprovalCenter();
      }
    });
    staleBar.appendChild(reBtn);
    panel.appendChild(staleBar);
  }

  // Target Cluster Banner
  if (targetConn) {
    const banner = el("div", `notice-banner ${targetActive ? "info" : "warn"}`);
    banner.appendChild(
      el("span", "", targetActive
        ? t("approval.reviewModal.targetRow", { target: targetLabel })
        : `${t("approval.reviewModal.targetRow", { target: targetLabel })} · ${localizedError("approval_connection_required")}`)
    );
    if (!targetActive) {
      const connBtn = el("button", "btn btn-primary btn-sm", t("approval.connectTargetBtn"));
      connBtn.type = "button";
      connBtn.disabled = state.connecting || locked;
      connBtn.addEventListener("click", () => connectTargetCluster(targetConn.id));
      banner.appendChild(connBtn);
    }
    panel.appendChild(banner);
  } else {
    panel.appendChild(el("div", "notice-banner danger", t("approval.reviewModal.targetMissingWarn")));
  }

  // Common Settings & Resources KV Grid
  const kv = el("div", "tech-kv-grid");
  const kvRows = [
    [t("approval.batch.resourcesLabel"), formatResourceSummary(reviewRes.resources), true],
    [t("approval.batch.coordPathLabel"), `${reviewRes.coordinate_path || "—"} (${t("approval.batch.atomsCount", { count: reviewRes.atom_count ?? 0 })})`, true]
  ];
  for (const [k, v] of Object.entries(sess.settings || {})) {
    kvRows.push([batchFieldLabel(k), oneLineValue(v), true]);
  }
  for (const [k, v, isMono] of kvRows) {
    const r = el("div", "tech-kv");
    r.append(el("span", "tech-k", k), el("span", `tech-v${isMono ? " mono" : ""}`, v));
    kv.appendChild(r);
  }
  panel.appendChild(kv);

  // Selected Members (ordered)
  panel.appendChild(el("div", "field-label", t("approval.batch.selectedMembersLabel", { count: items.length })));
  const chipsRow = el("div", "member-chips-row");
  for (const item of items) {
    chipsRow.appendChild(el("span", "pill pill-neutral mono", `${item.run_id} · ${item.revision}`));
  }
  panel.appendChild(chipsRow);

  // Representative Sample Frozen Files
  const fileEntries = Object.entries(reviewRes.files || {});
  panel.appendChild(el("div", "field-label", t("approval.batch.sampleFileLabel", { run: reviewRes.sample_run_id || items[0]?.run_id || "" })));
  if (!fileEntries.length) {
    panel.appendChild(el("div", "notice-banner neutral", t("approval.reviewModal.noFiles")));
  } else {
    if (!sess.activeFile || !Object.prototype.hasOwnProperty.call(reviewRes.files, sess.activeFile)) {
      sess.activeFile = fileEntries[0][0];
    }
    const tabs = el("div", "file-tabs");
    const pre = el("pre", "log-pre");
    pre.textContent = String(reviewRes.files[sess.activeFile] ?? "");

    for (const [fPath] of fileEntries) {
      const fBtn = el("button", `file-tab mono${fPath === sess.activeFile ? " active" : ""}`, fPath);
      fBtn.type = "button";
      fBtn.addEventListener("click", () => {
        sess.activeFile = fPath;
        tabs.querySelectorAll(".file-tab").forEach((b) => b.classList.toggle("active", b === fBtn));
        pre.textContent = String(reviewRes.files[fPath] ?? "");
      });
      tabs.appendChild(fBtn);
    }
    panel.append(tabs, pre);
  }

  if (sess.inlineError) {
    panel.appendChild(el("div", "notice-banner danger", sess.inlineError));
  }

  // Action Block 1 (Primary): Submit Currently Selected N Tasks
  const submitBox = el("div", "action-split-box");
  submitBox.append(
    el("strong", "", t("approval.batch.submitSectionTitle", { count: items.length })),
    el("div", "card-sub", t("approval.batch.submitSectionSub"))
  );

  let submitBtn = null;
  if (targetActive && !sess.stale) {
    const checkLabel = el("label", "confirm-check-box");
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.checked = Boolean(sess.confirmed);
    cb.disabled = locked;
    cb.addEventListener("change", () => {
      if (isApprovalActionLocked()) {
        cb.checked = Boolean(sess.confirmed);
        return;
      }
      sess.confirmed = cb.checked;
      if (submitBtn) submitBtn.disabled = !targetActive || sess.stale || !sess.confirmed || isApprovalActionLocked();
    });
    checkLabel.append(
      cb,
      el("span", "", t("approval.batch.submitConfirmCheck", { count: items.length, target: targetLabel }))
    );
    submitBox.appendChild(checkLabel);
  }

  const submitFooter = el("div", "review-footer");
  submitBtn = el(
    "button",
    "btn btn-primary",
    sess.submitting ? t("approval.busyBtn") : t("approval.batch.submitConfirmBtn", { count: items.length })
  );
  submitBtn.type = "button";
  submitBtn.disabled = !targetActive || sess.stale || !sess.confirmed || locked;
  submitBtn.addEventListener("click", submitBatchApproval);
  submitFooter.appendChild(submitBtn);
  submitBox.appendChild(submitFooter);
  panel.appendChild(submitBox);

  // Action Block 2 (Optional): Authorize Future Coordinate-Only Submissions (Agent-triggered only!)
  const coordDet = el("details", "disclosure-panel");
  coordDet.open = Boolean(sess.coordOpen);
  coordDet.addEventListener("toggle", () => {
    sess.coordOpen = coordDet.open;
  });
  const cSum = el("summary", "");
  const cLeft = el("span", "disclosure-left");
  cLeft.append(createChevronSvg(), el("span", "", t("approval.batch.coordSectionTitle")));
  cSum.appendChild(cLeft);
  coordDet.appendChild(cSum);

  const cBody = el("div", "disclosure-body");
  cBody.appendChild(el("div", "card-sub", t("approval.batch.coordSectionSub")));
  if (!canConfigurePolicy) {
    cBody.appendChild(el("div", "notice-banner warn", t("approval.batch.coordActiveNote")));
  } else {
    const formGrid = el("div", "builder-form-grid");
    const maxField = el("label", "field-stack");
    maxField.appendChild(el("span", "field-label", t("approval.batch.coordMaxLabel")));
    const maxInput = el("input", "builder-input mono");
    maxInput.type = "number";
    maxInput.min = "1";
    maxInput.max = "100";
    maxInput.step = "1";
    maxInput.value = String(sess.coordMax || "10");
    maxInput.disabled = locked;
    maxInput.addEventListener("input", () => { sess.coordMax = maxInput.value; });
    maxField.appendChild(maxInput);

    const hoursField = el("label", "field-stack");
    hoursField.appendChild(el("span", "field-label", t("approval.batch.coordHoursLabel")));
    const hoursInput = el("input", "builder-input mono");
    hoursInput.type = "number";
    hoursInput.min = "1";
    hoursInput.max = "168";
    hoursInput.step = "any";
    hoursInput.value = String(sess.coordHours || "24");
    hoursInput.disabled = locked;
    hoursInput.addEventListener("input", () => { sess.coordHours = hoursInput.value; });
    hoursField.appendChild(hoursInput);

    formGrid.append(maxField, hoursField);
    cBody.appendChild(formGrid);

    const coordFooter = el("div", "review-footer");
    const coordBtn = el(
      "button",
      "btn btn-sm",
      sess.coordSubmitting ? t("approval.busyBtn") : t("approval.batch.coordEnableBtn")
    );
    coordBtn.type = "button";
    coordBtn.disabled = !targetActive || sess.stale || locked;
    coordBtn.addEventListener("click", submitEnableCoordinates);
    coordFooter.appendChild(coordBtn);
    cBody.appendChild(coordFooter);
  }
  coordDet.appendChild(cBody);
  panel.appendChild(coordDet);

  return panel;
}

function renderCenterPendingTab(container, apData) {
  if (approvalState.lastBatchResult && approvalState.lastBatchResult.projectId === projectList.selected) {
    container.appendChild(renderBatchResultCard(approvalState.lastBatchResult));
  }
  if (approvalState.lastResult && approvalState.lastResult.projectId === projectList.selected) {
    container.appendChild(renderApprovalResultCard(approvalState.lastResult));
  }

  // Spacious Inline Batch Review Panel
  if (approvalState.batchReviewSession && approvalState.batchReviewSession.projectId === projectList.selected) {
    container.appendChild(renderBatchReviewPanel(apData));
    return;
  }

  // Spacious Inline Single Frozen Draft Review Panel
  if (approvalState.reviewSession && approvalState.reviewSession.projectId === projectList.selected) {
    container.appendChild(renderInlineReviewPanel(apData));
    return;
  }

  const pending = Array.isArray(apData.pending) ? apData.pending : [];
  const groups = Array.isArray(apData.groups) ? apData.groups : [];
  if (!pending.length) {
    const empty = el("section", "state-card");
    empty.append(
      el("h3", "state-title", t("approval.pendingEmpty")),
      el("p", "state-desc", t("approval.pendingEmptyHint"))
    );
    const btnRow = el("div", "item-row-actions");
    const hBtn = el("button", "btn btn-sm", t("approval.tabs.history"));
    hBtn.type = "button";
    hBtn.addEventListener("click", () => {
      approvalState.activeTab = "history";
      renderApprovalCenter();
    });
    const pBtn = el("button", "btn btn-sm", t("approval.tabs.policy"));
    pBtn.type = "button";
    pBtn.addEventListener("click", () => {
      approvalState.activeTab = "policy";
      renderApprovalCenter();
    });
    btnRow.append(hBtn, pBtn);
    empty.appendChild(btnRow);
    container.appendChild(empty);
    return;
  }

  const locked = isApprovalActionLocked();
  const byRunId = new Map(pending.map((p) => [p.run_id, p]));
  const targetActive = Boolean(apData.connection && state.activeConnectionId === apData.connection.id);
  const policy = apData.policy || { status: "disabled" };
  const policyEff = policyEffectiveStatus(policy);
  const hasLegacyAutoRule = policyEff === "enabled" && (policy.rules || []).some((r) => !r.coordinate_group && r.status === "enabled");

  if (!targetActive && apData.connection) {
    const warn = el("div", "notice-banner warn");
    warn.appendChild(el("span", "", localizedError("approval_connection_required")));
    const connBtn = el("button", "btn btn-primary btn-sm", t("approval.connectTargetBtn"));
    connBtn.type = "button";
    connBtn.disabled = state.connecting || locked;
    connBtn.addEventListener("click", () => connectTargetCluster(apData.connection.id));
    warn.appendChild(connBtn);
    container.appendChild(warn);
  }

  // 1. Primary: Batch Approval Section (grouped strictly by server batch_id & group_id)
  if (groups.length > 0) {
    const batchHeader = el("div", "card-header");
    batchHeader.style.marginBottom = "0";
    const bhLeft = el("div", "card-title-group");
    bhLeft.appendChild(el("h3", "card-title", t("approval.batch.sectionTitle")));
    batchHeader.append(bhLeft, el("span", "card-sub", t("approval.batch.sectionSub")));
    container.appendChild(batchHeader);

    const byBatch = new Map();
    for (const g of groups) {
      const bKey = g.batch_id || g.group_id;
      if (!byBatch.has(bKey)) byBatch.set(bKey, []);
      byBatch.get(bKey).push(g);
    }

    const batchStack = el("div", "batch-stack");
    for (const [batchId, batchGroups] of byBatch.entries()) {
      // Order majority / non-variant groups before variant groups within the same batch
      const ordered = [...batchGroups].sort((a, b) => {
        if (Boolean(a.compare_to) !== Boolean(b.compare_to)) return a.compare_to ? 1 : -1;
        return (b.run_ids?.length || 0) - (a.run_ids?.length || 0);
      });
      const first = ordered[0];
      const totalInBatch = ordered.reduce((sum, g) => sum + (g.run_ids?.length || 0), 0);

      const bCard = el("section", "batch-section-card");
      const bHead = el("div", "card-header");
      bHead.style.marginBottom = "0";
      const bTitle = el("div", "card-title-group");
      bTitle.append(
        el("strong", "mono", batchId),
        el("span", "pill pill-accent", softwareDisplay(first.software)),
        first.purpose ? el("span", "pill pill-neutral", simulationText(first.purpose)) : el("span", "", ""),
        el("span", "card-sub", t("approval.batch.batchCount", { count: totalInBatch }))
      );
      bHead.appendChild(bTitle);
      if (ordered.length > 1) {
        bHead.appendChild(el("span", "pill pill-warn", t("approval.batch.splitBatchNote", { groups: ordered.length })));
      }
      bCard.appendChild(bHead);

      const gList = el("div", "batch-groups-list");
      for (const g of ordered) {
        const isVariant = Boolean(g.compare_to);
        const runIds = Array.isArray(g.run_ids) ? g.run_ids : [];
        const selectedIds = Array.isArray(approvalState.selectedByGroup[g.group_id])
          ? approvalState.selectedByGroup[g.group_id]
          : [];
        const selectedSet = new Set(selectedIds);

        const gCard = el("div", `batch-group-card${isVariant ? " is-variant" : ""}`);
        gCard.dataset.groupId = g.group_id;

        const gHead = el("div", "batch-group-head");
        const gLeft = el("div", "card-title-group");
        gLeft.append(
          el(
            "span",
            `pill ${isVariant ? "pill-warn" : "pill-accent"}`,
            t(isVariant ? "approval.batch.diffGroupBadge" : "approval.batch.sameGroupBadge", { count: runIds.length })
          ),
          el("span", "card-sub mono", t("approval.batch.selectedCount", { selected: selectedIds.length, total: runIds.length }))
        );

        const gActions = el("div", "item-row-actions");
        const selAllBtn = el("button", "btn btn-subtle btn-sm", t("approval.batch.selectAll"));
        selAllBtn.type = "button";
        selAllBtn.disabled = locked || selectedIds.length === runIds.length;
        selAllBtn.addEventListener("click", () => {
          if (isApprovalActionLocked()) return;
          approvalState.selectedByGroup[g.group_id] = [...runIds];
          approvalState.selectionSeq++;
          renderApprovalCenter();
        });

        const clearBtn = el("button", "btn btn-subtle btn-sm", t("approval.batch.clearAll"));
        clearBtn.type = "button";
        clearBtn.disabled = locked || selectedIds.length === 0;
        clearBtn.addEventListener("click", () => {
          if (isApprovalActionLocked()) return;
          approvalState.selectedByGroup[g.group_id] = [];
          approvalState.selectionSeq++;
          renderApprovalCenter();
        });

        const reviewBatchBtn = el(
          "button",
          `btn btn-sm ${isVariant ? "" : "btn-primary"}`.trim(),
          approvalState.busyKey === `batch_review:${g.group_id}`
            ? t("approval.busyBtn")
            : t("approval.batch.reviewSelectedBtn", { count: selectedIds.length })
        );
        reviewBatchBtn.type = "button";
        reviewBatchBtn.disabled = selectedIds.length === 0 || locked;
        reviewBatchBtn.addEventListener("click", () => openBatchReview(g, selectedIds));

        gActions.append(selAllBtn, clearBtn, reviewBatchBtn);
        gHead.append(gLeft, gActions);
        gCard.appendChild(gHead);

        // Resources & Geometry Metadata Line
        const metaLine = el("div", "batch-meta-line mono");
        metaLine.append(
          el("span", "", `${t("approval.batch.resourcesLabel")}: ${formatResourceSummary(g.resources)}`),
          el("span", "", "\u00b7"),
          el("span", "", `${t("approval.batch.coordPathLabel")}: ${g.coordinate_path || "—"}`),
          el("span", "", "\u00b7"),
          el("span", "", t("approval.batch.atomsCount", { count: g.atom_count ?? 0 }))
        );
        gCard.appendChild(metaLine);

        // Common Settings Chips (server-parsed fields only, zero hardcoding)
        const settingEntries = Object.entries(g.settings || {});
        if (settingEntries.length > 0) {
          const strip = el("div", "batch-settings-strip");
          for (const [sKey, sVal] of settingEntries) {
            const chip = el("span", "setting-chip");
            chip.append(
              el("span", "setting-chip-k", `${batchFieldLabel(sKey)}:`),
              el("span", "mono", oneLineValue(sVal))
            );
            strip.appendChild(chip);
          }
          gCard.appendChild(strip);
        }

        // Server-verified differences from batch majority (never guessed!)
        if (isVariant) {
          const changes = Array.isArray(g.changes) ? g.changes : [];
          const diffBox = el("div", "batch-diff-box");
          diffBox.appendChild(el("div", "field-label", t("approval.batch.changesHeading")));
          if (changes.length > 0) {
            for (const ch of changes) {
              const dRow = el("div", "batch-diff-row");
              dRow.append(
                el("span", "batch-diff-field", `${batchFieldLabel(ch.field)}:`),
                el("span", "batch-diff-before mono", oneLineValue(ch.before)),
                el("span", "", "\u2192"),
                el("span", "batch-diff-after mono", oneLineValue(ch.after))
              );
              diffBox.appendChild(dRow);
            }
          } else {
            diffBox.appendChild(el("div", "card-sub", t("approval.batch.unparsedDiffNote")));
          }
          gCard.appendChild(diffBox);
        }

        // Expandable Members List with Individual Checkboxes + Single Review / Return
        const mDet = el("details", "batch-members-disclosure");
        mDet.open = Boolean(approvalState.groupFoldState[g.group_id]);
        mDet.addEventListener("toggle", () => {
          approvalState.groupFoldState[g.group_id] = mDet.open;
        });
        const mSum = el("summary", "");
        const mLeft = el("span", "disclosure-left");
        mLeft.append(createChevronSvg(), el("span", "", t("approval.batch.membersToggle", { count: runIds.length })));
        mSum.appendChild(mLeft);
        mDet.appendChild(mSum);

        const mList = el("div", "batch-member-list");
        for (const rid of runIds) {
          const pRow = byRunId.get(rid);
          if (!pRow) continue;
          const mRow = el("div", "batch-member-row");

          const lbl = el("label", "member-check-label");
          const cb = document.createElement("input");
          cb.type = "checkbox";
          cb.checked = selectedSet.has(rid);
          cb.disabled = locked;
          cb.addEventListener("change", () => {
            if (isApprovalActionLocked()) {
              cb.checked = selectedSet.has(rid);
              return;
            }
            const cur = new Set(approvalState.selectedByGroup[g.group_id] || []);
            if (cb.checked) cur.add(rid);
            else cur.delete(rid);
            approvalState.selectedByGroup[g.group_id] = runIds.filter((id) => cur.has(id));
            approvalState.selectionSeq++;
            renderApprovalCenter();
          });
          lbl.append(
            cb,
            el("strong", "mono", pRow.run_id),
            el("span", "pill pill-neutral mono", pRow.current_rev || ""),
            pRow.note ? el("span", "card-sub", simulationText(pRow.note)) : el("span", "", "")
          );

          const mActions = el("div", "item-row-actions");
          const singleBtn = el("button", "btn btn-subtle btn-sm", t("approval.batch.singleReviewBtn"));
          singleBtn.type = "button";
          singleBtn.disabled = locked;
          singleBtn.addEventListener("click", () =>
            openInlineFrozenReview({
              run_id: pRow.run_id,
              revision: pRow.current_rev,
              hash: pRow.review_hash,
              software: pRow.software || pRow.stage || "",
              note: pRow.note || ""
            })
          );

          const retBtn = el("button", "btn btn-subtle btn-sm", t("approval.returnDraft.btn"));
          retBtn.type = "button";
          retBtn.disabled = locked;
          retBtn.addEventListener("click", () => openReturnDraftBox(pRow));

          mActions.append(singleBtn, retBtn);
          mRow.append(lbl, mActions);
          mList.appendChild(mRow);

          if (approvalState.returnDraft && approvalState.returnDraft.runId === pRow.run_id) {
            const wrapRet = el("div", "");
            wrapRet.style.padding = "0 10px 10px";
            wrapRet.appendChild(renderReturnDraftBox(approvalState.returnDraft));
            mList.appendChild(wrapRet);
          }
        }
        mDet.appendChild(mList);
        gCard.appendChild(mDet);
        gList.appendChild(gCard);
      }
      bCard.appendChild(gList);
      batchStack.appendChild(bCard);
    }
    container.appendChild(batchStack);
  }

  // 2. Secondary: Unbatched Single-Item Pending & Receipt Reconciliation
  const unbatched = pending.filter((row) => !row.group_id);
  if (unbatched.length > 0) {
    const card = el("section", "card");
    const head = el("div", "card-header");
    head.append(
      el("h3", "card-title", t("approval.batch.singleSectionTitle", { count: unbatched.length })),
      el("span", "card-sub", t("approval.batch.singleSectionSub"))
    );
    card.appendChild(head);

    const list = el("div", "item-list");
    for (const run of unbatched) {
      const needsReconcile = run.workflow_code === "SUBMITTING" || run.workflow_code === "SUBMIT_UNKNOWN";
      const row = el("div", "item-row");
      const main = el("div", "item-row-main");

      const tLine = el("div", "item-row-title-line");
      tLine.append(
        el("span", "item-row-title mono", run.run_id),
        el("span", "pill pill-neutral", softwareDisplay(run.software || run.stage || "")),
        el("span", "pill pill-neutral mono", run.current_rev || ""),
        el("span", `pill ${workflowPillClass(run.workflow_code)}`, workflowLabel(run.workflow_code))
      );
      if (Array.isArray(run.questions) && run.questions.length > 0) {
        tLine.appendChild(el("span", "pill pill-warn", t("approval.questionsBadge", { count: run.questions.length })));
      }
      main.appendChild(tLine);

      const metaBits = [];
      if (run.note) metaBits.push(simulationText(run.note));
      if (run.resources) metaBits.push(formatResourceSummary(run.resources));
      if (metaBits.length) {
        main.appendChild(el("div", "item-row-meta", metaBits.join(" · ")));
      }
      if (needsReconcile) {
        main.appendChild(el("div", "item-row-meta", t("approval.reconcileHint")));
      }

      const actions = el("div", "item-row-actions");
      if (needsReconcile) {
        const recBtn = el(
          "button",
          "btn btn-primary btn-sm",
          approvalState.busyKey === `reconcile:${run.run_id}` ? t("approval.busyBtn") : t("approval.reconcileBtn")
        );
        recBtn.type = "button";
        recBtn.disabled = !targetActive || locked;
        recBtn.addEventListener("click", () =>
          runReconcile(run.run_id, {
            projectId: projectList.selected,
            run_id: run.run_id,
            revision: run.current_rev,
            hash: run.review_hash
          })
        );
        actions.appendChild(recBtn);
      } else {
        const revBtn = el(
          "button",
          "btn btn-primary btn-sm",
          approvalState.busyKey === `review:${run.run_id}` ? t("approval.busyBtn") : t("approval.reviewSubmitBtn")
        );
        revBtn.type = "button";
        revBtn.disabled = locked;
        revBtn.addEventListener("click", () =>
          openInlineFrozenReview({
            run_id: run.run_id,
            revision: run.current_rev,
            hash: run.review_hash,
            software: run.software || run.stage || "",
            note: run.note || ""
          })
        );
        actions.appendChild(revBtn);

        const retBtn = el("button", "btn btn-sm", t("approval.returnDraft.btn"));
        retBtn.type = "button";
        retBtn.disabled = locked;
        retBtn.addEventListener("click", () => openReturnDraftBox(run));
        actions.appendChild(retBtn);

        if (hasLegacyAutoRule) {
          const autoBtn = el(
            "button",
            "btn btn-sm",
            approvalState.busyKey === `auto:${run.run_id}` ? t("approval.busyBtn") : t("approval.autoSubmitBtn")
          );
          autoBtn.type = "button";
          autoBtn.disabled = !targetActive || locked;
          autoBtn.addEventListener("click", () => runSubmitAuto(run));
          actions.appendChild(autoBtn);
        }
      }

      row.append(main, actions);
      list.appendChild(row);

      if (approvalState.returnDraft && approvalState.returnDraft.runId === run.run_id) {
        list.appendChild(renderReturnDraftBox(approvalState.returnDraft));
      }
    }

    card.appendChild(list);
    container.appendChild(card);
  }
}

function decisionPillClass(decision) {
  if (decision === "batch" || decision === "manual") return "pill-accent";
  if (decision === "auto") return "pill-success";
  if (decision === "returned") return "pill-warn";
  return "pill-neutral";
}

function renderCenterHistoryTab(container, apData) {
  const historyRows = Array.isArray(apData.history) ? apData.history : [];
  const policyEvents = Array.isArray(apData.policy?.events) ? [...apData.policy.events].reverse() : [];

  // 1. Persistent Per-Run Approval Decisions & Job Receipts (Offline Readable)
  const histCard = el("section", "card");
  const hHead = el("div", "card-header");
  const hTitle = el("div", "card-title-group");
  hTitle.append(
    el("h3", "card-title", t("approval.history.persistentTitle", { count: historyRows.length })),
    el("span", "pill pill-neutral", t("approval.history.offlineAvailableTag"))
  );
  hHead.appendChild(hTitle);
  histCard.appendChild(hHead);

  if (!historyRows.length) {
    histCard.appendChild(el("div", "card-sub", t("approval.history.persistentEmpty")));
  } else {
    const wrap = el("div", "data-table-wrap");
    const table = el("table", "data-table");
    const hRow = table.createTHead().insertRow();
    for (const col of ["colTime", "colDecision", "colRun", "colDetail", "colReceipt"]) {
      const th = el("th", "", t(`approval.history.${col}`));
      th.scope = "col";
      hRow.appendChild(th);
    }
    const tbody = table.createTBody();
    for (const item of historyRows) {
      const tr = tbody.insertRow();
      tr.appendChild(el("td", "mono", formatTimestamp(item.at)));

      const decTd = el("td", "");
      const decKey = `approval.history.decision.${item.decision || "manual"}`;
      const decText = t(decKey) === decKey ? String(item.decision || "") : t(decKey);
      decTd.appendChild(el("span", `pill ${decisionPillClass(item.decision)}`, decText));
      tr.appendChild(decTd);

      tr.appendChild(el("td", "mono", item.revision ? `${item.run_id} · ${item.revision}` : item.run_id));

      const detailTd = el("td", "");
      const detailParts = [];
      if (item.decision === "returned" && item.reason) {
        detailParts.push(simulationText(item.reason));
      } else {
        if (item.group_id) detailParts.push(t("approval.history.groupTag", { id: String(item.group_id).slice(0, 8) }));
        if (item.rule_id) detailParts.push(t("approval.history.ruleTag", { id: item.rule_id }));
      }
      detailTd.textContent = detailParts.length ? detailParts.join(" · ") : "—";
      tr.appendChild(detailTd);

      const recTd = el("td", "");
      if (item.decision === "returned" || !item.receipt_state) {
        recTd.textContent = "—";
      } else {
        const recWrap = el("div", "item-row-actions");
        const meta = receiptPillMeta(item.receipt_state);
        const recKey = `approval.history.receipt.${item.receipt_state}`;
        const recLabel = t(recKey) === recKey ? String(item.receipt_state) : t(recKey);
        recWrap.appendChild(el("span", `pill ${meta.cls}`, recLabel));
        if (item.receipt_state === "accepted" && item.job_id) {
          const jBtn = el("button", "btn btn-subtle btn-sm mono", `#${item.job_id}`);
          jBtn.type = "button";
          jBtn.addEventListener("click", () => jumpToJobById(item.job_id));
          recWrap.appendChild(jBtn);
        }
        recTd.appendChild(recWrap);
      }
      tr.appendChild(recTd);
    }
    wrap.appendChild(table);
    histCard.appendChild(wrap);
  }
  container.appendChild(histCard);

  // 2. Persistent Policy Lifecycle Audit Log
  const auditCard = el("section", "card");
  const aHead = el("div", "card-header");
  aHead.appendChild(el("h3", "card-title", t("approval.history.policyAuditTitle", { count: policyEvents.length })));
  auditCard.appendChild(aHead);

  if (!policyEvents.length) {
    auditCard.appendChild(el("div", "card-sub", t("approval.history.policyAuditEmpty")));
  } else {
    const list = el("div", "item-list");
    for (const ev of policyEvents) {
      const row = el("div", "item-row");
      const main = el("div", "item-row-main");
      const actKey = `approval.policy.eventAction.${ev.action}`;
      const actLabel = t(actKey) === actKey ? String(ev.action || "") : t(actKey);
      const tLine = el("div", "item-row-title-line");
      tLine.append(
        el("span", "item-row-title", actLabel),
        el("span", "pill pill-neutral mono", ev.rule_id
          ? t("approval.policy.eventScopeRule", { rule: ev.rule_id })
          : t("approval.policy.eventScopeProject"))
      );
      main.appendChild(tLine);
      if (ev.action === "enable" && ev.max_submissions && ev.expires_at) {
        main.appendChild(el("div", "item-row-meta", t("approval.policy.eventEnableMeta", {
          max: ev.max_submissions,
          count: Array.isArray(ev.rules) ? ev.rules.length : 0,
          time: formatTimestamp(ev.expires_at)
        })));
      }
      row.append(main, el("span", "card-sub mono", formatTimestamp(ev.at)));
      list.appendChild(row);
    }
    auditCard.appendChild(list);
  }
  container.appendChild(auditCard);
}

function renderInlinePolicyBuilder(container, apData) {
  const projectId = projectList.selected;
  const templates = Array.isArray(apData.templates) ? apData.templates : [];
  let maxSubInput = null;
  let validHoursInput = null;
  let errorSlot = null;
  let confirmBtn = null;
  let builderBusy = false;
  const templateBindings = [];

  const card = el("section", "review-panel");
  const head = el("div", "card-header");
  head.style.marginBottom = "0";
  head.appendChild(el("h3", "card-title", t("approval.builder.title")));
  const cancelTop = el("button", "btn btn-sm", t("approval.builder.cancelBtn"));
  cancelTop.type = "button";
  cancelTop.disabled = isApprovalActionLocked();
  cancelTop.addEventListener("click", () => {
    if (builderBusy || isApprovalActionLocked()) return;
    approvalState.builderOpen = false;
    renderApprovalCenter();
  });
  head.appendChild(cancelTop);
  card.appendChild(head);

  card.appendChild(el("div", "card-sub", t("approval.builder.subtitle")));

  if (!templates.length) {
    card.appendChild(el("div", "notice-banner neutral", t("approval.builder.noTemplates")));
    container.appendChild(card);
    return;
  }

  // Shared Quota & Validity
  card.appendChild(el("div", "field-label", t("approval.builder.sharedTitle")));
  const sharedGrid = el("div", "builder-form-grid");

  const maxField = el("label", "field-stack");
  maxField.appendChild(el("span", "field-label", t("approval.builder.maxSubLabel")));
  maxSubInput = el("input", "builder-input mono");
  maxSubInput.type = "number";
  maxSubInput.min = "1";
  maxSubInput.max = "100";
  maxSubInput.step = "1";
  maxSubInput.value = "5";
  maxField.appendChild(maxSubInput);

  const hoursField = el("label", "field-stack");
  hoursField.appendChild(el("span", "field-label", t("approval.builder.validHoursLabel")));
  validHoursInput = el("input", "builder-input mono");
  validHoursInput.type = "number";
  validHoursInput.min = "1";
  validHoursInput.max = "168";
  validHoursInput.step = "any";
  validHoursInput.value = "12";
  hoursField.appendChild(validHoursInput);

  sharedGrid.append(maxField, hoursField);
  card.appendChild(sharedGrid);

  // Template Picker List
  card.appendChild(el("div", "field-label", t("approval.builder.templatesTitle")));
  const pickList = el("div", "template-pick-list");

  for (const tpl of templates) {
    const item = el("div", "template-pick-item");
    const tHead = el("label", "template-pick-head");
    const selectCheck = document.createElement("input");
    selectCheck.type = "checkbox";

    const headInfo = el("div", "");
    const titleLine = el("div", "item-row-title-line");
    titleLine.append(
      el("span", "pill pill-accent", softwareDisplay(tpl.program)),
      el("strong", "mono", tpl.template_run_id),
      el("span", "pill pill-neutral mono", tpl.revision)
    );
    headInfo.appendChild(titleLine);
    if (tpl.note) headInfo.appendChild(el("div", "card-sub", simulationText(tpl.note)));
    tHead.append(selectCheck, headInfo);
    item.appendChild(tHead);

    const cfg = el("div", "template-pick-config");
    cfg.hidden = true;

    const lim = tpl.limits || {};
    cfg.appendChild(
      el("div", "card-sub mono", t("approval.builder.frozenMeta", {
        partitions: (tpl.partitions || []).join(", "),
        cpus: lim.max_cpus_per_task,
        mem: lim.max_mem_gb,
        wall: lim.max_walltime_hours,
        arr: lim.max_array_tasks
      }))
    );

    const coordChecks = [];
    if (Array.isArray(tpl.coordinate_paths) && tpl.coordinate_paths.length > 0) {
      cfg.appendChild(el("span", "field-label", t("approval.builder.coordsHeading")));
      for (const cpath of tpl.coordinate_paths) {
        const cLabel = el("label", "template-pick-head");
        const cBox = document.createElement("input");
        cBox.type = "checkbox";
        cLabel.append(cBox, el("span", "mono", t("approval.builder.allowCoord", { path: cpath })));
        cfg.appendChild(cLabel);
        coordChecks.push({ path: cpath, checkbox: cBox });
      }
    }

    const scienceBindings = [];
    const sciList = Array.isArray(tpl.science) ? tpl.science : [];
    if (sciList.length > 0) {
      cfg.appendChild(el("span", "field-label", t("approval.builder.scienceHeading")));
      for (const field of sciList) {
        const sBoxWrap = el("div", "science-field-box");
        const sHead = el("label", "template-pick-head");
        const sBox = document.createElement("input");
        sBox.type = "checkbox";
        const sInfo = el("div", "");
        sInfo.append(
          el("strong", "", scienceFieldLabel(field.label_key, field.id)),
          el("span", "card-sub mono", ` · ${field.path} · ${t("approval.builder.templateVal", { value: field.value })}`)
        );
        sHead.append(sBox, sInfo);
        sBoxWrap.appendChild(sHead);

        const controls = el("div", "");
        controls.hidden = true;
        let minInput = null;
        let maxInput = null;
        let choicesInput = null;

        if (field.kind === "range") {
          const rangeGrid = el("div", "builder-form-grid");
          const minWrap = el("label", "field-stack");
          minWrap.appendChild(el("span", "field-label", t("approval.builder.minLabel")));
          minInput = el("input", "builder-input mono");
          minInput.type = "number";
          minInput.step = "any";
          minInput.value = String(field.value);
          minWrap.appendChild(minInput);

          const maxWrap = el("label", "field-stack");
          maxWrap.appendChild(el("span", "field-label", t("approval.builder.maxLabel")));
          maxInput = el("input", "builder-input mono");
          maxInput.type = "number";
          maxInput.step = "any";
          maxInput.value = String(field.value);
          maxWrap.appendChild(maxInput);

          rangeGrid.append(minWrap, maxWrap);
          controls.appendChild(rangeGrid);
        } else {
          const chWrap = el("label", "field-stack");
          chWrap.appendChild(el("span", "field-label", t("approval.builder.choicesLabel")));
          choicesInput = el("input", "builder-input mono");
          choicesInput.type = "text";
          choicesInput.value = String(field.value);
          chWrap.appendChild(choicesInput);
          controls.appendChild(chWrap);
        }

        sBox.addEventListener("change", () => {
          controls.hidden = !sBox.checked;
        });
        sBoxWrap.appendChild(controls);
        cfg.appendChild(sBoxWrap);
        scienceBindings.push({ field, checkbox: sBox, minInput, maxInput, choicesInput });
      }
    } else {
      cfg.appendChild(
        el("div", "card-sub", t(tpl.program === "Gaussian" ? "approval.builder.gaussianLockedNote" : "approval.builder.noScienceFields"))
      );
    }

    selectCheck.addEventListener("change", () => {
      cfg.hidden = !selectCheck.checked;
      item.classList.toggle("selected", selectCheck.checked);
    });

    item.appendChild(cfg);
    pickList.appendChild(item);
    templateBindings.push({ tpl, checkbox: selectCheck, coordChecks, scienceBindings });
  }
  card.appendChild(pickList);

  errorSlot = el("div", "");
  card.appendChild(errorSlot);

  const footer = el("div", "review-footer");
  const cancelBtn = el("button", "btn", t("approval.builder.cancelBtn"));
  cancelBtn.type = "button";
  cancelBtn.disabled = isApprovalActionLocked();
  cancelBtn.addEventListener("click", () => {
    if (builderBusy || isApprovalActionLocked()) return;
    approvalState.builderOpen = false;
    renderApprovalCenter();
  });

  confirmBtn = el("button", "btn btn-primary", t("approval.builder.confirmBtn"));
  confirmBtn.type = "button";
  confirmBtn.disabled = isApprovalActionLocked();
  confirmBtn.addEventListener("click", async () => {
    if (builderBusy || isApprovalActionLocked()) return;
    errorSlot.replaceChildren();

    const maxSubmissions = Number(maxSubInput.value);
    const validHours = Number(validHoursInput.value);
    if (!Number.isInteger(maxSubmissions) || maxSubmissions < 1 || maxSubmissions > 100 || !Number.isFinite(validHours) || validHours <= 0 || validHours > 168) {
      errorSlot.appendChild(el("div", "notice-banner danger", t("approval.builder.invalidQuota")));
      return;
    }

    const rules = [];
    for (const binding of templateBindings) {
      if (!binding.checkbox.checked) continue;
      const tpl = binding.tpl;
      const scientificFields = {};
      for (const sb of binding.scienceBindings) {
        if (!sb.checkbox.checked) continue;
        const fieldName = scienceFieldLabel(sb.field.label_key, sb.field.id);
        let scope;
        if (sb.field.kind === "range") {
          const minVal = Number(sb.minInput.value);
          const maxVal = Number(sb.maxInput.value);
          if (!Number.isFinite(minVal) || !Number.isFinite(maxVal) || minVal > maxVal) {
            errorSlot.appendChild(el("div", "notice-banner danger", t("approval.builder.invalidRange", { field: fieldName })));
            return;
          }
          scope = { kind: "range", min: minVal, max: maxVal };
        } else {
          const values = parseCsvChoices(sb.choicesInput.value);
          if (!values.length) {
            errorSlot.appendChild(el("div", "notice-banner danger", t("approval.builder.invalidChoices", { field: fieldName })));
            return;
          }
          scope = { kind: "choices", values };
        }
        if (!scientificFields[sb.field.path]) scientificFields[sb.field.path] = {};
        scientificFields[sb.field.path][sb.field.id] = scope;
      }

      rules.push({
        template_run_id: tpl.template_run_id,
        revision: tpl.revision,
        hash: tpl.hash,
        partitions: tpl.partitions,
        coordinate_paths: binding.coordChecks.filter((c) => c.checkbox.checked).map((c) => c.path),
        limits: tpl.limits,
        scientific_fields: scientificFields
      });
    }

    if (!rules.length) {
      errorSlot.appendChild(el("div", "notice-banner danger", t("approval.builder.selectAtLeastOne")));
      return;
    }

    const lockKey = "policy:enable";
    if (!acquireApprovalLock(lockKey)) return;
    const reqProjectRev = projectList.revision;
    builderBusy = true;
    confirmBtn.disabled = true;
    cancelBtn.disabled = true;
    cancelTop.disabled = true;
    confirmBtn.textContent = t("approval.busyBtn");
    let shouldRefresh = false;
    try {
      const res = await postApprovalAction("enable", {
        rules,
        max_submissions: maxSubmissions,
        valid_hours: validHours
      }, projectId);
      if (projectList.selected !== projectId || projectList.revision !== reqProjectRev) return;
      if (res.status === "ok" && res.policy) {
        if (approvalState.data) approvalState.data.policy = res.policy;
        approvalState.lastResult = null;
        approvalState.builderOpen = false;
        showToast(t("approval.policy.eventAction.enable"));
        shouldRefresh = true;
      } else {
        errorSlot.appendChild(el("div", "notice-banner danger", approvalMessage(res)));
      }
    } catch (err) {
      if (projectList.selected === projectId) {
        errorSlot.appendChild(el("div", "notice-banner danger", localizedError(err.errorKey || "request_failed")));
      }
    } finally {
      builderBusy = false;
      releaseApprovalLock(lockKey);
      confirmBtn.disabled = false;
      cancelBtn.disabled = false;
      cancelTop.disabled = false;
      confirmBtn.textContent = t("approval.builder.confirmBtn");
    }

    if (shouldRefresh && projectList.selected === projectId) {
      await refreshProjectData(projectId, false);
    }
  });

  footer.append(cancelBtn, confirmBtn);
  card.appendChild(footer);
  container.appendChild(card);
}

function renderCenterPolicyTab(container, apData) {
  if (approvalState.builderOpen) {
    renderInlinePolicyBuilder(container, apData);
    return;
  }

  const locked = isApprovalActionLocked();
  const policy = apData.policy || { status: "disabled" };
  const templates = Array.isArray(apData.templates) ? apData.templates : [];
  const groups = Array.isArray(apData.groups) ? apData.groups : [];
  const effStatus = policyEffectiveStatus(policy);
  const rules = Array.isArray(policy.rules) ? policy.rules : [];
  const canConfigure = ["disabled", "revoked", "expired"].includes(policy.status) || effStatus === "expired";

  // Clear notice: Agent-triggered, never submits backlog on enable/refresh/poll
  container.appendChild(el("div", "notice-banner info", t("approval.policy.agentTriggerNotice")));

  // Summary Card
  const summaryCard = el("section", "card");
  const head = el("div", "card-header");
  const tGroup = el("div", "card-title-group");
  tGroup.append(
    el("h3", "card-title", t("approval.policy.heading")),
    el("span", `pill ${policyPillClass(effStatus)}`, t(`approval.policy.status.${effStatus}`))
  );
  if (rules.length > 0) {
    tGroup.appendChild(el("span", "pill pill-neutral", t("approval.policy.ruleCount", { count: rules.length })));
  }

  const btnGroup = el("div", "item-row-actions");
  if (policy.status === "enabled") {
    const pauseBtn = el("button", "btn btn-sm", t("approval.policy.pauseAllBtn"));
    pauseBtn.type = "button";
    pauseBtn.disabled = locked;
    pauseBtn.addEventListener("click", () => runPolicyLifecycle("pause"));

    const revokeBtn = el("button", "btn btn-danger btn-sm", t("approval.policy.revokeAllBtn"));
    revokeBtn.type = "button";
    revokeBtn.disabled = locked;
    revokeBtn.addEventListener("click", () => runPolicyLifecycle("revoke"));
    btnGroup.append(pauseBtn, revokeBtn);
  } else if (policy.status === "paused") {
    const resumeBtn = el("button", "btn btn-primary btn-sm", t("approval.policy.resumeAllBtn"));
    resumeBtn.type = "button";
    resumeBtn.disabled = locked;
    resumeBtn.addEventListener("click", () => runPolicyLifecycle("resume"));

    const revokeBtn = el("button", "btn btn-danger btn-sm", t("approval.policy.revokeAllBtn"));
    revokeBtn.type = "button";
    revokeBtn.disabled = locked;
    revokeBtn.addEventListener("click", () => runPolicyLifecycle("revoke"));
    btnGroup.append(resumeBtn, revokeBtn);
  }
  head.append(tGroup, btnGroup);
  summaryCard.appendChild(head);

  if (Number.isInteger(policy.max_submissions) && policy.expires_at) {
    const left = Number.isInteger(policy.remaining_submissions) ? policy.remaining_submissions : 0;
    const used = Math.max(0, policy.max_submissions - left);
    summaryCard.appendChild(
      el("div", "card-sub", t("approval.policy.quotaSummary", {
        used,
        max: policy.max_submissions,
        left,
        time: formatTimestamp(policy.expires_at)
      }))
    );
  } else {
    summaryCard.appendChild(el("div", "card-sub", t("approval.policy.modeManual")));
  }
  container.appendChild(summaryCard);

  // Simple Default Path: Coordinate-Only Authorization (based on a reviewed group)
  if (canConfigure) {
    const simpleCard = el("section", "card");
    const sHead = el("div", "card-header");
    sHead.appendChild(el("h3", "card-title", t("approval.policy.simpleCoordHeading")));
    simpleCard.append(sHead, el("div", "card-sub", t("approval.policy.simpleCoordDesc")));

    if (!groups.length) {
      simpleCard.appendChild(el("div", "notice-banner neutral", t("approval.policy.simpleCoordEmpty")));
    } else {
      if (!approvalState.simpleCoordGroupId || !groups.some((g) => g.group_id === approvalState.simpleCoordGroupId)) {
        const preferred = groups.find((g) => !g.compare_to) || groups[0];
        approvalState.simpleCoordGroupId = preferred.group_id;
      }
      const field = el("label", "field-stack");
      field.style.marginTop = "8px";
      field.appendChild(el("span", "field-label", t("approval.policy.simpleCoordPickLabel")));
      const sel = el("select", "select-input");
      for (const g of groups) {
        const optLabel = `${g.batch_id || g.group_id.slice(0, 8)} · ${softwareDisplay(g.software)} · ${simulationText(g.purpose || "")} (${g.run_ids.length})`;
        sel.add(new Option(optLabel, g.group_id));
      }
      sel.value = approvalState.simpleCoordGroupId;
      sel.disabled = locked;
      sel.addEventListener("change", () => {
        approvalState.simpleCoordGroupId = sel.value;
      });
      field.appendChild(sel);
      simpleCard.appendChild(field);

      const foot = el("div", "review-footer");
      const openBtn = el("button", "btn btn-primary btn-sm", t("approval.policy.simpleCoordOpenBtn"));
      openBtn.type = "button";
      openBtn.disabled = locked;
      openBtn.addEventListener("click", () => {
        const chosen = groups.find((g) => g.group_id === approvalState.simpleCoordGroupId);
        if (chosen && chosen.run_ids?.length) {
          openBatchReview(chosen, [chosen.run_ids[0]], { openCoord: true, fromPolicyTab: true });
        }
      });
      foot.appendChild(openBtn);
      simpleCard.appendChild(foot);
    }
    container.appendChild(simpleCard);

    // Advanced Multi-Template & Scientific-Field Configuration (Default Collapsed!)
    const advDet = el("details", "disclosure-panel");
    advDet.open = Boolean(approvalState.advancedPolicyOpen);
    advDet.addEventListener("toggle", () => {
      approvalState.advancedPolicyOpen = advDet.open;
    });
    const advSum = el("summary", "");
    const advLeft = el("span", "disclosure-left");
    advLeft.append(createChevronSvg(), el("span", "", t("approval.policy.advancedToggleTitle")));
    advSum.appendChild(advLeft);
    advDet.appendChild(advSum);

    const advBody = el("div", "disclosure-body");
    advBody.appendChild(el("div", "card-sub", t("approval.policy.noActiveDesc")));
    const advActions = el("div", "review-footer");
    const cfgBtn = el("button", "btn btn-sm", t("approval.policy.configureBtn"));
    cfgBtn.type = "button";
    cfgBtn.disabled = locked;
    cfgBtn.addEventListener("click", () => {
      if (isApprovalActionLocked()) return;
      approvalState.builderOpen = true;
      renderApprovalCenter();
    });
    advActions.appendChild(cfgBtn);
    advBody.appendChild(advActions);
    advDet.appendChild(advBody);
    container.appendChild(advDet);
  }

  // Active Per-Template / Coordinate-Only Rules (Default Collapsed, Preserved Open State!)
  for (const rule of rules) {
    const tplMatch = templates.find((item) => item.template_run_id === rule.template_run_id && item.hash === rule.hash);
    const rKey = rule.rule_id || `${rule.template_run_id}:${rule.revision}`;
    const isCoordGroupRule = Boolean(rule.coordinate_group);

    const det = el("details", "disclosure-panel");
    det.open = Boolean(approvalState.ruleFoldState[rKey]);
    det.addEventListener("toggle", () => {
      approvalState.ruleFoldState[rKey] = det.open;
    });

    const sum = el("summary", "");
    const left = el("span", "disclosure-left");
    left.append(
      createChevronSvg(),
      isCoordGroupRule
        ? el("span", "pill pill-success", t("approval.policy.coordOnlyBadge"))
        : el("span", "pill pill-accent", softwareDisplay(tplMatch?.program || (rule.stages || []).join(", "))),
      el("strong", "mono", rule.template_run_id),
      el("span", "pill pill-neutral mono", rule.revision || ""),
      el("span", `pill ${policyPillClass(rule.status)}`, t(`approval.policy.status.${rule.status || "enabled"}`))
    );

    const sciEntries = [];
    for (const [fPath, fieldsMap] of Object.entries(rule.scientific_fields || {})) {
      for (const [fId, scope] of Object.entries(fieldsMap || {})) {
        const matchedField = tplMatch?.science?.find((s) => s.path === fPath && s.id === fId);
        const fLabel = scienceFieldLabel(matchedField?.label_key, fId);
        sciEntries.push(`${fLabel}: ${formatScopeText(scope)}`);
      }
    }
    const coordCount = Array.isArray(rule.coordinate_paths) ? rule.coordinate_paths.length : 0;
    const compactTags = [];
    if (isCoordGroupRule) {
      compactTags.push(t("approval.history.groupTag", { id: String(rule.coordinate_group).slice(0, 8) }));
    } else {
      if (coordCount > 0) compactTags.push(t("approval.policy.ruleSummaryCoord"));
      if (sciEntries.length > 0) compactTags.push(sciEntries[0]);
      if (!compactTags.length) compactTags.push(t("approval.policy.ruleSummaryFrozen"));
    }

    sum.append(left, el("span", "card-sub mono", compactTags.join(" · ")));
    det.appendChild(sum);

    const body = el("div", "disclosure-body");
    const lim = rule.limits || {};
    const kv = el("div", "tech-kv-grid");
    const rows = [
      [t("approval.policy.partitionsLabel"), (rule.partitions || []).join(", ") || "—", true],
      [
        t("approval.batch.resourcesLabel"),
        t("approval.policy.limitsFmt", {
          cpus: lim.max_cpus_per_task,
          mem: lim.max_mem_gb,
          wall: lim.max_walltime_hours,
          arr: lim.max_array_tasks
        }),
        true
      ]
    ];
    if (isCoordGroupRule) {
      rows.push([t("approval.policy.coordGroupLabel"), String(rule.coordinate_group), true]);
    } else {
      rows.push(
        [
          t("approval.policy.coordsLabel"),
          coordCount ? rule.coordinate_paths.join(", ") : t("approval.policy.coordsNone"),
          true
        ],
        [
          t("approval.policy.scienceLabel"),
          sciEntries.length ? sciEntries.join(" ; ") : t("approval.policy.scienceNone"),
          false
        ]
      );
    }
    for (const [k, v, isMono] of rows) {
      const r = el("div", "tech-kv");
      r.append(el("span", "tech-k", k), el("span", `tech-v${isMono ? " mono" : ""}`, v));
      kv.appendChild(r);
    }
    body.appendChild(kv);

    if ((policy.status === "enabled" || policy.status === "paused") && rule.status !== "revoked" && rule.rule_id) {
      const rActions = el("div", "review-footer");
      const toggleAction = rule.status === "paused" ? "resume" : "pause";
      const toggleBtn = el(
        "button",
        "btn btn-sm",
        t(rule.status === "paused" ? "approval.policy.resumeRuleBtn" : "approval.policy.pauseRuleBtn")
      );
      toggleBtn.type = "button";
      toggleBtn.disabled = locked;
      toggleBtn.addEventListener("click", () => runPolicyLifecycle(toggleAction, rule.rule_id));

      const revBtn = el("button", "btn btn-danger btn-sm", t("approval.policy.revokeRuleBtn"));
      revBtn.type = "button";
      revBtn.disabled = locked;
      revBtn.addEventListener("click", () => runPolicyLifecycle("revoke", rule.rule_id));
      rActions.append(toggleBtn, revBtn);
      body.appendChild(rActions);
    }

    det.appendChild(body);
    container.appendChild(det);
  }
}

function renderApprovalCenter() {
  const host = document.getElementById("approvalCenterView");
  if (!host) return;
  if (state.viewMode !== "approval") return;

  const panel = document.getElementById("mainPanel");
  const prevScroll = panel ? panel.scrollTop : 0;

  const root = el("div", "approval-center");

  // Header Card (always shown so user can always return & see project/target)
  const hCard = el("div", "center-header-card");
  const hTop = el("div", "center-header-top");
  const tRow = el("div", "center-title-row");

  const backBtn = el("button", "btn btn-sm", "");
  backBtn.type = "button";
  backBtn.append(createBackArrowSvg(), el("span", "", t("nav.backToWorkspace")));
  backBtn.addEventListener("click", closeApprovalCenter);

  tRow.append(backBtn, el("h2", "center-title", t("approval.centerTitle")));

  const selectedItem = projectList.items.find((i) => i.id === projectList.selected);
  if (selectedItem) {
    tRow.appendChild(el("span", "pill pill-neutral", simulationText(selectedItem.label)));
  }

  const locked = isApprovalActionLocked();
  const apData = approvalState.data;
  const hRight = el("div", "item-row-actions");
  if (projectList.selected) {
    const refBtn = el("button", "btn btn-sm", t("approval.refreshBtn"));
    refBtn.type = "button";
    refBtn.disabled = locked || approvalState.loading;
    refBtn.addEventListener("click", () => refreshProjectData(projectList.selected, false));
    hRight.appendChild(refBtn);
  }
  hTop.append(tRow, hRight);
  hCard.appendChild(hTop);

  // Target Cluster Status Row
  if (apData && apData.status === "ok") {
    const targetRow = el("div", "center-target-row");
    const targetConn = apData.connection || null;
    const targetActive = Boolean(targetConn && state.activeConnectionId === targetConn.id);
    targetRow.appendChild(
      el(
        "span",
        `pill ${targetConn ? (targetActive ? "pill-success" : "pill-warn") : "pill-neutral"}`,
        `${t("approval.targetLabel")}: ${targetConn ? connectionLabel(targetConn) : t("approval.targetMissing")}`
      )
    );
    const effPolicy = policyEffectiveStatus(apData.policy);
    targetRow.appendChild(
      el("span", `pill ${policyPillClass(effPolicy)}`, `${t("approval.policy.heading")}: ${t(`approval.policy.status.${effPolicy}`)}`)
    );
    if (targetConn && !targetActive) {
      const connBtn = el("button", "btn btn-primary btn-sm", t("approval.connectTargetBtn"));
      connBtn.type = "button";
      connBtn.disabled = state.connecting || locked;
      connBtn.addEventListener("click", () => connectTargetCluster(targetConn.id));
      targetRow.appendChild(connBtn);
    }
    hCard.appendChild(targetRow);

    // Three Tabs: Pending | Approval History | Auto-Approval Rules
    const pendingCount = Array.isArray(apData.pending) ? apData.pending.length : 0;
    const historyCount = Array.isArray(apData.history) ? apData.history.length : 0;
    const eventsCount = Array.isArray(apData.policy?.events) ? apData.policy.events.length : 0;
    const rulesCount = Array.isArray(apData.policy?.rules) ? apData.policy.rules.length : 0;

    const tabs = el("div", "center-tabs");
    tabs.setAttribute("role", "tablist");
    const tabDefs = [
      { id: "pending", label: t("approval.tabs.pending"), count: pendingCount },
      { id: "history", label: t("approval.tabs.history"), count: historyCount + eventsCount },
      { id: "policy", label: t("approval.tabs.policy"), count: rulesCount }
    ];
    for (const tab of tabDefs) {
      const btn = el("button", `center-tab${approvalState.activeTab === tab.id ? " active" : ""}`);
      btn.type = "button";
      btn.disabled = locked;
      btn.dataset.centerTab = tab.id;
      btn.append(el("span", "", tab.label), el("span", "tab-count mono", String(tab.count)));
      btn.addEventListener("click", () => {
        if (isApprovalActionLocked()) return;
        approvalState.activeTab = tab.id;
        renderApprovalCenter();
      });
      tabs.appendChild(btn);
    }
    hCard.appendChild(tabs);
  }

  root.appendChild(hCard);

  // Body States
  if (!projectList.selected) {
    const empty = el("section", "state-card");
    empty.append(
      el("h3", "state-title", t("approval.noProjectTitle")),
      el("p", "state-desc", t("approval.noProjectDesc"))
    );
    const impBtn = el("button", "btn btn-primary", t("projects.open"));
    impBtn.type = "button";
    impBtn.disabled = projectList.importing;
    impBtn.addEventListener("click", importProject);
    empty.appendChild(impBtn);
    root.appendChild(empty);
  } else if (approvalState.loading && !apData) {
    root.appendChild(el("div", "notice-banner info", t("approval.loading")));
  } else if (approvalState.errorKey) {
    root.appendChild(el("div", "notice-banner danger", t("approval.loadError", { error: localizedError(approvalState.errorKey) })));
  } else if (!apData || apData.status !== "ok") {
    const empty = el("section", "state-card");
    empty.append(
      el("h3", "state-title", t("approval.centerTitle")),
      el("p", "state-desc", t("approval.notInitialized"))
    );
    root.appendChild(empty);
  } else {
    if (apData.mode === "simulation") {
      root.appendChild(el("div", "notice-banner warn", t("approval.simNotice")));
    }

    if (approvalState.activeTab === "pending") {
      renderCenterPendingTab(root, apData);
    } else if (approvalState.activeTab === "history") {
      renderCenterHistoryTab(root, apData);
    } else {
      renderCenterPolicyTab(root, apData);
    }
  }

  host.replaceChildren(root);
  if (panel) panel.scrollTop = prevScroll;
}

/* =========================
   Data Loading & Polling
   ========================= */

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
    pollJobs(false);
  }, waitMs);
  renderCountdown();
}

function applyJobsSnapshot(snapshot, fallbackConnectionId = null) {
  const nextStatus = snapshot?.status || "disconnected";
  const nextConnId = snapshot?.connection_id !== undefined ? snapshot.connection_id : fallbackConnectionId;
  const retrySec = Math.max(30, Math.ceil(Number(snapshot?.retry_after_seconds) || 30));

  if (state.activeConnectionId !== nextConnId) {
    state.jobs = [];
    state.batches = [];
    state.lastSuccessAt = null;
    state.selectedJobId = null;
    state.detailData = null;
    if (approvalState.batchReviewSession) {
      approvalState.batchReviewSession.stale = true;
      approvalState.batchReviewSession.confirmed = false;
    }
    if (approvalState.reviewSession) {
      approvalState.reviewSession.stale = true;
      approvalState.reviewSession.confirmed = false;
    }
  }
  state.activeConnectionId = nextConnId;
  state.status = nextStatus;
  state.retryAfterSeconds = retrySec;
  state.errorKey = snapshot?.error_key || null;

  if (nextStatus === "disconnected") {
    state.lastSuccessAt = null;
    state.jobs = [];
    state.batches = [];
    state.selectedJobId = null;
    state.detailData = null;
    state.detailErrorKey = null;
    if (approvalState.batchReviewSession) {
      approvalState.batchReviewSession.stale = true;
      approvalState.batchReviewSession.confirmed = false;
    }
    if (approvalState.reviewSession) {
      approvalState.reviewSession.stale = true;
      approvalState.reviewSession.confirmed = false;
    }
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
    state.batches = Array.isArray(snapshot?.batches) ? snapshot.batches : [];
  } else if (nextStatus === "stale") {
    if (Array.isArray(snapshot?.jobs) && snapshot.jobs.length > 0) {
      state.jobs = snapshot.jobs;
      state.batches = Array.isArray(snapshot?.batches) ? snapshot.batches : state.batches;
    } else if (!state.lastSuccessAt) {
      state.jobs = [];
      state.batches = [];
    }
  }

  if (state.selectedJobId && !state.jobs.some((j) => j.id === state.selectedJobId)) {
    state.selectedJobId = null;
    state.detailData = null;
    state.detailErrorKey = null;
  }
  scheduleNextPoll();
}

function renderActiveViewOnly(fromBackgroundPoll = false) {
  updateTopbar();
  updateConnectionPopover();
  updateStaleBanner();
  updateSidebarFooter();
  updateSidebarList();
  syncVisiblePane();

  if (state.viewMode === "workspace") {
    if (state.selectedJobId) {
      renderJobDetail();
    } else {
      renderOverview();
    }
  } else if (state.viewMode === "approval") {
    // CRITICAL: Never wipe open inline Rule Builder, Return box, Batch Review, or Single Review during background 30s polls!
    if (
      fromBackgroundPoll &&
      (approvalState.builderOpen ||
        approvalState.reviewSession ||
        approvalState.batchReviewSession ||
        approvalState.returnDraft)
    ) {
      return;
    }
    renderApprovalCenter();
  }
}

async function loadJobDetail(jobId) {
  if (!jobId) return;
  const seq = ++state.detailSeq;
  const epoch = state.connectionEpoch;
  state.detailLoading = true;
  state.detailErrorKey = null;
  renderJobDetail();

  try {
    const detail = await apiGet(`./api/job?id=${encodeURIComponent(jobId)}`);
    if (epoch !== state.connectionEpoch || seq !== state.detailSeq || state.selectedJobId !== jobId) return;
    state.detailData = detail;
    state.detailLoading = false;
    state.detailErrorKey = null;

    if (detail?.job?.id) {
      const existing = state.jobs.find((item) => item.id === detail.job.id);
      if (existing) {
        let changed = false;
        if (detail.job.program_status && existing.program_status !== detail.job.program_status) {
          existing.program_status = detail.job.program_status;
          changed = true;
        }
        if (detail.job.status && existing.status !== detail.job.status) {
          existing.status = detail.job.status;
          changed = true;
        }
        if (changed) updateSidebarList();
      }
    }
  } catch (err) {
    if (epoch !== state.connectionEpoch || seq !== state.detailSeq || state.selectedJobId !== jobId) return;
    state.detailLoading = false;
    state.detailErrorKey = err.errorKey || "request_failed";
  }

  if (state.viewMode === "workspace" && state.selectedJobId === jobId) {
    renderJobDetail();
  }
}

async function selectJob(jobId) {
  const panel = document.getElementById("mainPanel");
  if (state.viewMode === "approval" && panel) {
    state.savedApprovalScrollTop = panel.scrollTop;
  }
  state.viewMode = "workspace";
  state.selectedJobId = jobId;
  state.detailErrorKey = null;
  if (state.detailData?.job?.id !== jobId) {
    state.detailData = null;
  }

  syncVisiblePane();
  updateSidebarList();
  renderJobDetail();
  if (panel) panel.scrollTop = 0;

  await loadJobDetail(jobId);
}

async function refreshProjectData(projectId, syncQueue = false) {
  if (!projectId || projectList.selected !== projectId) return;
  const rev = projectList.revision;
  try {
    const [records, approval] = await Promise.all([
      apiGet("./api/project?id=" + encodeURIComponent(projectId)),
      apiGet("./api/approval?id=" + encodeURIComponent(projectId)).catch((err) => ({
        status: "error",
        error_key: err.errorKey || "request_failed"
      }))
    ]);
    if (rev !== projectList.revision || projectList.selected !== projectId) return;
    projectList.records = records;
    if (approval && approval.status === "error") {
      approvalState.errorKey = approval.error_key;
    } else {
      approvalState.data = approval;
      approvalState.errorKey = null;
      syncBatchSelectionAndReview(approval);
    }
  } catch (err) {
    if (rev !== projectList.revision) return;
    approvalState.errorKey = err.errorKey || "request_failed";
  } finally {
    if (rev === projectList.revision) {
      projectList.loading = false;
      approvalState.loading = false;
      renderActiveViewOnly(false);
    }
  }
  if (syncQueue && state.activeConnectionId && state.status !== "disconnected") {
    await pollJobs(true);
  }
}

async function selectProject(id) {
  const revision = ++projectList.revision;
  const nextId = id || null;
  const changedProject = projectList.selected !== nextId;
  projectList.selected = nextId;
  projectList.records = null;
  projectList.loading = Boolean(nextId);
  approvalState.projectId = nextId;
  approvalState.data = null;
  approvalState.errorKey = null;
  approvalState.loading = Boolean(nextId);

  if (changedProject) {
    approvalState.lastResult = null;
    approvalState.lastBatchResult = null;
    approvalState.busyKey = null;
    approvalState.reviewSession = null;
    approvalState.batchReviewSession = null;
    approvalState.returnDraft = null;
    approvalState.selectedByGroup = {};
    approvalState.groupFoldState = {};
    approvalState.simpleCoordGroupId = null;
    approvalState.builderOpen = false;
    approvalState.activeTab = "pending";
    state.assocFilter = "project";
    state.selectedJobId = null;
    state.detailData = null;
    state.detailErrorKey = null;
  }

  renderActiveViewOnly(false);
  if (!nextId) return;

  try {
    const [records, approval] = await Promise.all([
      apiGet("./api/project?id=" + encodeURIComponent(nextId)),
      apiGet("./api/approval?id=" + encodeURIComponent(nextId)).catch((err) => ({
        status: "error",
        error_key: err.errorKey || "request_failed"
      }))
    ]);
    if (revision !== projectList.revision) return;
    projectList.records = records;
    if (approval && approval.status === "error") {
      approvalState.errorKey = approval.error_key;
    } else {
      approvalState.data = approval;
      syncBatchSelectionAndReview(approval);
    }
  } catch {
    if (revision === projectList.revision) projectList.feedback = "readError";
  } finally {
    if (revision === projectList.revision) {
      projectList.loading = false;
      approvalState.loading = false;
      renderActiveViewOnly(false);
    }
  }
}

async function loadProjects(preferred = null) {
  try {
    const response = await apiGet("./api/projects");
    projectList.items = Array.isArray(response?.projects) ? response.projects : [];
    await selectProject(preferred || projectList.selected || projectList.items[0]?.id);
  } catch {
    projectList.loading = false;
    projectList.feedback = "readError";
    renderActiveViewOnly(false);
  }
}

async function importProject() {
  if (projectList.importing) return;
  projectList.importing = true;
  projectList.feedback = null;
  updateTopbar();
  updateStaleBanner();
  try {
    const result = await apiPost("./api/projects/pick", {});
    projectList.feedback = result.status;
    if (result.status && result.status !== "cancelled") {
      showToast(t(`projects.${result.status}`), result.status === "invalid" || result.status === "unavailable");
    }
    if (result.project_id) {
      await loadProjects(result.project_id);
    }
    if (result.status === "added") {
      const connections = await apiGet("./api/connections");
      state.connections = Array.isArray(connections?.connections) ? connections.connections : state.connections;
      updateConnectionPopover();
    }
  } catch {
    projectList.feedback = "unavailable";
    showToast(t("projects.unavailable"), true);
  } finally {
    projectList.importing = false;
    updateTopbar();
    updateStaleBanner();
    if (state.feedbackTimer) window.clearTimeout(state.feedbackTimer);
    if (projectList.feedback) {
      state.feedbackTimer = window.setTimeout(() => {
        projectList.feedback = null;
        updateStaleBanner();
      }, 5000);
    }
  }
}

async function pollJobs(forceDetailRefresh = false) {
  if (state.pollingInFlight) return;
  if (!state.activeConnectionId || state.disconnecting) return;
  const epoch = state.connectionEpoch;
  state.pollingInFlight = true;
  updateTopbar();

  try {
    const snapshot = await apiGet("./api/jobs");
    if (epoch !== state.connectionEpoch) return;
    applyJobsSnapshot(snapshot, state.selectedConnectionId || state.activeConnectionId);
    renderActiveViewOnly(!forceDetailRefresh);
    if (
      state.viewMode === "workspace" &&
      state.selectedJobId &&
      (forceDetailRefresh || state.detailData?.job?.id !== state.selectedJobId)
    ) {
      await loadJobDetail(state.selectedJobId);
    }
  } catch (err) {
    if (epoch !== state.connectionEpoch) return;
    const hasCache = Boolean(state.lastSuccessAt && state.jobs.length > 0);
    state.status = "stale";
    state.errorKey = err.errorKey || "connection_unavailable";
    if (!hasCache) {
      state.jobs = [];
      state.batches = [];
    }
    scheduleNextPoll();
    renderActiveViewOnly(true);
  } finally {
    state.pollingInFlight = false;
    updateTopbar();
  }
}

async function refreshEverything() {
  if (state.refreshingAll || state.connecting) return;
  state.refreshingAll = true;
  updateTopbar();
  try {
    const tasks = [];
    if (state.activeConnectionId && state.status !== "disconnected") {
      tasks.push(pollJobs(true));
    }
    if (projectList.selected) {
      tasks.push(refreshProjectData(projectList.selected, false));
    }
    await Promise.all(tasks);
    showToast(t("app.refreshedToast"));
  } finally {
    state.refreshingAll = false;
    updateTopbar();
  }
}

async function connectSelected() {
  const connId = state.selectedConnectionId;
  if (!connId || state.connecting || state.disconnecting) return;
  state.connecting = true;
  state.connectionEpoch++;
  state.errorKey = null;
  if (approvalState.batchReviewSession) {
    approvalState.batchReviewSession.stale = true;
    approvalState.batchReviewSession.confirmed = false;
  }
  if (approvalState.reviewSession) {
    approvalState.reviewSession.stale = true;
    approvalState.reviewSession.confirmed = false;
  }
  updateTopbar();
  updateConnectionPopover();

  try {
    const response = await apiPost("./api/connect", { id: connId });
    if (response && ("jobs" in response || "status" in response)) {
      applyJobsSnapshot(response, connId);
      setPopoverOpen(false);
      if (approvalState.batchReviewSession) {
        approvalState.batchReviewSession.stale = true;
        approvalState.batchReviewSession.confirmed = false;
      }
      if (approvalState.reviewSession) {
        approvalState.reviewSession.stale = true;
        approvalState.reviewSession.confirmed = false;
      }
      renderActiveViewOnly(false);
      if (state.selectedJobId && state.viewMode === "workspace") {
        await loadJobDetail(state.selectedJobId);
      }
      if (approvalState.reviewSession) {
        await refreshOpenReviewSessionEpoch();
      }
    } else {
      await pollJobs(true);
      setPopoverOpen(false);
    }
  } catch (err) {
    state.errorKey = err.errorKey || "connection_unavailable";
    state.status = "stale";
    if (!state.lastSuccessAt) {
      state.jobs = [];
      state.batches = [];
    }
    scheduleNextPoll();
    renderActiveViewOnly(false);
  } finally {
    state.connecting = false;
    updateTopbar();
    updateConnectionPopover();
  }
}

async function disconnectCurrent() {
  if (state.connecting || state.disconnecting) return;
  state.disconnecting = true;
  state.connectionEpoch++;
  state.detailSeq++;
  state.detailLoading = false;
  if (approvalState.batchReviewSession) {
    approvalState.batchReviewSession.stale = true;
    approvalState.batchReviewSession.confirmed = false;
  }
  if (approvalState.reviewSession) {
    approvalState.reviewSession.stale = true;
    approvalState.reviewSession.confirmed = false;
  }
  applyJobsSnapshot({ status: "disconnected", connection_id: null });
  renderActiveViewOnly(false);
  try {
    await apiPost("./api/disconnect", {});
  } catch {
    state.errorKey = "disconnect_unconfirmed";
  } finally {
    state.disconnecting = false;
    renderActiveViewOnly(false);
  }
}

async function loadConnectionsAndSync() {
  stopPolling();
  state.errorKey = null;
  try {
    const data = await apiGet("./api/connections");
    state.connectionsLoaded = true;
    state.connections = Array.isArray(data?.connections) ? data.connections : [];
    state.selectedConnectionId = data?.selected || (state.connections[0]?.id || null);
    state.activeConnectionId = data?.active || null;

    if (!state.connections.length && !state.selectedConnectionId) {
      state.status = "disconnected";
      state.jobs = [];
      state.batches = [];
      state.lastSuccessAt = null;
      state.selectedJobId = null;
      state.detailData = null;
      renderActiveViewOnly(false);
      return;
    }

    if (state.activeConnectionId) {
      await pollJobs(true);
    } else {
      state.status = "disconnected";
      state.jobs = [];
      state.batches = [];
      state.lastSuccessAt = null;
      state.selectedJobId = null;
      state.detailData = null;
      renderActiveViewOnly(false);
    }
  } catch (err) {
    state.connectionsLoaded = false;
    state.connections = [];
    state.selectedConnectionId = null;
    state.activeConnectionId = null;
    state.status = "disconnected";
    state.errorKey = err.errorKey || "request_failed";
    state.jobs = [];
    state.batches = [];
    state.lastSuccessAt = null;
    state.selectedJobId = null;
    state.detailData = null;
    renderActiveViewOnly(false);
  }
}

/* =========================
   Event Wiring & Boot
   ========================= */

function wireEvents() {
  document.getElementById("projectImport")?.addEventListener("click", importProject);

  document.getElementById("projectSelect")?.addEventListener("change", (e) => {
    projectList.feedback = null;
    selectProject(e.target.value);
  });

  document.getElementById("topbarStatusPill")?.addEventListener("click", (e) => {
    e.stopPropagation();
    setPopoverOpen(!state.popoverOpen);
  });

  document.addEventListener("click", (e) => {
    if (!state.popoverOpen) return;
    const anchor = document.getElementById("connectionAnchor");
    if (anchor && !anchor.contains(e.target)) {
      setPopoverOpen(false);
    }
  });

  document.getElementById("connectionSelect")?.addEventListener("change", (e) => {
    state.selectedConnectionId = e.target.value || null;
    updateConnectionPopover();
  });

  document.getElementById("connectBtn")?.addEventListener("click", () => {
    connectSelected();
  });

  document.getElementById("disconnectBtn")?.addEventListener("click", disconnectCurrent);

  document.getElementById("approvalCenterBtn")?.addEventListener("click", () => {
    setPopoverOpen(false);
    if (state.viewMode === "approval") {
      closeApprovalCenter();
    } else {
      openApprovalCenter();
    }
  });

  document.getElementById("topbarRefreshBtn")?.addEventListener("click", () => {
    refreshEverything();
  });

  document.getElementById("langToggleBtn")?.addEventListener("click", async () => {
    const nextLang = state.lang === "zh-CN" ? "en" : "zh-CN";
    try {
      await loadLocale(nextLang);
      renderActiveViewOnly(false);
    } catch {
      // Retain existing locale if switching fails.
    }
  });

  document.querySelectorAll("[data-assoc-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.assocFilter = btn.dataset.assocFilter;
      updateSidebarList();
    });
  });

  document.querySelectorAll("[data-state-filter]").forEach((btn) => {
    btn.addEventListener("click", () => {
      state.stateFilter = btn.dataset.stateFilter;
      updateSidebarList();
    });
  });

  document.getElementById("jobSearchInput")?.addEventListener("input", (e) => {
    state.search = e.target.value;
    updateSidebarList();
  });

  window.addEventListener("workbench:reload", () => {
    state.lastSuccessAt = null;
    state.jobs = [];
    state.batches = [];
    state.selectedJobId = null;
    state.detailData = null;
    state.detailErrorKey = null;
    loadConnectionsAndSync();
  });

  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      if (state.popoverOpen) {
        setPopoverOpen(false);
      } else if (state.viewMode === "approval" && approvalState.returnDraft && !isApprovalActionLocked()) {
        approvalState.returnDraft = null;
        renderApprovalCenter();
      } else if (state.viewMode === "approval" && approvalState.batchReviewSession && !isApprovalActionLocked()) {
        approvalState.batchReviewSession = null;
        renderApprovalCenter();
      } else if (state.viewMode === "approval" && approvalState.reviewSession && !isApprovalActionLocked()) {
        approvalState.reviewSession = null;
        renderApprovalCenter();
      } else if (state.viewMode === "approval" && approvalState.builderOpen && !isApprovalActionLocked()) {
        approvalState.builderOpen = false;
        renderApprovalCenter();
      }
    }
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
  await Promise.all([
    loadConnectionsAndSync(),
    document.getElementById("projectSelect") ? loadProjects() : null
  ]);
}

boot();
