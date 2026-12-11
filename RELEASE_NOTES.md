# HPC Workbench（超算工作台）v0.1.0 发布说明 / Release Notes

> **首发候选 / First-release candidate** `v0.1.0`
> **已验收环境 / Verified Environment**：Windows x64、CPython `3.12.10`、PyInstaller `6.22.3`、Microsoft Edge

---

## 中文发布说明

### 定位与核心更新

**HPC Workbench（超算工作台）`v0.1.0`** 提供面向 Windows x64 的**通用 Slurm 桌面只读监控与本地项目历史工作台**（`dist/HPCWorkbench.exe` 与源码入口 `hpc_desktop.py`），不绑定特定学科或求解器；同时保留相互隔离的纯标准库浏览器离线合成演示（`hpc_workbench_trial.py`，首批内置 CREST、Gaussian、ORCA 输入示例适配）。

1. **双击直进首页与旧版偏好一次性只读继承**
   - 启动 `dist/HPCWorkbench.exe` 直接进入首页，不强制弹出目录选择窗口；桌面壳通过本机 Microsoft Edge 访客应用窗口承载带随机令牌的本地回环服务。
   - 首次初始化 `%LOCALAPPDATA%\HPCWorkbench\desktop.json` 时，一次性只读继承同目录旧版 `prefs.json` 中的有效工作台项目，不改写原偏好文件，后续重启保留桌面项目列表。
2. **原生目录选择器导入与离线本地历史**
   - 首页「打开 / 导入项目」调用 Windows 原生目录选择器，支持登记已有工作台项目（含 `project.json`）或普通项目目录（无 `project.json`，显示 0 条运行记录），完整覆盖新增、取消、重复、无效台账与选择器占用提示，不向目标目录写入任何文件，重启后持久保留。
   - 本地项目台账与在线队列解耦：断开或未连接超算时仍可离线浏览和切换本地历史；切换或导入项目不会影响当前选定的集群连接。
3. **复用本机已有连接与账号级只读队列监控**
   - 界面不设账号密码或密钥输入页，仅复用已登记工作台项目关联的本机 Bitvise 连接配置，支持活动队列（`squeue --me`）与近 7 天账务（`sacct`）只读合并查询、至少 30 秒退避轮询、最近同步时间展示及断线过期缓存保留。
   - 同时支持已关联项目与未关联项目的作业筛选与只读详情：区分 Slurm 调度退出码与程序终止状态；仅对唯一匹配本地已登记项目且工作目录一致的作业读取受限日志并以 `textContent` 渲染，未关联作业统一标为「日志未验证」。
4. **封装校验与回归测试**
   - 48 项单元与集成回归测试全部通过；`dist/HPCWorkbench.exe` 内置的 5 项正式前端资源逐字节核对一致，未混入静态 `preview.html` 与 `mock_api.js`。

### 明确边界与待验收项

- **不声称未经证实的功能**：桌面版严格只读，**不包含也不声称已验证真实超算作业提交、远端取消、自动审批提交或外部 Agent 自动通知**。
- **待进一步复核与实单验收**：
  1. 带真实数据的桌面布局复核。带图标候选 EXE 已在隔离配置中通过默认窗口、双项目与中英文切换烟测；
  2. 外部新作业进入活动队列后的实时出现，以及排队 → 运行 → 完成/失败的现场状态迁移；
  3. 已关联项目实单作业在连接状态下的受限远端日志读取（前期集成实连 Slurm 验证时活动队列为空，已验证 7 天历史列表与退出码/未验证日志区分）。

---

## English Release Notes

### Scope & Highlights

**HPC Workbench `v0.1.0`** delivers a **general-purpose Slurm desktop read-only monitor and local project history viewer** for Windows x64 (`dist/HPCWorkbench.exe` and `hpc_desktop.py`), independent of any specific scientific discipline, alongside an isolated zero-dependency browser synthetic demo (`hpc_workbench_trial.py`, featuring initial input adapters for CREST, Gaussian, and ORCA).

1. **Direct Home Launch & One-Time Read-Only Legacy Inheritance**
   - Launching `dist/HPCWorkbench.exe` opens the home screen directly without a blocking folder prompt, hosting a token-scoped loopback service inside a local Microsoft Edge guest app window.
   - When creating `%LOCALAPPDATA%\HPCWorkbench\desktop.json` for the first time, any valid Workbench project recorded in legacy `prefs.json` is inherited once read-only without modifying `prefs.json`.
2. **Native Folder Import & Offline Project Ledgers**
   - **Open / import project** invokes the native Windows folder picker to register either existing Workbench projects (`project.json`) or plain folders (`0` local runs), providing explicit feedback for added, cancelled, duplicate, invalid-ledger, and busy states without writing to target folders and persisting across restarts.
   - Local project history remains readable while disconnected from HPC, and switching or importing projects never alters the selected cluster connection.
3. **Local Connection Reuse & Scoped Read-Only Slurm Queue**
   - Collects zero credentials in the UI, reusing existing local Bitvise connection profiles from registered Workbench projects to run read-only `squeue --me` and 7-day `sacct` queries with ≥30s backoff polling, last-sync timestamps, and stale-cache indicators.
   - Displays both linked and unlinked jobs, separating Slurm exit codes from program termination status; reads remote logs on demand only for uniquely matched registered runs (rendered via `textContent`), marking unlinked jobs as **Unverified (log withheld)**.
4. **Bundle Integrity & Regression Suite**
   - Passes 48 unit and integration tests; `dist/HPCWorkbench.exe` embeds only the 5 byte-verified production `desktop_ui/` files, excluding `preview.html` and `mock_api.js`.

### Explicit Boundaries & Pending Live Checks

- **Non-Claims**: The desktop application is strictly read-only and **does not include or claim verified live cluster job submission, live job cancellation, automatic approval submission, or automated external Agent notifications**.
- **Pending Verification Items**:
  1. Visual review with real data. The icon candidate passed an isolated smoke test in the default window, switching two projects and both languages;
  2. Live appearance of newly submitted external jobs in the active queue and live state transitions (`PENDING` → `RUNNING` → terminal);
  3. On-demand scoped remote log retrieval against a live linked job (initial live Slurm check verified 7-day historical records and exit-code vs. unverified-log separation while the active queue was empty).
