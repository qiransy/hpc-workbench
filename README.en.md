<div align="center">

<img src="assets/Flow-Route.png" width="84" height="84" alt="HPC Workbench icon">

# HPC Workbench

**Slurm job monitoring · Local project history**

Windows x64 desktop app | Read-only preview v0.1.0

[简体中文](README.md) · English · [**Download Windows x64 EXE**](https://github.com/qiransy/hpc-workbench/releases/download/v0.1.0/HPCWorkbench.exe) · [Release notes](https://github.com/qiransy/hpc-workbench/releases/tag/v0.1.0)

</div>

**HPC Workbench** is a **general-purpose Slurm desktop read-only monitor and local project history viewer** for Windows x64. It is discipline- and solver-agnostic—suitable for any scientific or engineering workflow running on Slurm—allowing users to browse local project ledgers offline, reuse existing local connections to monitor account-level active queues and recent accounting history, and inspect scheduler exit codes, program termination states, and scoped logs safely.

> **Preview release** `v0.1.0`
> **Verified Environment**: Windows x64, CPython `3.12.10`, PyInstaller `6.22.3`, Microsoft Edge (hosts a per-window token-scoped loopback service inside local Edge guest app mode)

---

## Quick Start

Download [`HPCWorkbench.exe`](https://github.com/qiransy/hpc-workbench/releases/download/v0.1.0/HPCWorkbench.exe) and double-click it to launch. Microsoft Edge must be installed.

```powershell
# 1. Run desktop app from source (optionally pre-register one or more folders via --project)
python -B hpc_desktop.py
python -B hpc_desktop.py --project "<workbench-project-or-folder>"

# 2. Standalone browser offline synthetic demo (isolated from the desktop monitor)
python -B hpc_workbench_trial.py

# 3. Run regression test suite (48 unit and integration tests)
python -B -m unittest -q test_hpc_desktop test_hpc_workbench test_hpc_trial_readonly test_hpc_trial_policy
```

- **UI Language**: Defaults to Simplified Chinese (`zh-CN`) and toggles to English via `中 / EN` in the top-right bar (`desktop_ui/locales/zh-CN.json` and `en.json` contain 160 matching keys; project records, notes, and log contents retain their source language).
- **Rebuilding the EXE (optional)**: Run `.\build_hpc_desktop.ps1` with 64-bit Windows Python and PyInstaller `6.22.3`. The build script bundles and byte-verifies only the 5 production UI assets, excluding static preview mocks.

---

The build embeds and verifies the Windows icon from assets/Flow-Route.ico.

## Core Architecture & Usage

### 1. Direct Launch & Read-Only Legacy Project Inheritance

- **Direct Entry Without Mandatory Folder Prompt**: Launching `dist/HPCWorkbench.exe` or `hpc_desktop.py` opens the home workspace immediately without popping up a blocking directory chooser.
- **One-Time Read-Only Legacy Inheritance**: Per-user desktop settings live under `%LOCALAPPDATA%\HPCWorkbench\desktop.json` (never bundled in release artifacts). On initial desktop configuration setup, if a legacy Python workbench `prefs.json` exists in the same folder and points to a directory with a valid `project.json`, it is inherited once into the desktop project list. `prefs.json` is treated strictly as read-only input, and subsequent restarts preserve the desktop registry without re-importing or overwriting existing entries.

### 2. Native Folder Import, Offline History & Connection Independence

- **Native Windows Folder Picker**: Clicking **Open / import project** in the **Projects** card opens the native Windows folder dialog and supports two folder types:
  - **Existing Workbench Projects** (containing a valid `project.json`): loads local run records read-only; directories with unreadable or malformed ledgers are rejected with explicit error feedback.
  - **Plain Folders** (without `project.json`): registered as general folders showing `0` local run records.
  - Clear status messages are shown for newly added folders, cancelled dialogs, already-registered duplicates, invalid ledgers, and busy picker windows. Importing **never writes files into the selected directory**, uses opaque project IDs rather than exposing filesystem paths to the renderer, and persists across restarts.
- **Offline Local History**: The **Projects** panel reads saved local ledger snapshots (run ID, program, recorded Slurm job ID, and saved scheduler state), explicitly labeled as an offline local snapshot. Local project history remains browsable even when disconnected from the cluster.
- **Project Switching Independent of Cluster Connection**: Switching between registered projects—or importing additional folders—never disconnects, resets, or switches the currently selected cluster connection (importing a Workbench project with a valid connector simply adds its connection profile as an available option).

### 3. Reusing Local Connections & Scoped Live Queue Monitoring

- **Zero Credential Collection**: The formal desktop UI has no username, password, SSH key, or host configuration screens. It reuses local Bitvise connection profiles already referenced by registered Workbench projects (deduplicating shared connector identities) and exposes only **connection selection**, **Test / Retest connection**, and **connection status**.
- **Read-Only Active Queue & 7-Day Accounting**: Queries only `squeue --me` and 7-day `sacct` for the connected account (never invoking `sbatch` or `scancel`). Active queue entries take precedence over accounting history; jobs that leave the active queue before accounting confirmation appear as `UNKNOWN`.
- **Linked vs. Unlinked Jobs & Scoped Logs**:
  - Lists both **project-linked** and **unlinked** Slurm jobs with filters for project association, scheduler/outcome state (`Queued`, `Running`, `Completed`, `Failed`), and search, explicitly flagging `Slurm COMPLETED (0:0)` runs whose local program evidence indicates failure.
  - Remote log tails are queried on demand **only** when a job ID and remote working directory uniquely match a locally registered Workbench run, and are rendered strictly via `textContent`. Unlinked jobs display queue state and exit codes normally while withholding remote log reads as **Unverified (log withheld)**.
- **Sync Freshness & Stale Cache Retention**: Displays the last successful sync timestamp and polls at server-advised backoff intervals (minimum 30 seconds). On connection loss, previously fetched jobs remain visible under an explicit **Stale** banner; the empty-queue state is shown only when connected with zero jobs.

---

## Live Queue Limitations, Verification Status & How to Verify

### Scope Boundaries & Non-Claims

- **Strictly Read-Only Desktop Monitor**: The desktop application contains no simulated approval, job submission (`sbatch`), remote cancellation (`scancel`), record deletion, or automated external Agent notification features. **This release does not claim verified live cluster job submission, live cancellation, automatic approval submission, or automated Agent notifications.** (Offline approval and workflow simulations belong solely to the standalone `hpc_workbench_trial.py` demo, where CREST, Gaussian, and ORCA serve as initial input adapters.)
- **Connector Prerequisite**: Live Slurm polling requires an existing local Bitvise CLI (`sexec`) and profile (`.tlp`) referenced by at least one imported Workbench project.
- **Platform Scope**: Built and verified on Windows x64 with Microsoft Edge only.

### Verified Scope vs. Pending Verification Items

| Area | Status | Details |
| :--- | :--- | :--- |
| 48 Automated Regression Tests | Verified | Covers queue merging/backoff, scoped log isolation, loopback token/Origin guards, read-only legacy inheritance, folder-picker outcome handling, and offline history |
| Packaged EXE Asset Integrity | Verified | `dist/HPCWorkbench.exe` verified byte-for-byte against the 5 production `desktop_ui/` files; `preview.html` and `mock_api.js` excluded |
| Isolated Packaged EXE Acceptance | Reported by Gemini | Verified direct startup without folder dialog, one-time read-only `prefs.json` inheritance, offline local history browsing, native folder picker states (add workbench/plain folder, cancel, duplicate, invalid ledger, busy lock) with restart persistence, and project switching independent of selected connection |
| Live Slurm Historical Queue Read | Initial live check | Integration build connected to Slurm and displayed 7-day real historical jobs while distinguishing scheduler exit codes from unverified logs (active queue was empty at check time) |
| `1200×800` Window & Toggle Visual Check | Isolated smoke test passed | The icon candidate visibly switched between two local projects and both languages. Review of real-data rendering at `1200×800` desktop window layout and interactive project/language switching remains listed for manual sign-off |
| Live Active Queue & Scoped Live Logs | **Pending live-job check** | External new job appearance in `squeue`, live state transitions (`PENDING` → `RUNNING` → terminal), and live log reads on linked jobs await live-job verification |

### How to Safely Verify Live Queue Monitoring

1. On a Windows x64 machine with Microsoft Edge and an existing Bitvise profile, launch `dist/HPCWorkbench.exe` directly; confirm it enters the home screen without a folder prompt and renders cleanly at `1200×800`.
2. Click **Open / import project** to register an existing Workbench project; verify its local run ledger loads immediately while still **Disconnected**.
3. Select the project's local connection under **Cluster Connection** and click **Test connection**; verify the status changes to **Connected**, the last-sync timestamp updates, and recent 7-day jobs populate.
4. When an existing routine job is active, observe it across refreshes. Use an already linked job to check exit codes and scoped logs.
