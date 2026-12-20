# HPC Workbench（超算工作台）v0.3.0-beta.1 发布说明 / Release Notes

> **发布版本 / Release**：`v0.3.0-beta.1`（公开 Beta 测试版 / Public Beta）
> **仓库地址 / Repository**：https://github.com/qiransy/hpc-workbench
> **目标平台 / Platform**：Windows x64（原生 WebView2 桌面端 / Native WebView2 Desktop App）
> **测试状态 / Verification**：87 项离线回归测试通过；原生 WebView2 故障注入与模拟批量审批通过；真实 Slurm 监控与历史失败诊断已有实测；**新版桌面端真实超算批量提交尚待用户实机验收，验收完成后发布正式版 `v0.3.0`**。

---

## 中文发布说明

### 定位升级：面向 AI Agent 协作的 Slurm 桌面工作台

相对 `v0.2.0` 的只读监控版本，**`v0.3.0-beta.1`** 将 HPC Workbench 演进为面向通用科研与工程计算场景的 **AI Agent 协作 Slurm 桌面工作台**：由 Agent 准备输入与批次草稿，研究人员在原生桌面端统一审阅共同设置、识别差异项、决定批准提交或按批次设限授权，工作台负责冻结校验、防重提交、回执对账与失败诊断。

### 核心新特性与改进

1. **全新原生 Windows 桌面体验**
   - 延续简约学术桌面风格，默认 `1180×800` 逻辑窗口，适配 Windows DPI 缩放并记忆窗口尺寸与位置。
   - 重组轻量顶部工具栏：集成项目切换、原生文件夹导入、按需展开的连接状态弹层、常驻审批中心入口（实时待办数字角标）、刷新、固定 GitHub 仓库入口与中英文切换。
   - 重构主工作区信息架构，首页直观呈现「待我处理」「计算流程」「最近结果」，并明确区分本地保存进度、实时队列与过期缓存。
2. **常驻独立审批中心（待审批 / 审批历史 / 自动审批规则）**
   - 审批中心升级为独立工作区，无论是否有待审批项或是否连接超算均可随时进入，返回工作台后保留原项目、作业与滚动状态。
   - 新增持久化审批历史（`history[]`）与规则生命周期记录（`policy.events`），断线及重启后离线可读，明确区分「审批决定」与「作业回执」。
3. **批次一致性分组、差异分离与一键批量审批**
   - 支持按批次号（`batch_id`）与任务声明用途（`purpose`）组织草稿；计算用途由任务自行声明，不将特定软件写死为固定计算类型。
   - 仅坐标不同的草稿归为同组，集中展示共同计算设置、资源摘要与可展开成员列表；支持部分勾选、全选/清选及单次 `batch_approve` 批量提交。
   - 非坐标参数、脚本或资源存在差异的草稿自动拆组并高亮服务端核对的 `changes[]`（原值 → 新值），禁止混批提交。
   - 支持单项「退回修改」（`return_for_revision`），填写原因后旧版本锁定不可提交，仅提示草稿已退回、修改后需重新审批，不虚构 Agent 已收到状态。
4. **按批次授权仅换坐标（Agent 显式触发）**
   - 自动审批默认简化为基于已审阅组的「仅换坐标自动授权」（`enable_coordinates`），可设置共享提交次数与有效期，支持随时暂停、恢复与撤销；高级多模板与科学参数范围配置折叠保留。
   - 明确触发边界：由 Agent 对目标版本显式调用 `hpc_cli.py submit-auto` 触发，工作台校验放行；开启规则、刷新或轮询均不提交积压任务。
5. **冻结版本、并发互斥与断线/截断回执核对**
   - 批次审阅绑定 SHA-256 清单哈希、审阅令牌与连接代次；选择、顺序、版本、项目或集群连接任一变化即作废旧审阅并要求重审。
   - 提交、自动授权、审阅、退回与核对全面互斥，降低并发重复提交风险。
   - 严格区分五种回执状态（已提交 / 有回执待核对 / 确认未提交 / 无记录 / 尚未尝试）；遇到彻底断线或 HTTP 响应正文截断/畸形时，保持提交锁并按原冻结清单逐项查询本地 `receipt`，绝不自动重发整批；核对成功后按项目、`run_id`、版本与哈希精确刷新批次表原行并移除失效核对按钮。
6. **计算流程与失败诊断增强**
   - 计算流程支持展示后端提供的输入来源（初始输入或上游产物）与失败摘要，按实际任务动态渲染。
   - 详情页继续保留醒目失败原因、优化进度与收敛指标展示、默认折叠纯文本受限诊断日志，并严格区分计算失败、调度失败、连接失败、日志暂不可用与结果未确认。
7. **双语完整同步与隔离模拟入口**
   - 中英文语言包扩充至 **577** 个对齐键并覆盖全部审批、批次、规则与诊断界面。
   - 提供 `python -B hpc_desktop.py --simulate` 隔离模拟入口（内置 CREST、Gaussian、ORCA 三组含差异项的模拟批次，不接触真实超算）。

### Beta 说明与待验收项

- **已验证范围**：87 项离线单元与集成回归测试全部通过；原生 WebView2（1180×800 及 125% DPI）故障注入（含响应截断查回执、延迟审阅改选作废、提交与授权互斥、核对后精确刷新原行）及隔离模拟批量审批验收通过；真实 Slurm 队列监控、手动断开与历史失败诊断已有实测。
- **待验收项**：新版桌面端的**真实超算批量提交、现场回执对账与坐标自动授权**尚待真实集群实机验收，验收完成后将发布正式版 `v0.3.0`。
- **已知边界**：桌面版仅支持 Windows x64，不包含远端取消作业（`scancel`）、删除台账或外部 Agent 消息送达回执功能。最终安装包文件及校验信息请以 GitHub Releases `v0.3.0-beta.1` 页面发布资产为准。

