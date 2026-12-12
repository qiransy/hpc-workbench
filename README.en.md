<div align="center">

<img src="assets/Flow-Route.png" width="84" height="84" alt="HPC Workbench icon">

# HPC Workbench

**Slurm job monitoring · Local project history · Failure diagnostics & convergence view**

Windows x64 native desktop app | Read-only release v0.2.0

[简体中文](README.md) · English · [**Download Windows x64 EXE**](https://github.com/qiransy/hpc-workbench/releases/download/v0.2.0/HPCWorkbench.exe) · [Release notes](https://github.com/qiransy/hpc-workbench/releases/tag/v0.2.0)

</div>

**HPC Workbench** is a **general-purpose Slurm desktop read-only monitor, local project history viewer, and scoped failure-diagnostics tool** for Windows x64. It is discipline- and solver-agnostic—suitable for scientific and engineering workloads running on Slurm—allowing users to browse local project ledgers offline, reuse existing local Bitvise connections to inspect project-scoped or account-wide queues and accounting history, disconnect cleanly on demand, and inspect scheduler exit codes, program termination states, and scoped diagnostic logs (with built-in structured parsing for Gaussian array failure reasons, optimization progress, and four convergence criteria).

> **Current release**: `v0.2.0`
> **Verified environment**: Windows x64, CPython `3.12.10`, PyInstaller `6.22.3`, Microsoft Edge WebView2 Runtime (native desktop host window wrapping a per-window token-scoped loopback service)

<p align="center">
  <img src="assets/desktop-overview-en.png" width="900" alt="HPC Workbench desktop overview in English using synthetic demo data">
  <br>
  <sub>Desktop overview in English using synthetic demo data (switch languages via the top-right <code>中文 / EN</code> button)</sub>
</p>

---

## Quick Start

Download [`HPCWorkbench.exe`](https://github.com/qiransy/hpc-workbench/releases/download/v0.2.0/HPCWorkbench.exe) and double-click it to launch (Windows 10/11 systems typically include Microsoft Edge WebView2 Runtime).

```powershell
# 1. Run desktop app from source (optionally pre-register one or more folders via --project)
python -B hpc_desktop.py
python -B hpc_desktop.py --project "<workbench-project-or-folder>"

# 2. Standalone browser offline synthetic demo (isolated from the desktop monitor)
python -B hpc_workbench_trial.py

# 3. Run full regression suite (57 unit and integration tests)
python -B -m unittest -q test_hpc_desktop test_hpc_workbench test_hpc_trial_readonly test_hpc_trial_policy
```

- **UI Language**: Defaults to Simplified Chinese (`zh-CN`) and toggles to English via `中 / EN` in the top-right bar (`desktop_ui/locales/zh-CN.json` and `en.json` share 213 synchronized keys; project records, notes, and raw diagnostic lines retain their original text).
- **Rebuilding the EXE (optional)**: On 64-bit Windows with Python, `PyInstaller 6.22.3`, .NET Framework 4.x (`csc.exe`), and `Microsoft.Web.WebView2` SDK `1.0.3856.49`, run `.\build_hpc_desktop.ps1 -WebView2Sdk "<sdk-dir>"`. The build compiles the native `HpcWorkbenchWindow.cs` host, embeds and byte-verifies the `assets/Flow-Route.ico` PE icon, and bundles only the 5 production UI files (excluding `preview.html` and `mock_api.js`).

---

## Core Architecture & Capabilities

### 1. Native WebView2 Window & Direct Launch

- **Direct Entry Without Blocking Prompts**: Launching `HPCWorkbench.exe` or `hpc_desktop.py` opens directly into a native `1200×800` desktop window with the application title-bar icon and no Edge guest-profile banner.
- **Locked-Down Host Security**: `HpcWorkbenchWindow.cs` disables DevTools, default context menus, password/autofill prompts, downloads, permission requests, and cross-origin navigation, allowing only the per-window token-scoped `127.0.0.1` loopback URL.
- **One-Time Read-Only Legacy Inheritance**: Per-user desktop settings live under `%LOCALAPPDATA%\HPCWorkbench\desktop.json` (never bundled in release binaries). On first setup, if a legacy `prefs.json` points to a valid `project.json`, it is inherited once read-only without modifying `prefs.json`.

### 2. Native Folder Import, Offline History & Project Scoping

- **Native Windows Folder Picker**: Clicking **Open / import project** registers existing Workbench projects (`project.json`) or plain research folders (`0` local runs) without writing into the selected directory, persisting across restarts.
- **Project-Scoped & Account-Wide Queue Views**: The left queue defaults to **Current project** so jobs verified for the selected project stay isolated from other projects on the same connection; switch to **All jobs** at any time for the full account view on the active connection.
- **Extended Receipts & Offline History**: Supports merging local receipt records (`receipts.json`) and batched `sacct` lookups covering more than 40 registered job allocations. Local project ledgers remain browsable while disconnected and are clearly labeled as offline snapshots.
- **Project Switching Independent of Connection**: Switching or importing local projects never resets or interrupts the active cluster connection.

### 3. Local Connection Reuse, Manual Disconnect & Read-Only Polling

- **Zero Credential Collection**: The formal desktop UI has no username, password, SSH key, or host entry forms. It reuses local Bitvise profiles from registered projects and local `connections.json`, exposing **connection selection**, **Test / Retest connection**, **Disconnect**, and status indicators.
- **Manual Disconnect & Epoch Guard**: Clicking **Disconnect** immediately stops polling, clears the live sidebar queue, and advances `connection_epoch` so any in-flight responses are discarded while offline local project records remain accessible.
- **Read-Only Sync & Stale Retention**: Queries only `squeue --me` and `sacct` (minimum 30s backoff polling). If connectivity drops unexpectedly, previously synced jobs remain visible under an explicit **Stale** banner.

### 4. Scoped Failure Diagnostics, Optimization Steps & Convergence Criteria

- **Prominent Failure Reason**: For verified Gaussian array tasks, the top of the detail card highlights the failure category and localized reason:
  - `optimization_steps_exceeded` → **Optimization steps exceeded**
  - `scf_not_converged` → **SCF did not converge**
  - `gaussian_error` → **Gaussian abnormal termination**
- **Optimization Progress & 4-Metric Convergence Table**: Displays the candidate ID (`candidate`), optimization step progress bar (`step / max_steps`), and a tabular convergence breakdown (**Maximum Force**, **RMS Force**, **Maximum Displacement**, **RMS Displacement**) with values, thresholds, and highlighted `Pass / Fail` badges.
- **Collapsed Restricted Diagnostic Evidence**: On the remote side, logs are read read-only only after verifying the submission manifest (`candidates.txt`) and byte-for-byte task input equality, stripping coordinates, command lines, and absolute paths. On the frontend, raw diagnostic lines stay collapsed by default inside `<details>` and are rendered strictly via `textContent`.
- **Clear Three-Way State Distinction**: Visually separates **Calculation failed** (red), **Log unavailable** (neutral slate—covering unavailable, not found, and unverified scopes, never inferring calculation failure cause from Slurm exit codes alone), and **Connection failed** (amber—cluster or service connectivity error).

---

## Scope Boundaries & Verification Status

### Explicit Non-Claims

- **Strictly Read-Only Desktop Monitor**: The desktop app contains no simulated approval, job submission (`sbatch`), remote cancellation (`scancel`), record deletion, or automated external Agent notifications. **This release does not claim verified live job submission, live cancellation, automatic approval submission, or automated Agent notifications.** (Offline approval and workflow simulations exist solely in the standalone `hpc_workbench_trial.py` demo.)
- **Connector Prerequisite**: Live Slurm monitoring requires a locally configured Bitvise CLI (`sexec`) and profile (`.tlp`).
- **Platform Scope**: Built and verified on Windows x64 only.

### Verification Summary

| Area | Status | Details |
| :--- | :--- | :--- |
| 57 Automated Regression Tests | Verified | Covers loopback routing, manual disconnect epoch guards, >40-job batched `sacct` history, Gaussian manifest/input verification & evidence parsing, offline ledgers, and policy engine |
| Packaged EXE Integrity | Verified | `dist/HPCWorkbench.exe` verified byte-for-byte against the 5 production UI assets and `HpcWorkbenchWindow.exe`, with intact PE icon and zero preview/config leakage |
| Live Slurm Connection & Manual Disconnect | Verified | Verified in the native desktop window against live Slurm with project isolation and manual disconnect (>30s post-disconnect wait with no queue refill; offline history preserved) |
| Live Gaussian Failure Diagnostics Integration | Verified | End-to-end verified on real failed Gaussian samples and re-packaged into the production EXE; offline browser walkthrough verified all 3 failure reasons, convergence table, collapsed raw evidence, 3-state distinction, and zh-CN/EN toggle |
| Live Active Queue Transitions | Workload-dependent | Real-time external job appearance and `PENDING` → `RUNNING` → terminal transitions can be observed whenever routine active jobs are running |
