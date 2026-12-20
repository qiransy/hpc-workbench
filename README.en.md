<div align="center">

<img src="https://raw.githubusercontent.com/qiransy/hpc-workbench/v0.3.0-beta.1/assets/Flow-Route.png" width="84" height="84" alt="HPC Workbench icon">

# HPC Workbench

**A Native Windows Slurm Desktop Workbench for AI-Agent-Assisted Research**

Windows x64 · [简体中文](README.md) · English

**Public Beta v0.3.0-beta.1** · Batch approvals and submission · [Download EXE](https://github.com/qiransy/hpc-workbench/releases/download/v0.3.0-beta.1/HPCWorkbench.exe) · [Release notes](https://github.com/qiransy/hpc-workbench/releases/tag/v0.3.0-beta.1)

**Stable v0.2.0** · Read-only monitoring · [Download EXE](https://github.com/qiransy/hpc-workbench/releases/download/v0.2.0/HPCWorkbench.exe) · [Release notes](https://github.com/qiransy/hpc-workbench/releases/tag/v0.2.0)

</div>

> The features and screenshots below show **v0.3.0-beta.1**. Live batch submission is still awaiting field testing. Try `.\HPCWorkbench.exe --simulate` first.
> To run from source, use the [Beta source tree](https://github.com/qiransy/hpc-workbench/tree/v0.3.0-beta.1). The default branch retains the stable code.

**HPC Workbench** is a general-purpose **Slurm desktop workbench for Windows x64**, built around an explicit human-in-the-loop workflow for **AI-agent-assisted scientific computing**:

```text
AI Agent prepares inputs & batch drafts  ──▶  Researcher reviews diffs, approves, or scopes rules  ──▶  Workbench freezes, deduplicates, submits & tracks diagnostics
```

It is discipline-agnostic and does not hardcode fixed workflows or solver roles. **Each task declares its own calculation purpose**—with CREST, Gaussian, and ORCA as the initial set of structured input adapters (for example, Gaussian may run single-point energy or geometry optimization, ORCA may run geometry optimization or property/NQCC calculations, and CREST may run conformer searches, while any other Slurm workload is tracked in the same queue and ledger).

<p align="center">
  <img src="https://raw.githubusercontent.com/qiransy/hpc-workbench/v0.3.0-beta.1/assets/desktop-overview-en.png" width="920" alt="HPC Workbench English overview in isolated simulation mode">
  <br>
  <sub>English desktop overview (isolated simulation mode): live Slurm queue on the left; items needing attention, calculation workflows, and local progress on the right</sub>
</p>

---

## Quick Start

### Option 1: Run the Windows x64 Beta EXE

Download [`HPCWorkbench.exe` from `v0.3.0-beta.1`](https://github.com/qiransy/hpc-workbench/releases/download/v0.3.0-beta.1/HPCWorkbench.exe) and launch it directly (Windows 10/11 systems typically include Microsoft Edge WebView2 Runtime).

- **Direct Entry Without Blocking Setup**: Launch straight into the workspace even while disconnected—import local project folders, inspect local project ledgers and workflows, and review persistent approval history offline.
- **Reuse Local Connections**: No username, password, or SSH key forms are presented. Existing local Bitvise profiles are reused, and cluster connectivity is verified when submitting or reconciling receipts.

### Option 2: Run from Source or Try Simulation Mode

Verified environment: Windows x64, Python `3.12.10`, Microsoft Edge WebView2 Runtime.

Run `.\HPCWorkbench.exe --simulate` from the download folder. From a fresh source checkout, use `--simulate --no-open` below and open the printed loopback URL in your browser. For the native window, build the host first with 64-bit Python, PyInstaller 6.22.3, pefile and the .NET Framework 4.x C# compiler. Extract Microsoft.Web.WebView2 SDK 1.0.3856.49 and run `.\build_hpc_desktop.ps1 -WebView2Sdk "<SDK directory>"`.

```powershell
# 1. Isolated simulation mode (recommended first run: synthetic project & 3 demo batches, zero live cluster contact)
# Run the downloaded EXE in isolated simulation mode
.\HPCWorkbench.exe --simulate

# Or run from the source directory
python -B hpc_desktop.py --simulate

# 2. Headless loopback mode without native window (prints local URL for browser inspection)
python -B hpc_desktop.py --simulate --no-open

# 3. Live desktop mode (optionally pre-register one or more project folders via --project)
python -B hpc_desktop.py
python -B hpc_desktop.py --project "<workbench-project-or-folder>"

# 4. Run full offline regression suite (87 unit and integration tests)
python -B -m unittest discover -q
```

---

## Key Capabilities

### 1. Native Windows Desktop Experience & Bilingual UI

- **Native WebView2 Host**: Defaults to `1180×800` logical resolution with Windows DPI scaling support, window size/position persistence, custom application icon, and zero Edge guest-mode chrome.
- **Locked-Down Loopback Security**: Each window runs an isolated `127.0.0.1` loopback service scoped by a per-window random token, disabling DevTools, downloads, autofill, and arbitrary cross-origin navigation while exposing a fixed repository shortcut to GitHub.
- **Full Simplified Chinese & English Parity**: 577 synchronized locale keys with instant top-bar switching (`中 / EN`); user-defined task names, notes, inputs, and raw diagnostic logs keep their original text.

### 2. Project Management, Local History & Live Slurm Queue

- **Compact Top Toolbar**: Combines project switching, native Windows folder import, an on-demand connection popover, a permanent Approval Center button with a live pending badge, refresh, GitHub link, and language switch.
- **Clear Local vs. Live Separation**: The overview summarizes locally saved project progress, decisions, and recent results, while the left sidebar shows live Slurm queue items (`Current project` and `All jobs` scopes, search, and five state filters) once connected.
- **Reliable Manual Disconnect**: Disconnecting immediately stops polling, clears the live queue, and advances `connection_epoch` so late in-flight responses never overwrite the UI while offline history remains browsable.

### 3. Permanent Approval Center: Pending, History & Auto-Approval Rules

Always accessible from the top bar—even with zero pending items or while disconnected:

- **Pending**: Batch-approval-first layout, with single-item review and receipt reconciliation preserved for ungrouped drafts or open questions.
- **Approval History**: Reads persistent per-run `history[]` records and `policy.events` lifecycle logs offline, clearly separating **approval decisions** (batch / manual / auto / returned) from **job receipts** (submitted / unconfirmed / not submitted) without fabricating approvals from ordinary job history.
- **Auto-Approval Rules**: Prioritizes lightweight coordinate-only authorization while keeping advanced multi-template and scientific-field range configuration collapsed on demand.

### 4. Consistent Batch Grouping, Common Settings & Variant Diff Review

When an AI Agent prepares drafts via `python hpc_cli.py draft --project "<project>" --stage "<tool>" --script "<script>" --inputs "<input>" --batch-id <id> --purpose "<declared purpose>"`, the backend groups tasks by strict byte-level consistency:

- **Shared Settings at a Glance**: Drafts that differ only in atomic coordinates are grouped together with software, declared purpose, Slurm resources, coordinate file path, atom count, and server-parsed settings. Expand members, check any subset, or select/clear all, then submit the reviewed selection in a single `batch_approve` call.
- **Strict Variant Isolation**: Any change to non-coordinate settings, scripts, or resources splits the draft into a separate variant group that cannot be mixed into the same batch submission, highlighting server-verified `changes[]` (before → after).
- **Single-Item Return for Revision**: Return any draft with a required reason (`return_for_revision`), locking the old revision against submission. The UI truthfully reports that the draft was returned and requires re-approval after revision—never claiming an external Agent received it.

<p align="center">
  <img src="https://raw.githubusercontent.com/qiransy/hpc-workbench/v0.3.0-beta.1/assets/batch-approval.png" width="920" alt="Batch approval grouping and shared calculation settings (Chinese UI, simulation mode)">
  <br>
  <sub>Batch Approval (Chinese UI, simulation mode): identical-setting drafts grouped with shared parameters, resources, and member checkboxes</sub>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/qiransy/hpc-workbench/v0.3.0-beta.1/assets/batch-variant-diff.png" width="920" alt="Variant group diff comparison (Chinese UI, simulation mode)">
  <br>
  <sub>Variant Diff Review (Chinese UI, simulation mode): drafts deviating from the batch majority are isolated with server-verified parameter diffs and left unchecked by default</sub>
</p>

### 5. Coordinate-Only Auto-Approval (Agent-Triggered, Workbench-Verified)

- After reviewing a frozen batch group, researchers can optionally authorize **coordinate-only submissions** with a shared submission quota (`1–100`) and validity window (up to `168` hours), strictly bound to the project, target cluster, exact settings group, and element ordering.
- **Explicit Trigger Boundary**: Auto-approval is triggered only when an Agent explicitly invokes `hpc_cli.py submit-auto` for a target revision. **Enabling a rule, refreshing, or background polling never auto-submits backlogged drafts.**
- Rules can be **paused, resumed, or revoked** at any time; out-of-bounds parameter changes are routed back to manual review.

<p align="center">
  <img src="https://raw.githubusercontent.com/qiransy/hpc-workbench/v0.3.0-beta.1/assets/auto-approval-rules.png" width="920" alt="Coordinate-only auto-approval rules (Chinese UI, simulation mode)">
  <br>
  <sub>Auto-Approval Rules (Chinese UI, simulation mode): explicit Agent-trigger notice, quota/expiration tracking, bound settings group, resource limits, and pause/revoke actions</sub>
</p>

### 6. Frozen Revisions, Deduplication & Interrupted-Receipt Reconciliation

- **Frozen Manifests & Stale Guards**: Each batch review binds SHA-256 file manifests, a review token, and `connection_epoch`. Changing selection, order, draft revision/hash, project, or cluster connection immediately invalidates the open review and requires re-review.
- **Action Mutual Exclusion**: Review, batch/single submission, coordinate-only authorization, draft return, and reconciliation share a unified lock to prevent concurrent duplicate requests.
- **Five-State Receipts & Safe Recovery**: Results strictly distinguish `Submitted` (requires a Job ID), `Receipt unconfirmed`, `Confirmed not submitted`, `No receipt (outcome unknown)`, and `Not attempted`. On network drops or truncated/malformed HTTP responses, the UI holds the submit lock and queries local `receipt` per frozen item—**never auto-retrying a batch**. Reconciling an unconfirmed row updates the exact `(project, run_id, revision, hash)` row in place with the confirmed Job ID and removes the stale button.

### 7. Calculation Workflows, Failure Reasons & Scoped Log Diagnostics

- **Task-Declared Workflows**: Renders stages from structured backend data with input sources (`input` or `upstream`) and failure summaries—never inventing dependencies from task order or hardcoding software chains.
- **Prominent Failure Diagnosis**: Highlights the failure category and reason at the top of the detail view (such as SCF non-convergence, optimization step limit exceeded, or abnormal program termination), plus optimization progress and convergence criteria when available.
- **Strict Five-Category State Distinction**: Separates **Calculation failed**, **Scheduler failed**, **Connection failed**, **Log unavailable**, and **Result unconfirmed**, never inferring calculation causes from Slurm exit codes alone. Restricted diagnostic logs stay collapsed by default and render strictly as plain text.

<p align="center">
  <img src="https://raw.githubusercontent.com/qiransy/hpc-workbench/v0.3.0-beta.1/assets/failure-diagnostics.png" width="920" alt="Calculation failure reason and scoped diagnostic log (Chinese UI, simulation mode)">
  <br>
  <sub>Failure Diagnostics (Chinese UI, simulation mode): prominent failure reason card with expandable plain-text scoped diagnostic logs and technical scheduler details</sub>
</p>

---

## Verification Status & Beta Boundaries

| Area | Status | Details |
| :--- | :--- | :--- |
| Offline Automated Regression | **Passed (87 tests)** | `python -B -m unittest discover -q` covering batch grouping, diff verification, frozen tokens, interrupted receipts, return-for-revision, persistent history, policy engine, and queue parsing |
| Native WebView2 Fault Injection & Simulated Batch Flow | **Passed** | Verified at `1180×800` and Windows `125%` DPI for zh-CN/EN layouts, truncated-response receipt lookup, delayed-review selection invalidation, submit/policy mutual exclusion, exact reconcile row updates, and simulated batch submission |
| Live Slurm Monitoring & Historical Failure Diagnostics | **Field-tested** | Verified against live Slurm for local connection reuse, project-scoped queue isolation, manual disconnect epoch protection, and historical failed-job diagnostics |
| Live Cluster Batch Submission (New Desktop UI) | **Pending acceptance (Beta)** | `v0.3.0-beta.1` is a public beta; live cluster acceptance of desktop batch submission, receipt reconciliation, and coordinate-only rules will be completed prior to `v0.3.0` |

### Prerequisites & Explicit Non-Claims

- **Platform**: Built and verified on Windows x64 only.
- **Live Cluster Prerequisite**: Online Slurm monitoring and submission require locally configured Bitvise CLI tools (`sexec` / `sftpc`) and `.tlp` profiles.
- **Explicit Boundaries**: The workbench does not provide external Agent delivery acknowledgements (returning a draft records local status only), nor does it support remote job cancellation (`scancel`) or permanent deletion of local ledgers from the desktop UI.
- **Release Asset Integrity**: Refer to the published assets on [GitHub Releases (`v0.3.0-beta.1`)](https://github.com/qiransy/hpc-workbench/releases/tag/v0.3.0-beta.1) for the final packaged binary and checksums.
