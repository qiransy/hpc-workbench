// Loaded only when the existing launcher is started with an explicit project.
const localShell = renderShell;
const localMain = renderMain;
const localDrawer = renderDrawer;
const observations = new Map();

function hideControls(root, selectors) {
  root.querySelectorAll(selectors).forEach((element) => { element.style.display = "none"; });
}

renderShell = function () {
  localShell();
  document.title = t("readOnly.title");
  const badge = document.getElementById("topPolicyPill");
  badge.disabled = true;
  badge.className = "policy-pill paused";
  document.getElementById("topPolicyText").textContent = t("readOnly.mode");
  const mode = document.querySelector('[data-i18n="app.badgeOffline"]');
  if (mode) mode.textContent = t("readOnly.mode");
  const footer = document.querySelector('[data-i18n="sidebar.footerNote"]');
  if (footer) footer.textContent = t("readOnly.local");
  hideControls(document, '#topPrimaryBtn,#resetDemoBtn,[data-view="quick-edit"]');
};

renderMain = function () {
  if (state.view === "quick-edit") state.view = "home";
  localMain();
  const host = document.getElementById("mainPanel");
  if (!host) return;
  hideControls(host, ".policy-banner,[data-quick-edit],[data-step-edit],[data-step-approve],"
    + "[data-cancel-modal],[data-archive-one],[data-archive-modal],[data-restore-modal],.chk-pending,.chk-trash,.chk-arch,"
    + "#selectAllPendingBtn,#clearPendingBtn,#batchApproveBtn,#batchTrashBtn,#restoreTrashBtn,#restoreArchiveBtn");
  const policyCard = [...host.querySelectorAll(".kpi-card")].find((card) =>
    card.querySelector(".kpi-label")?.textContent === t("kpi.policy"));
  if (policyCard) policyCard.style.display = "none";
  if (!host.querySelector("#readOnlyBanner")) {
    const banner = document.createElement("div");
    banner.id = "readOnlyBanner";
    banner.className = "notice-banner warn";
    banner.textContent = t("readOnly.banner");
    host.prepend(banner);
  }
};

function observationHtml(result, isLog) {
  if (!result) return "";
  if (result === "loading") return `<div>${esc(t("readOnly.loading"))}</div>`;
  if (result.status !== "ok") return `<div>${esc(t("readOnly." + result.status))}</div>`;
  const evidence = isLog
    ? `<div>${esc(result.program || "")}</div><pre class="mono" style="white-space:pre-wrap;">${esc(result.text || "")}</pre>`
    : `<div class="mono">${(result.rows || []).map((row) =>
      esc(`#${row.task_id} · ${row.state}${row.exit ? " (" + row.exit + ")" : ""}`)).join("<br>")}</div>`;
  return `<div>${esc(t("readOnly.checked", { time: result.checked_at }))}</div>${evidence}`;
}

renderDrawer = function () {
  localDrawer();
  const record = state.drawerDetail;
  if (!record) return;
  const body = document.getElementById("drawerBody");
  const button = body.querySelector("#drReturnDraftBtn");
  if (button) button.closest(".toolbar-inline").remove();
  const reason = body.querySelector("#drHumanReply");
  if (reason) reason.closest(".field").remove();
  hideControls(document.getElementById("drawerHeaderActions"),
    "#drQuickEditBtn,#drFullEditBtn,#drTrashBtn,#drArchiveBtn,#drRestoreBtn,#drCancelBtn,#drVerifyBtn");
  const local = document.getElementById("drawerSubtitle");
  local.textContent = t("readOnly.local") + " · " + local.textContent;
  if (!record.slurm_job_id) return;
  const id = record.run_id;
  const task = state.drawerTailTask;
  const statusKey = id;
  const logKey = id + ":" + task;
  const panel = document.createElement("section");
  panel.id = "readOnlyLivePanel";
  panel.className = "evidence-box";
  panel.innerHTML = `
    <strong>${esc(t("readOnly.live"))}</strong>
    <div class="toolbar-inline">
      <button class="btn btn-sm" id="readOnlyStatusBtn" ${observations.get(statusKey) === "loading" ? "disabled" : ""}>${esc(t("readOnly.statusButton"))}</button>
      <button class="btn btn-sm" id="readOnlyLogBtn" ${observations.get(logKey) === "loading" ? "disabled" : ""}>${esc(t("readOnly.logButton"))}</button>
    </div>
    <div id="readOnlyStatusResult">${observationHtml(observations.get(statusKey), false)}</div>
    <div id="readOnlyLogResult">${observationHtml(observations.get(logKey), true)}</div>`;
  body.prepend(panel);
  const query = async (url, key) => {
    observations.set(key, "loading");
    renderDrawer();
    try {
      observations.set(key, await api(url));
    } catch {
      observations.set(key, { status: "unavailable" });
    }
    if (state.drawerRunId === id) renderDrawer();
  };
  const suffix = "?id=" + encodeURIComponent(id);
  panel.querySelector("#readOnlyStatusBtn").addEventListener("click", () => query("/api/live_status" + suffix, statusKey));
  panel.querySelector("#readOnlyLogBtn").addEventListener("click", () =>
    query("/api/live_log" + suffix + "&task=" + encodeURIComponent(task), logKey));
};
