// The launcher serves these controls only in the isolated simulator.
const previousHome = renderHomeView;
let policyDemoResults = [];
const policyCaps = {
  max_cpus_per_task: "modal.policyCpus",
  max_mem_gb: "modal.policyMem",
  max_walltime_hours: "modal.policyWall",
  max_array_tasks: "modal.policyArray",
};
const policyCSV = (input) => input.split(",").map((value) => value.trim()).filter(Boolean);

openEnablePolicyModal = function () {
  const templates = state.context.policy_templates || [];
  if (!templates.length) {
    toast(t("multiPolicy.noTemplates"), true);
    return;
  }
  showModal(`
    <h3 class="card-title">${esc(t("multiPolicy.create"))}</h3>
    <p class="card-subtitle">${esc(t("multiPolicy.scope"))}</p>
    <strong>${esc(t("multiPolicy.shared"))}</strong>
    <div class="form-grid">
      <label class="field">${esc(t("modal.policyMaxSub"))}<input id="multiPolicyLimit" type="number" min="1" value="5"></label>
      <label class="field">${esc(t("modal.policyHours"))}<input id="multiPolicyHours" type="number" min="1" value="12"></label>
    </div>
    <strong>${esc(t("multiPolicy.pick"))}</strong>
    <button class="btn btn-sm" id="selectDemoTemplates">${esc(t("multiPolicy.selectExamples"))}</button>
    <div style="max-height:48vh;overflow:auto;margin-block:8px">
      ${templates.map((rule, i) => `<label style="display:block"><input type="checkbox" data-template-select="${i}">
          ${esc(rule.program)} · ${esc(rule.template_run_id)} · ${esc(rule.note)}
        </label>`).join("")}
      <strong>${esc(t("multiPolicy.changes"))}</strong>
      ${templates.map((rule, i) => `<section hidden class="evidence-box" style="margin-block:6px" data-template-card="${i}">
        <strong>${esc(rule.program)} · ${esc(rule.template_run_id)} · ${esc(rule.revision)}</strong>
        <div>
          <div class="mono" style="overflow-wrap:anywhere">SHA-256 ${esc(rule.hash)}</div>
          <div class="form-grid">
            <label class="field">${esc(t("modal.policyPartitions"))}
              <input class="mono" data-rule-partitions value="${esc(rule.partitions.join(", "))}"></label>
            ${Object.entries(policyCaps).map(([key, label]) => `<label class="field">${esc(t(label))}
                <input type="number" data-cap="${key}" value="${esc(rule.limits[key])}"></label>`).join("")}
          </div>
          ${rule.coordinate_paths.map((path) => `<label style="display:block"><input type="checkbox" data-coordinates="${esc(path)}">
              ${esc(t("multiPolicy.coordinates", {path}))}</label>`).join("")}
          ${rule.science.map((field, index) => `<div class="form-grid" data-science="${index}">
            <label><input type="checkbox" data-science-enabled> ${esc(t(field.label_key))} · <span class="mono">${esc(field.path)}</span></label>
            ${field.kind === "range" ? `<div class="toolbar-inline">
              <label>${esc(t("multiPolicy.minimum"))}<input type="number" step="any" data-science-min value="${esc(field.value)}"></label>
              <label>${esc(t("multiPolicy.maximum"))}<input type="number" step="any" data-science-max value="${esc(field.value)}"></label>
            </div>` : `<label>${esc(t("multiPolicy.choices"))}<input data-science-values value="${esc(field.value)}"></label>`}
          </div>`).join("")}
        </div>
      </section>`).join("")}
    </div>
    <div class="modal-actions">
      <button class="btn" id="modalCloseBtn">${esc(t("modal.cancelBtn"))}</button>
      <button class="btn btn-primary" id="confirmMultiPolicy">${esc(t("multiPolicy.confirm"))}</button>
    </div>`);
  const cards = [...document.querySelectorAll("[data-template-card]")];
  const selectors = [...document.querySelectorAll("[data-template-select]")];
  const toggle = (i) => { cards[i].hidden = !selectors[i].checked; };
  selectors.forEach((input, i) => input.addEventListener("change", () => toggle(i)));
  document.getElementById("selectDemoTemplates").addEventListener("click", () => {
    const ids = new Set(Object.values(state.context.demo_cases || {}).map((row) => row.template));
    for (const [index, selector] of selectors.entries()) {
      selector.checked = ids.has(templates[index].template_run_id);
      toggle(index);
    }
  });
  document.getElementById("modalCloseBtn").addEventListener("click", closeModal);
  const confirm = document.getElementById("confirmMultiPolicy");
  confirm.addEventListener("click", async () => {
    const rules = [];
    for (const [index, card] of cards.entries()) {
      if (!selectors[index].checked) continue;
      const selected = templates[index];
      const scientific_fields = {};
      for (const item of card.querySelectorAll("[data-science]")) {
        if (!item.querySelector("[data-science-enabled]").checked) continue;
        const field = selected.science[Number(item.dataset.science)];
        const fieldScope = field.kind === "range" ? {kind: "range", min: Number(item.querySelector("[data-science-min]").value),
          max: Number(item.querySelector("[data-science-max]").value)}
          : {kind: "choices", values: policyCSV(item.querySelector("[data-science-values]").value)};
        (scientific_fields[field.path] ||= {})[field.id] = fieldScope;
      }
      rules.push({template_run_id: selected.template_run_id, revision: selected.revision, hash: selected.hash,
        partitions: policyCSV(card.querySelector("[data-rule-partitions]").value),
        limits: Object.fromEntries([...card.querySelectorAll("[data-cap]")].map((input) => [input.dataset.cap, Number(input.value)])),
        coordinate_paths: [...card.querySelectorAll("[data-coordinates]:checked")].map((input) => input.dataset.coordinates),
        scientific_fields});
    }
    if (!rules.length) return toast(t("multiPolicy.selectOne"), true);
    confirm.disabled = true;
    try {
      await api("/api/auto_policy", {action: "enable", payload: {rules,
        max_submissions: Number(document.getElementById("multiPolicyLimit").value),
        valid_hours: Number(document.getElementById("multiPolicyHours").value)}});
      policyDemoResults = [];
      closeModal();
      toast(t("multiPolicy.enabled", {count: rules.length}));
      await refreshAll();
    } catch (error) {
      toast(error.message, true);
      confirm.disabled = false;
    }
  });
};

