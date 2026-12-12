# HPC Workbench（超算工作台）v0.2.0 发布说明 / Release Notes

> **发布版本 / Release**: `v0.2.0`
> **已验收环境 / Verified Environment**: Windows x64、CPython `3.12.10`、PyInstaller `6.22.3`、Microsoft Edge WebView2 Runtime
> **Windows x64 EXE**: `HPCWorkbench.exe`（`12,650,650` bytes，SHA-256: `3D57AFA0DA5B1C51B1F761BDE036B0C226922A1988E1E4E2800ABEFC77380737`）

---

## 中文发布说明

### 相对 v0.1.0 的核心升级

**HPC Workbench `v0.2.0`** 将桌面只读监控从 `v0.1.0` 的 Edge 访客模式预览升级为可日常使用的原生 Windows WebView2 桌面端，并补齐项目聚焦、手动断开与受限 Gaussian 失败诊断能力：

1. **原生 WebView2 桌面窗口（替换 Edge 访客模式）**
   - 新增 `HpcWorkbenchWindow.cs` 原生窗体宿主（`1200×800`），窗口标题栏直接呈现工作台应用图标，移除旧版 Edge 访客模式标识。
   - 宿主禁用开发工具、默认右键菜单、密码自动保存、自动填充、文件下载与跨域导航，仅放行每窗口随机令牌的 `127.0.0.1` 回环页面。
2. **项目视角聚焦与完整历史查询**
   - 左侧作业列表默认按「当前项目」筛选，仅显示当前连接下经核实属于所选项目的作业，可一键切换「全部作业」。
   - 支持读取本机扩展台账（`receipts.json`）与本地连接配置（`connections.json`），并对超过 40 个已登记作业自动分批补查 `sacct` 历史记录。
3. **手动断开连接与代次防回写**
   - 新增「断开连接」按钮及 `POST /api/disconnect` 接口；点击后立即停止自动轮询、清空左侧实时队列并递增 `connection_epoch`，在途响应自动丢弃，右侧本地项目历史保持离线可查。
4. **Gaussian 阵列失败诊断、优化进度与收敛指标**
   - 后端（`hpc_slurm.py` / `hpc_desktop_queue.py`）仅在远端清单 `candidates.txt` 与任务输入文件逐字节核验一致后，只读提取并过滤受限诊断日志（不含坐标、命令行与绝对路径），解析构象编号（`candidate`）、失败原因代码（`optimization_steps_exceeded`、`scf_not_converged`、`gaussian_error`）、优化进度（`step` / `max_steps`）与四项收敛判据（`maximum_force`、`rms_force`、`maximum_displacement`、`rms_displacement`）。
   - 前端（`desktop_ui/`）将失败原因放在详情页最顶部醒目展示，中文呈现优化步数进度条与四项收敛指标表，默认折叠原始受限诊断证据（严格 `textContent` 渲染），并在视觉与文案上清晰区分 **计算失败**、**日志不可用**（不从 Slurm 退出码臆测失败原因）与 **连接失败** 三类状态。
5. **双语同步与回归验收**
   - 中英文语言包扩充至 **213** 个完全对齐的键。
   - 单元与集成回归测试由 48 项扩充至 **57** 项并全部通过；已完成原生窗体实连 Slurm、手动断开复验及真实 Gaussian 失败样本端到端联调并重新封装正式 EXE。

### 明确边界与说明

- 桌面版依然坚持**严格只读**：不包含也不声称已验证真实超算提交（`sbatch`）、远端取消（`scancel`）、自动审批或外部 Agent 自动通知。
- `HPCWorkbench.exe` 仅在 Windows x64 环境构建与验收；打包校验确认仅内置 5 个正式前端文件与 `HpcWorkbenchWindow.exe`，不包含 `preview.html`、`mock_api.js` 或任何私密配置。

---

## English Release Notes

### Key Improvements Since v0.1.0

**HPC Workbench `v0.2.0`** upgrades the desktop read-only monitor from the `v0.1.0` Edge guest-mode preview to a native Windows WebView2 desktop application with project-scoped queue filtering, reliable manual disconnect, and structured Gaussian failure diagnostics:

1. **Native WebView2 Desktop Window**
   - Added `HpcWorkbenchWindow.cs` (`1200×800` native host window) with the embedded application title-bar icon and no Edge guest-mode chrome.
   - Disables DevTools, default context menus, password autosave, autofill, downloads, and cross-origin navigation, restricting navigation strictly to the per-window token-scoped `127.0.0.1` loopback URL.
2. **Project-Scoped Queue & Extended History Lookups**
   - Sidebar queue defaults to **Current project** so jobs verified for the selected project stay separated from other projects on the same connection, with one-click switching to **All jobs**.
   - Supports local receipt records (`receipts.json`), local connection profiles (`connections.json`), and batched `sacct` queries covering more than 40 registered job allocations.
3. **Manual Disconnect & Epoch Protection**
   - Added **Disconnect** (`POST /api/disconnect`) to immediately stop polling, clear the live queue, and advance `connection_epoch` so late in-flight responses are discarded while offline project history remains readable.
4. **Gaussian Failure Diagnostics, Optimization Progress & Convergence Criteria**
   - Backend (`hpc_slurm.py`, `hpc_desktop_queue.py`) reads remote Gaussian array tails only after verifying `candidates.txt` and byte-for-byte task input equality, stripping coordinates, command lines, and absolute paths, and parsing `candidate`, `reason_code` (`optimization_steps_exceeded`, `scf_not_converged`, `gaussian_error`), `step`/`max_steps`, and four `convergence` criteria (`maximum_force`, `rms_force`, `maximum_displacement`, `rms_displacement`).
   - Frontend (`desktop_ui/`) places the failure reason prominently at the top of the detail card with an optimization step bar and convergence criteria table, keeps raw restricted diagnostic evidence collapsed by default (`textContent` only), and clearly distinguishes **Calculation failed**, **Log unavailable** (never inferring failure cause from Slurm exit codes alone), and **Connection failed**.
5. **Bilingual Parity & Verification**
   - Synchronized **213** keys across `zh-CN.json` and `en.json`.
   - Expanded regression coverage from 48 to **57** passing unit and integration tests; completed native-window live Slurm checks, manual disconnect verification, and real failed-sample Gaussian diagnostics integration into the final packaged EXE.

### Explicit Boundaries

- The desktop app remains **strictly read-only** and does not include or claim verified live cluster job submission (`sbatch`), remote cancellation (`scancel`), automatic approval submission, or external Agent notifications.
- Built and verified on Windows x64 only; archive verification confirms only the 5 production UI assets and `HpcWorkbenchWindow.exe` are bundled (excluding `preview.html`, `mock_api.js`, and any user configuration files).