---

## English Release Notes

### Overview: A Slurm Desktop Workbench for AI-Agent-Assisted Research

Building on the read-only monitor in `v0.2.0`, **`v0.3.0-beta.1`** evolves HPC Workbench into a general-purpose **Slurm desktop workbench for AI-agent-assisted scientific computing**. AI Agents prepare inputs and batch drafts; researchers inspect shared settings, review isolated parameter diffs, and approve or authorize scoped rules in a native Windows desktop app; the workbench handles frozen verification, deduplication, submission tracking, and diagnostics.

### Highlights & What's New

1. **Refreshed Native Windows Desktop Interface**
   - Compact academic desktop styling at a default `1180×800` logical size with Windows DPI scaling and window state persistence.
   - Streamlined top toolbar combining project switching, native folder import, an on-demand connection popover, a permanent Approval Center button with a live pending badge, refresh, a fixed GitHub repository shortcut, and language toggle.
   - Reorganized workspace overview highlighting **Needs Your Attention**, **Calculation Workflows**, and **Recent Results**, clearly separating locally saved progress from live queue data and stale caches.
2. **Permanent Approval Center (Pending / Approval History / Auto-Approval Rules)**
   - Always accessible from the top bar—even when no approvals are pending or while disconnected—preserving workspace selection and scroll state on return.
   - Added persistent offline-readable approval history (`history[]`) alongside policy lifecycle audit logs (`policy.events`), strictly separating **approval decisions** from **job receipts**.
3. **Consistent Batch Grouping, Variant Diff Isolation & Batch Submission**
   - Organizes drafts by `batch_id` and task-declared `purpose` without hardcoding fixed calculation roles to specific solvers.
   - Groups drafts that differ only in coordinates, presenting shared settings, resource summaries, expandable member checkboxes, Select All / Clear All, and single-request `batch_approve` submission.
   - Splits drafts with any non-coordinate setting, script, or resource difference into separate variant groups with server-verified `changes[]` (before → after), preventing mixed-setting batch submission.
   - Adds single-item **Return for revision** (`return_for_revision`) with a required reason, locking the old revision and truthfully reporting that the draft was returned without claiming external Agent delivery.
4. **Coordinate-Only Auto-Approval (Agent-Triggered)**
   - Defaults auto-approval to lightweight coordinate-only authorization (`enable_coordinates`) bound to a reviewed group, with shared submission quota, expiration window, and pause/resume/revoke controls; advanced multi-template and scientific-field range configuration remains collapsed on demand.
   - Explicit trigger boundary: rules are exercised only when an Agent invokes `hpc_cli.py submit-auto`; enabling rules, refreshing, or background polling never submits backlogged tasks.
5. **Frozen Revisions, Mutual Exclusion & Safe Receipt Recovery**
   - Batch reviews bind SHA-256 file manifests, review tokens, and `connection_epoch`; any change to selection, order, draft revision/hash, project, or connection invalidates the open review and requires re-review.
   - Unified action locking enforces mutual exclusion across batch/single review, submission, coordinate authorization, draft return, reconciliation, and policy lifecycle operations.
   - Distinguishes five receipt states (`accepted`, `unconfirmed`, `not_submitted`, `no_receipt`, `not_attempted`). On network drops or truncated/malformed HTTP responses, the submit lock remains held while querying local `receipt` per original frozen item without auto-retrying the batch; reconciling an unconfirmed item updates the exact `(project, run_id, revision, hash)` row in place with the confirmed Job ID and removes the stale button.
6. **Workflow & Failure Diagnostics Improvements**
   - Workflow stages render backend-supplied `input_source` (`input` / `upstream`) and `failure_summary` dynamically when available.
   - Preserves prominent failure reason cards, optimization progress and convergence tables, collapsed plain-text scoped diagnostic logs, and strict distinction between calculation failure, scheduler failure, connection failure, log unavailable, and unconfirmed outcomes.
7. **Full Bilingual Parity & Isolated Simulation Mode**
   - Synchronized **577** locale keys across Simplified Chinese (`zh-CN`) and English (`en`).
   - Added `python -B hpc_desktop.py --simulate` with three isolated demo batches (CREST, Gaussian, ORCA, each containing identical drafts plus a differing variant) and zero live cluster contact.

### Beta Status & Pending Acceptance

- **Verified**: All 87 offline unit and integration tests pass; native WebView2 (`1180×800`, `125%` DPI) fault-injection checks (truncated-response receipt lookup, delayed-review invalidation, submit/authorization mutual exclusion, exact reconcile row refresh) and simulated batch approval pass; live Slurm read-only monitoring, manual disconnect, and historical failure diagnostics are field-tested.
- **Pending before `v0.3.0` GA**: Live cluster acceptance of desktop batch submission, live receipt reconciliation, and coordinate-only auto-approval on a real Slurm cluster.
- **Known Scope**: The Windows x64 desktop app does not include remote job cancellation (`scancel`), permanent record deletion, or external Agent delivery receipts. Check the published assets on the GitHub Releases `v0.3.0-beta.1` page for the final packaged EXE and checksums.