function policyRow(rule, actions = "") {
  const template = state.context.policy_templates?.find((item) => item.template_run_id === rule.template_run_id && item.hash === rule.hash);
  const fieldLabel = (path, key) => {
    const field = template?.science.find((item) => item.path === path && item.id === key);
    return field ? t(field.label_key) : key;
  };
  const changes = Object.entries(rule.scientific_fields).flatMap(([path, fields]) => Object.keys(fields).map((key) => fieldLabel(path, key)));
  if (rule.coordinate_paths.length) changes.unshift(t("multiPolicy.structure"));
  return `<details class="evidence-box" style="margin-block:4px"><summary>
    ${esc(template?.program || rule.stages.join(", "))} · ${esc(rule.template_run_id)} · ${esc(changes.join(" · ") || t("multiPolicy.frozen"))}
    <span class="pill pill-neutral">${esc(t("policy." + rule.status))}</span></summary>
      <div class="mono" style="overflow-wrap:anywhere">SHA-256 ${esc(rule.hash)}</div>
      <div>${esc(t("policy.partitions"))}${esc(rule.partitions.join(", "))}</div>
      <div>${esc(t("policy.limitsFmt", {cpus:rule.limits.max_cpus_per_task,mem:rule.limits.max_mem_gb,
        wall:rule.limits.max_walltime_hours,arr:rule.limits.max_array_tasks}))}</div>
      <div>${esc(t("policy.xyzWhitelist"))}${esc(rule.coordinate_paths.join(", ") || t("multiPolicy.none"))}</div>
      ${Object.entries(rule.scientific_fields).flatMap(([path, fields]) => Object.entries(fields).map(([key, scope]) =>
        `<div class="mono">${esc(path)} · ${esc(fieldLabel(path, key))} · ${esc(scope.kind === "range" ? scope.min + " – " + scope.max : scope.values.join(", "))}</div>`)).join("")}
      ${actions}</details>`;
}

const previousPolicyDetail = openPolicyDetailModal;
openPolicyDetailModal = function () {
  const policy = state.context.auto_policy || {};
  if (!policy.rules) {
    previousPolicyDetail();
    return;
  }
  showModal(`
    <h3 class="card-title">${esc(t("multiPolicy.details"))}</h3>
    <p>${esc(t("multiPolicy.summary", {count: policy.rules.length, time: policy.expires_at}))}</p>
    ${policy.rules.map((rule) => policyRow(rule, ["enabled", "paused"].includes(policy.status) && rule.status !== "revoked" ? `<div class="toolbar-inline">
        <button class="btn btn-sm" data-policy-rule="${esc(rule.rule_id)}" data-rule-action="${rule.status === "paused" ? "resume" : "pause"}">
          ${esc(t(rule.status === "paused" ? "policy.resumeBtn" : "policy.pauseBtn"))}</button>
        <button class="btn btn-sm" data-policy-rule="${esc(rule.rule_id)}" data-rule-action="revoke">${esc(t("policy.revokeBtn"))}</button>
      </div>` : "")).join("")}
    <div class="modal-actions"><button class="btn" id="modalCloseBtn">${esc(t("modal.closeBtn"))}</button></div>`);
  document.getElementById("modalCloseBtn").addEventListener("click", closeModal);
  for (const button of document.querySelectorAll("[data-policy-rule]")) button.addEventListener("click", async () => {
    button.disabled = true;
    try {
      await api("/api/auto_policy", {action: button.dataset.ruleAction, payload: {rule_id: button.dataset.policyRule}});
      await refreshAll();
      openPolicyDetailModal();
    } catch (error) {
      toast(error.message, true);
      button.disabled = false;
    }
  });
};

