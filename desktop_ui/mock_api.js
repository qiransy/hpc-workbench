"use strict";

(function () {
  const originalFetch = window.fetch.bind(window);
  let activeScenario = "disconnected";
  let lastTestAt = 0;

  const CONNECTIONS = [
    { id: "conn_demo_east", label: "DemoCluster-East (Registered)" },
    { id: "conn_demo_west", label: "DemoCluster-West (Registered)" }
  ];

  const MIXED_JOBS = [
    {
      id: "90101",
      scheduler_state: "RUNNING",
      exit_code: null,
      source: "queue",
      project: { label: "SynthMol-A", run_id: "run_004" },
      program_status: "running"
    },
    {
      id: "90102_0",
      scheduler_state: "PENDING",
      exit_code: null,
      source: "queue",
      project: { label: "SynthMol-A", run_id: "run_005" },
      program_status: "unverified"
    },
    {
      id: "90103",
      scheduler_state: "COMPLETED",
      exit_code: "0:0",
      source: "history",
      project: { label: "SynthMol-A", run_id: "run_002" },
      program_status: "succeeded"
    },
    {
      id: "90104",
      scheduler_state: "COMPLETED",
      exit_code: "0:0",
      source: "history",
      project: { label: "SynthCluster-B", run_id: "run_003" },
      program_status: "failed"
    },
    {
      id: "90105",
      scheduler_state: "FAILED",
      exit_code: "1:0",
      source: "history",
      project: { label: "SynthCluster-B", run_id: "run_001" },
      program_status: "failed"
    },
    {
      id: "90106",
      scheduler_state: "RUNNING",
      exit_code: null,
      source: "queue",
      project: null,
      program_status: "unverified"
    },
    {
      id: "90107",
      scheduler_state: "UNKNOWN",
      exit_code: null,
      source: "unconfirmed",
      project: null,
      program_status: "unverified"
    }
  ];

  const JOB_LOGS = {
    "90101": {
      status: "ok",
      program_status: "running",
      text: [
        "Synthetic solver run started (offline UI preview only)",
        "Step 1/4 converged: E = -152.418203 Eh",
        "Step 2/4 optimizing gradient norm: 0.00142",
        "Literal safety probe: <script>xss_test</script> & <b>not html</b>"
      ].join("\n")
    },
    "90102_0": {
      status: "not_found",
      program_status: "unverified",
      text: ""
    },
    "90103": {
      status: "ok",
      program_status: "succeeded",
      text: [
        "Conformer search completed: 6 conformers within 6.0 kcal/mol",
        "CREST TERMINATED NORMALLY"
      ].join("\n")
    },
    "90104": {
      status: "ok",
      program_status: "failed",
      text: [
        "Macro iteration 120: deltaE = 4.21e-03",
        "Macro iteration 125: SCF convergence failed",
        "ORCA FINISHED BY ERROR TERMINATION"
      ].join("\n")
    },
    "90105": {
      status: "ok",
      program_status: "failed",
      text: [
        "Link 502 aborted after maximum cycles",
        "Error termination via Lnk1e"
      ].join("\n")
    },
    "90106": {
      status: "unverified",
      program_status: "unverified",
      text: ""
    },
    "90107": {
      status: "unverified",
      program_status: "unverified",
      text: ""
    }
  };

  function jsonResponse(status, body) {
    return Promise.resolve(
      new Response(JSON.stringify(body), {
        status,
        headers: { "Content-Type": "application/json; charset=utf-8" }
      })
    );
  }

  function snapshotForScenario(connId) {
    if (activeScenario === "not_configured") {
      return {
        connection_id: null,
        status: "disconnected",
        last_success_at: null,
        retry_after_seconds: 30,
        jobs: [],
        error_key: "connection_not_configured"
      };
    }
    if (activeScenario === "disconnected") {
      return {
        connection_id: null,
        status: "disconnected",
        last_success_at: null,
        retry_after_seconds: 30,
        jobs: [],
        error_key: null
      };
    }
    if (activeScenario === "first_failure") {
      return {
        connection_id: connId || "conn_demo_east",
        status: "stale",
        last_success_at: null,
        retry_after_seconds: 30,
        jobs: [],
        error_key: "connection_unavailable"
      };
    }
    if (activeScenario === "stale_cached") {
      return {
        connection_id: connId || "conn_demo_east",
        status: "stale",
        last_success_at: "2026-12-11T00:52:10Z",
        retry_after_seconds: 30,
        jobs: MIXED_JOBS.map((j) => ({ ...j, project: j.project ? { ...j.project } : null })),
        error_key: "connection_unavailable"
      };
    }
    if (activeScenario === "empty") {
      return {
        connection_id: connId || "conn_demo_east",
        status: "connected",
        last_success_at: new Date().toISOString(),
        retry_after_seconds: 30,
        jobs: [],
        error_key: null
      };
    }
    return {
      connection_id: connId || "conn_demo_east",
      status: "connected",
      last_success_at: new Date().toISOString(),
      retry_after_seconds: 30,
      jobs: MIXED_JOBS.map((j) => ({ ...j, project: j.project ? { ...j.project } : null })),
      error_key: null
    };
  }

  window.fetch = async function (input, init = {}) {
    const rawUrl = typeof input === "string" ? input : input.url;
    const parsed = new URL(rawUrl, window.location.href);
    const pathname = parsed.pathname;

    if (pathname.endsWith("/api/connections")) {
      if (activeScenario === "not_configured") {
        return jsonResponse(200, { mode: "live-readonly", connections: [], selected: null });
      }
      const selected = activeScenario === "disconnected" ? null : "conn_demo_east";
      return jsonResponse(200, { mode: "live-readonly", connections: CONNECTIONS, selected });
    }

    if (pathname.endsWith("/api/connect")) {
      let body = {};
      try {
        body = JSON.parse(init.body || "{}");
      } catch {
        body = {};
      }
      const id = body.id;
      if (activeScenario === "not_configured" || !CONNECTIONS.some((c) => c.id === id)) {
        return jsonResponse(404, { error_key: "connection_not_configured" });
      }
      const now = Date.now();
      if (now - lastTestAt < 1000 && activeScenario !== "disconnected") {
        return jsonResponse(429, { error_key: "rate_limited", retry_after_seconds: 30 });
      }
      lastTestAt = now;
      if (activeScenario === "disconnected") {
        activeScenario = "mixed";
        updatePreviewButtons();
      }
      return jsonResponse(200, snapshotForScenario(id));
    }

    if (pathname.endsWith("/api/jobs")) {
      const snap = snapshotForScenario(activeScenario === "disconnected" ? null : "conn_demo_east");
      return jsonResponse(200, snap);
    }

    if (pathname.endsWith("/api/job")) {
      const jobId = parsed.searchParams.get("id");
      const snap = snapshotForScenario("conn_demo_east");
      const job = snap.jobs.find((j) => j.id === jobId);
      if (!job) {
        return jsonResponse(404, { error_key: "not_found" });
      }
      const log = JOB_LOGS[jobId] || { status: "unavailable", program_status: job.program_status, text: "" };
      return jsonResponse(200, { job, log });
    }

    return originalFetch(input, init);
  };

  function updatePreviewButtons() {
    document.querySelectorAll("[data-preview-scenario]").forEach((btn) => {
      btn.classList.toggle("btn-primary", btn.dataset.previewScenario === activeScenario);
    });
  }

  window.addEventListener("DOMContentLoaded", () => {
    const initial = new URLSearchParams(window.location.search).get("scenario");
    if (initial && ["disconnected", "not_configured", "mixed", "empty", "stale_cached", "first_failure"].includes(initial)) {
      activeScenario = initial;
    }
    updatePreviewButtons();

    document.querySelectorAll("[data-preview-scenario]").forEach((btn) => {
      btn.addEventListener("click", () => {
        activeScenario = btn.dataset.previewScenario;
        updatePreviewButtons();
        window.dispatchEvent(new CustomEvent("workbench:reload"));
      });
    });
  });
})();
