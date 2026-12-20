<div align="center">

<img src="https://raw.githubusercontent.com/qiransy/hpc-workbench/v0.3.0-beta.1/assets/Flow-Route.png" width="84" height="84" alt="HPC Workbench 图标">

# HPC Workbench（超算工作台）

**面向 AI Agent 协作的 Slurm 桌面工作台**

Windows x64 · 简体中文 · [English](README.en.md)

**公开测试版 Beta v0.3.0-beta.1** · 批次审批与提交 · [下载 EXE](https://github.com/qiransy/hpc-workbench/releases/download/v0.3.0-beta.1/HPCWorkbench.exe) · [发布说明](https://github.com/qiransy/hpc-workbench/releases/tag/v0.3.0-beta.1)

**稳定版 v0.2.0** · 只读监控 · [下载 EXE](https://github.com/qiransy/hpc-workbench/releases/download/v0.2.0/HPCWorkbench.exe) · [发布说明](https://github.com/qiransy/hpc-workbench/releases/tag/v0.2.0)

</div>

> 下方功能与截图展示 **v0.3.0-beta.1**。真实集群批量提交仍待实机验收，建议先运行 `.\HPCWorkbench.exe --simulate` 体验审批流程。
> 从源码运行请使用 [Beta 源码](https://github.com/qiransy/hpc-workbench/tree/v0.3.0-beta.1)，默认分支保留稳定版代码。

**HPC Workbench（超算工作台）** 是一个面向通用科研与工程计算场景的 **Slurm 原生 Windows 桌面工作台**，专为 **AI Agent 协助科研人员开展大规模计算** 而设计：

```text
AI Agent 准备输入与批次草稿  ──▶  研究人员在桌面端审阅差异、确认或设限授权  ──▶  工作台冻结提交、防重校验并追踪进度与诊断
```

它不绑定特定学科或单一软件流水线，**计算用途由各任务自行声明**（首批内置 CREST、Gaussian、ORCA 的输入与参数结构化适配，但不将某款软件写死为固定用途——例如同一项目中 Gaussian 可用于单点能或几何优化，ORCA 可用于几何优化或分子性质计算，CREST 可用于构象搜索，其他 Slurm 作业同样纳入统一队列与台账管理）。

<p align="center">
  <img src="https://raw.githubusercontent.com/qiransy/hpc-workbench/v0.3.0-beta.1/assets/desktop-overview.png" width="920" alt="HPC Workbench 工作台首页全景（隔离模拟数据）">
  <br>
  <sub>工作台首页全景（隔离模拟模式）：左侧实时队列与状态筛选，右侧展示待我处理、计算流程与本地保存进度</sub>
</p>

---

## 快速开始

### 方式一：直接运行 Beta 桌面程序（Windows x64）

从 GitHub Releases 下载 [`v0.3.0-beta.1` 的 `HPCWorkbench.exe`](https://github.com/qiransy/hpc-workbench/releases/download/v0.3.0-beta.1/HPCWorkbench.exe) 后直接双击运行（Windows 10/11 通常已预装 Microsoft Edge WebView2 Runtime）。

- **无强制弹窗直进首页**：即使尚未配置或连接集群，也可以直接打开桌面端，导入本地项目文件夹并离线查看本地台账、计算流程和持久化审批历史。
- **复用本机已有连接**：不在界面中收集账号、密码或私钥，直接复用本机已有 Bitvise 连接配置；需要提交或核对远端回执时再检查目标集群连接。

### 方式二：从源码启动与离线模拟体验

已验证环境：Windows x64、Python `3.12.10`、Microsoft Edge WebView2 Runtime。

下载版可在 EXE 所在目录运行 `.\HPCWorkbench.exe --simulate`。从全新源码目录体验时，可直接使用下方的 `--simulate --no-open` 命令并在浏览器中打开输出的本地地址。源码原生窗口需先构建一次。使用 64 位 Python、PyInstaller 6.22.3、pefile 和 .NET Framework 4.x C# 编译器，将 Microsoft.Web.WebView2 SDK 1.0.3856.49 解压后运行 `.\build_hpc_desktop.ps1 -WebView2Sdk "<SDK 目录>"`。

```powershell
# 1. 隔离模拟模式（推荐首次体验：自动生成合成项目与三类批次草稿，不连接真实超算）
# 直接使用下载的 EXE 进行隔离模拟
.\HPCWorkbench.exe --simulate

# 或在源码目录运行
python -B hpc_desktop.py --simulate

# 2. 无原生窗口仅打印本机回环入口（便于浏览器调试或自动化验证）
python -B hpc_desktop.py --simulate --no-open

# 3. 正式桌面模式（可选通过 --project 预先登记一个或多个项目目录）
python -B hpc_desktop.py
python -B hpc_desktop.py --project "<工作台项目或普通目录>"

# 4. 运行全部离线回归测试（87 项单元与集成测试）
python -B -m unittest discover -q
```

---

## 核心功能一览

### 1. 原生 Windows 桌面界面与简洁学术风格

- **原生 WebView2 窗体**：默认 `1180×800` 逻辑尺寸，适配 Windows DPI 缩放并记忆窗口尺寸与位置，内置自定义应用图标，无浏览器地址栏与访客模式干扰。
- **最小权限隔离**：本地回环服务绑定每窗口随机令牌，禁用开发工具、下载、自动填充与任意跨域导航；顶部工具栏提供固定仓库地址的 GitHub 快捷入口。
- **双语实时切换**：简体中文（默认）与 English 双语完整同步（577 个对齐界面键），支持右上角一键切换；用户任务名称、备注、输入与日志原文保持不变。

<p align="center">
  <img src="https://raw.githubusercontent.com/qiransy/hpc-workbench/v0.3.0-beta.1/assets/desktop-overview-en.png" width="920" alt="HPC Workbench English overview in isolated simulation mode">
  <br>
  <sub>English 界面首页（隔离模拟模式）：中英文布局与文案完整同步</sub>
</p>

### 2. 项目管理、本地历史与实时 Slurm 队列

- **轻量顶部工具栏**：集中放置项目切换、原生文件夹导入、集群连接状态胶囊、常驻审批中心入口（带实时待办角标）、刷新、GitHub 与语言切换。
- **明确区分本地与在线来源**：首页概览展示本地保存的进度、待处理事项与最近结果；左侧列表在连线后展示当前连接下的实时队列（`当前项目` / `全部作业` 双视图、搜索与五态筛选）。
- **手动安全断开**：点击连接弹层中的「断开连接」立即停止轮询、清空实时队列并递增连接代次（`connection_epoch`），防止旧请求回写；断开后本地历史与审批记录仍可离线查阅。

### 3. 常驻审批中心：待审批、审批历史与自动审批规则

审批中心作为独立工作区常驻于顶部工具栏（无待审批项或未连接集群时同样可打开，并给出清晰空状态）：

- **待审批**：批次审批优先，未分组草稿、待答问题或待核对回执保留单项入口。
- **审批历史**：直接读取持久化的 `history[]` 记录与 `policy.events` 规则生命周期审计，断线及重启后离线可读，严格区分「审批决定（批量/单项/自动/退回）」与「作业回执（已提交/待核对/未提交）」，不将普通计算台账臆测为审批记录。
- **自动审批规则**：默认收起复杂的多模板/科学字段配置，突出更轻量的「仅换坐标自动授权」。

### 4. 同批任务一致性分组、共同设置与差异项审阅

Agent 通过 `python hpc_cli.py draft --project "<project>" --stage "<tool>" --script "<script>" --inputs "<input>" --batch-id <批次号> --purpose "<任务声明用途>"` 准备批次草稿后，工作台按服务端字节级一致性自动分组：

- **共同设置一目了然**：仅坐标不同的草稿归为同组，集中展示软件、声明用途、计算资源、坐标路径、原子数与服务端解析的共同设置；支持展开成员列表、勾选部分任务、全选/取消全选，并一次调用 `batch_approve` 提交所选冻结任务。
- **差异项严格分离**：任何非坐标参数、脚本或资源变动均自动拆为独立差异组，禁止与主组混批提交，并高亮展示服务端逐项核对的 `changes[]` 差异（原值 → 新值）。
- **单项退回修改**：可针对任意草稿填写退回原因（`return_for_revision`），旧版本立即锁定不可提交；界面仅如实提示「草稿已退回，修改后需重新审批」，不虚构 Agent 已送达状态。

<p align="center">
  <img src="https://raw.githubusercontent.com/qiransy/hpc-workbench/v0.3.0-beta.1/assets/batch-approval.png" width="920" alt="批次审批与共同计算设置">
  <br>
  <sub>批次审批中心：同设置草稿自动归组并展示共同计算设置、资源摘要与成员勾选</sub>
</p>

<p align="center">
  <img src="https://raw.githubusercontent.com/qiransy/hpc-workbench/v0.3.0-beta.1/assets/batch-variant-diff.png" width="920" alt="差异项审阅与逐项参数对比">
  <br>
  <sub>差异项审阅：参数偏离本批多数设置的草稿自动拆组并高亮原值与新值，不默认勾选，避免误批</sub>
</p>

### 5. 按批次授权仅换坐标（Agent 触发、工作台校验）

- 在审阅某组冻结输入后，研究人员可按需开启**「仅换坐标自动授权」**，设定共享次数上限（1–100 次）与有效期（最长 168 小时），精确绑定当前项目、目标集群、批次设置与元素顺序。
- **显式触发边界**：自动审批由 Agent 对目标版本显式调用 `hpc_cli.py submit-auto` 触发，工作台按冻结模板与配额放行；**开启规则、刷新界面或后台轮询绝不会自动提交积压待办**。
- 随时支持**暂停、恢复与撤销**，原有高级多模板与科学参数范围授权入口仍折叠保留，越界参数一律转人工审阅。

<p align="center">
  <img src="https://raw.githubusercontent.com/qiransy/hpc-workbench/v0.3.0-beta.1/assets/auto-approval-rules.png" width="920" alt="仅换坐标自动审批规则管理">
  <br>
  <sub>自动审批规则：明确提示由 Agent 触发，展示已用配额、有效期、绑定设置组、资源上限及暂停/撤销控制</sub>
</p>

### 6. 冻结版本、提交防重与断线回执核对

- **冻结快照与失效保护**：批次审阅绑定 SHA-256 清单哈希、审阅令牌与连接代次；若选择、顺序、冻结版本、当前项目或集群连接任一发生变化，旧审阅立即作废并要求重新审阅。
- **互斥与防重**：审阅、提交、自动授权、退回与回执核对统一互斥，防止并发重复发包。
- **五态回执与断网保护**：提交结果精确区分 `已提交`（必含 Job ID）、`有回执待核对`、`确认未提交`、`无记录（结果未知）`、`尚未尝试`。遇到网络中断或 HTTP 响应正文截断/畸形时，工作台保持提交锁并按原冻结清单逐项查询本地 `receipt`，**绝不盲目重发整批**；对 `有回执待核对` 行核对成功后，按项目、`run_id`、版本与哈希精确刷新原行并显示确认作业号。

### 7. 计算流程、失败原因与受限日志诊断

- **任务驱动的计算流程**：按后端提供的结构化阶段展示软件、输入来源（初始输入或上游产物）、进度与失败摘要，不按顺序臆造依赖，也不写死步骤数量或软件组合。
- **失败原因醒目定位**：针对已核验的失败任务，顶部直接突出失败类别与原因（如 SCF 未收敛、优化步数超限、程序异常终止等），有优化数据时同步呈现步数进度与收敛判据。
- **五类状态清晰区分**：严格区分**计算失败**、**调度失败**、**连接失败**、**日志暂不可用**与**结果尚无法确认**，绝不仅凭 Slurm 退出码臆测计算原因；受限诊断日志默认折叠，按纯文本安全渲染。

<p align="center">
  <img src="https://raw.githubusercontent.com/qiransy/hpc-workbench/v0.3.0-beta.1/assets/failure-diagnostics.png" width="920" alt="计算失败原因与受限诊断日志">
  <br>
  <sub>计算失败诊断：顶部醒目呈现失败原因，下方可展开查看与当前作业匹配的纯文本诊断日志及调度技术信息</sub>
</p>

---

## 当前验证状态与 Beta 边界

| 验证类别 | 当前状态 | 说明 |
| :--- | :--- | :--- |
| 离线单元与集成回归 | **已通过（87 项）** | `python -B -m unittest discover -q` 全量通过，覆盖批次分组、差异比对、冻结令牌、断线回执、退回修订、持久历史、策略引擎与队列解析 |
| 原生 WebView2 故障注入与模拟验收 | **已通过** | 在 1180×800 及 Windows 125% DPI 下验证中英文界面、响应截断查回执、审阅改选作废、提交与授权互斥、核对成功刷新原行及隔离模拟批量提交 |
| 真实 Slurm 队列监控与历史失败诊断 | **已有实测** | 已在实际 Slurm 集群上验证连接复用、项目聚焦隔离、手动断开防回写及真实历史失败样本诊断 |
| 新版桌面端真实集群批量提交 | **待实机验收（Beta）** | 本次 `v0.3.0-beta.1` 为公开测试版，真实超算批量提交、回执对账与坐标自动授权的现场实测将在正式版 `v0.3.0` 前完成 |

### 使用前提与非声称范围

- **平台支持**：当前仅在 Windows x64 环境下开发与验证。
- **在线前提**：连接真实 Slurm 集群依赖本机已配置可用的 Bitvise 命令行工具（`sexec` / `sftpc`）及 `.tlp` 配置文件。
- **明确边界**：工作台不包含外部 Agent 消息送达回执系统，退回草稿仅写入本地状态；不提供在桌面端直接取消远端作业（`scancel`）或永久删除历史台账的功能。
- **安装包校验**：最终公开分发包及其校验信息以 [GitHub Releases `v0.3.0-beta.1`](https://github.com/qiransy/hpc-workbench/releases/tag/v0.3.0-beta.1) 页面实际发布的资产为准。
