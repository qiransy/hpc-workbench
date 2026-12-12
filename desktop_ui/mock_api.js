"use strict";

(function () {
  const originalFetch = window.fetch.bind(window);
  let activeScenario = "disconnected";
  let lastTestAt = 0;

  const CONNECTIONS = [
    { id: "conn_demo_east", label: "DemoCluster-East (Registered)" },
    { id: "conn_demo_west", label: "DemoCluster-West (Registered)" }
  ];

  const PROJECTS = [
    { id: "proj_synth_a", label: "SynthMol-A", kind: "workbench" },
    { id: "proj_synth_b", label: "SynthCluster-B", kind: "folder" }
  ];

  const PROJECT_RUNS = {
    proj_synth_a: [
      { run_id: "90105_27", software: "gaussian", job_id: "90105_27", slurm_state_code: "FAILED" },
      { run_id: "90105_14", software: "gaussian", job_id: "90105_14", slurm_state_code: "COMPLETED" },
      { run_id: "90105_09", software: "gaussian", job_id: "90105_09", slurm_state_code: "FAILED" },
      { run_id: "90105_02", software: "gaussian", job_id: "90105_02", slurm_state_code: "COMPLETED" },
      { run_id: "run_004", software: "gaussian", job_id: "90104", slurm_state_code: "FAILED" },
      { run_id: "run_005", software: "gaussian", job_id: "90102_0", slurm_state_code: "PENDING" }
    ],
    proj_synth_b: [
      { run_id: "run_002", software: "crest", job_id: "90103", slurm_state_code: "COMPLETED" }
    ]
  };

  const MIXED_JOBS = [
    {
      id: "90105_27",
      scheduler_state: "FAILED",
      exit_code: "1:0",
      source: "history",
      project: { id: "proj_synth_a", label: "SynthMol-A", run_id: "90105_27" },
      program_status: "unverified"
    },
    {
      id: "90105_14",
      scheduler_state: "COMPLETED",
      exit_code: "0:0",
      source: "history",
      project: { id: "proj_synth_a", label: "SynthMol-A", run_id: "90105_14" },
      program_status: "unverified"
    },
    {
      id: "90105_09",
      scheduler_state: "FAILED",
      exit_code: "1:0",
      source: "history",
      project: { id: "proj_synth_a", label: "SynthMol-A", run_id: "90105_09" },
      program_status: "unverified"
    },
    {
      id: "90105_02",
      scheduler_state: "COMPLETED",
      exit_code: "0:0",
      source: "history",
      project: { id: "proj_synth_a", label: "SynthMol-A", run_id: "90105_02" },
      program_status: "unverified"
    },
    {
      id: "90104",
      scheduler_state: "FAILED",
      exit_code: "1:0",
      source: "history",
      project: { id: "proj_synth_a", label: "SynthMol-A", run_id: "run_004" },
      program_status: "unverified"
    },
    {
      id: "90102_0",
      scheduler_state: "PENDING",
      exit_code: null,
      source: "queue",
      project: { id: "proj_synth_a", label: "SynthMol-A", run_id: "run_005" },
      program_status: "unverified"
    },
    {
      id: "90103",
      scheduler_state: "COMPLETED",
      exit_code: "0:0",
      source: "history",
      project: { id: "proj_synth_b", label: "SynthCluster-B", run_id: "run_002" },
      program_status: "succeeded"
    },
    {
      id: "90106",
      scheduler_state: "RUNNING",
      exit_code: null,
      source: "queue",
      project: null,
      program_status: "unverified"
    }
  ];

  const JOB_LOGS = {
    "90105_27": {
      status: "ok",
      program_status: "failed",
      reason_code: "optimization_steps_exceeded",
      candidate: "x026",
      step: 70,
      max_steps: 70,
      convergence: {
        maximum_force: { value: 0.000182, threshold: 0.00045, passed: true },
        rms_force: { value: 0.000094, threshold: 0.0003, passed: true },
        maximum_displacement: { value: 0.006412, threshold: 0.0018, passed: false },
        rms_displacement: { value: 0.002935, threshold: 0.0012, passed: false }
      },
      text: [
        "Number of steps exceeded, NStep= 70",
        "Step number 70 out of a maximum of 70",
        "Maximum Force 0.000182 0.000450 YES",
        "RMS Force 0.000094 0.000300 YES",
        "Maximum Displacement 0.006412 0.001800 NO",
        "RMS Displacement 0.002935 0.001200 NO",
        "Literal safety probe: <script>xss_test</script> & <b>not html</b>",
        "Error termination"
      ].join("\n")
    },
    "90105_14": {
      status: "ok",
      program_status: "failed",
      reason_code: "scf_not_converged",
      candidate: "x014",
      step: null,
      max_steps: null,
      convergence: {},
      text: [
        "Convergence failure",
        "Error termination"
      ].join("\n")
    },
    "90105_09": {
      status: "ok",
      program_status: "failed",
      reason_code: "gaussian_error",
      candidate: "x009",
      step: null,
      max_steps: null,
      convergence: {},
      text: "Error termination"
    },
    "90105_02": {
      status: "ok",
      program_status: "succeeded",
      reason_code: null,
      candidate: "x002",
      step: null,
      max_steps: null,
      convergence: {},
      text: "Normal termination of Gaussian"
    },
    "90104": {
      status: "unavailable",
      program_status: "unverified",
      text: ""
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
    "90106": {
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

    if (pathname.endsWith("/api/projects")) {
      return jsonResponse(200, { projects: PROJECTS });
    }

    if (pathname.endsWith("/api/project")) {
      const id = parsed.searchParams.get("id");
      const found = PROJECTS.find((p) => p.id === id);
      if (!found) return jsonResponse(404, { error_key: "not_found" });
      return jsonResponse(200, {
        source: "local",
        project_id: found.id,
        label: found.label,
        runs: PROJECT_RUNS[found.id] || []
      });
    }

    if (pathname.endsWith("/api/projects/pick")) {
      return jsonResponse(200, { status: "cancelled" });
    }

    if (pathname.endsWith("/api/connections")) {
      if (activeScenario === "not_configured") {
        return jsonResponse(200, { mode: "live-readonly", connections: [], selected: null, active: null });
      }
      const selected = activeScenario === "disconnected" ? CONNECTIONS[0].id : "conn_demo_east";
      const active = activeScenario === "disconnected" ? null : "conn_demo_east";
      return jsonResponse(200, { mode: "live-readonly", connections: CONNECTIONS, selected, active });
    }

    if (pathname.endsWith("/api/disconnect")) {
      activeScenario = "disconnected";
      updatePreviewButtons();
      return jsonResponse(200, snapshotForScenario(null));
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
      if (activeScenario === "stale_cached") {
        return jsonResponse(200, {
          job: { ...job },
          log: {
            status: job.project ? "unavailable" : "unverified",
            text: "",
            program_status: job.program_status
          }
        });
      }
      const rawLog = JOB_LOGS[jobId] || { status: "unavailable", program_status: job.program_status, text: "" };
      const detailJob = { ...job, program_status: rawLog.program_status || job.program_status };
      return jsonResponse(200, { job: detailJob, log: rawLog });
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