function manualEvidence(result) {
  const evidence = result.evidence;
  if (!evidence) return "";
  const oneLine = (value) => value.replace(/\r?\n[ \t]*/g, " ");
  return `<div class="policy-field-evidence" style="margin-left:12px">
    ${evidence.rows.map((row) => {
      const scope = row.scope;
      const allowed = !scope ? t("multiPolicy.fieldUnauthorized") : scope.kind === "range"
        ? t("multiPolicy.fieldRange", {min: scope.min, max: scope.max})
        : t("multiPolicy.fieldChoices", {values: scope.values.join(", ")});
      return `<div style="overflow-wrap:anywhere">${esc(t("multiPolicy.fieldContrast", {
        field: t(row.label_key), before: oneLine(row.before), after: oneLine(row.after), allowed,
      }))}</div>`;
    }).join("")}
    <details><summary>${esc(t("multiPolicy.viewFullDiff", {run: evidence.template_run_id, rev: evidence.revision}))}</summary>
      <pre class="mono" style="max-height:280px;overflow:auto">${esc(evidence.diff)}</pre>
    </details>
  </div>`;
}

renderHomeView = function (host) {
  previousHome(host);
  if (state.context.auto_policy?.status === "disabled") policyDemoResults = [];
  const policy = state.context.auto_policy || {};
  const meta = host.querySelector(".policy-meta-row");
  const banner = host.querySelector(".policy-banner");
  const exhausted = policy.status === "enabled" && policy.remaining_submissions === 0;
  if (banner) {
    host.prepend(banner);
    banner.querySelector(".policy-headline > span").textContent = t(policy.status === "enabled" && !exhausted ? "multiPolicy.auto" : "multiPolicy.manual");
    if (exhausted) {
      banner.querySelector(".policy-headline .pill").textContent = t("multiPolicy.exhausted");
      document.getElementById("topPolicyText").textContent = t("multiPolicy.exhausted");
    }
    banner.querySelector(".policy-headline .mono")?.remove();
    const enable = banner.querySelector("#enablePolicyBtn");
    if (enable) enable.textContent = t("multiPolicy.auto");
  }
  if (policy.rules && meta) {
    meta.textContent = Number.isInteger(policy.remaining_submissions)
      ? t("multiPolicy.quota", {used: policy.max_submissions - policy.remaining_submissions,
          left: policy.remaining_submissions, time: new Date(policy.expires_at).toLocaleString(state.locale)})
      : t("policy." + policy.status);
    meta.insertAdjacentHTML("afterend", policy.rules.map((rule) => policyRow(rule)).join(""));
  }
  const card = [...host.querySelectorAll(".kpi-card")].find((item) => item.querySelector(".kpi-label")?.textContent === t("kpi.policy"));
  if (policy.rules && card) card.querySelector(".kpi-sub").textContent = t("multiPolicy.ruleCount", {count: policy.rules.length});
  const actions = host.querySelector(".policy-actions");
  if (actions && policy.rules && policy.status === "enabled" && !exhausted) {
    const simulate = document.createElement("button");
    simulate.id = "simulatePolicyCases";
    simulate.className = "btn btn-sm";
    simulate.textContent = t("multiPolicy.simulate");
    actions.append(simulate);
    simulate.addEventListener("click", async () => {
      simulate.disabled = true;
      try {
        const result = await api("/api/simulate_policy_cases", {});
        policyDemoResults = result.results;
        await refreshAll();
      } catch (error) {
        toast(error.message, true);
        simulate.disabled = false;
      }
    });
  }
  if (policyDemoResults.length) {
    const output = document.createElement("section");
    output.id = "multiPolicySimulationResults";
    output.className = "evidence-box";
    output.innerHTML = `<strong>${esc(t("multiPolicy.simulationTitle"))}</strong>
      ${policyDemoResults.map((row) => `<div style="margin-top:5px"><b>${esc(row.program)} · ${esc(row.run_id)}</b> ·
        ${esc(t("multiPolicy.case." + row.case))} · ${esc(t("multiPolicy.result." + row.status))}
        ${!row.evidence && (row.status === "manual" || row.status === "uncertain") ? " · " + esc(row.reason) : ""}
        ${manualEvidence(row)}</div>`).join("")}`;
    host.querySelector(".policy-banner")?.after(output);
  }
};

setInterval(() => {
  const policy = state.context?.auto_policy;
  if (state.view === "home" && ["enabled", "paused"].includes(policy?.status) && Date.parse(policy.expires_at) <= Date.now()) {
    refreshAll().catch((error) => toast(error.message, true));
  }
}, 1000);
