<div align="center">

<img src="assets/Flow-Route.png" width="84" height="84" alt="超算工作台图标">

# HPC Workbench（超算工作台）

**Slurm 作业监控 · 本地项目历史 · 失败诊断与收敛核查**

Windows x64 原生桌面端｜只读版本 v0.2.0

简体中文 · [English](README.en.md) · [**下载 Windows x64 EXE**](https://github.com/qiransy/hpc-workbench/releases/download/v0.2.0/HPCWorkbench.exe) · [发布说明](https://github.com/qiransy/hpc-workbench/releases/tag/v0.2.0)

</div>

**HPC Workbench（超算工作台）** 是一个面向 Windows x64 桌面的**通用 Slurm 作业只读监控、本地项目历史管理与受限日志诊断工具**。它不绑定特定学科或单一计算软件，适合使用 Slurm 调度器的科研与工程计算场景，用于在本地浏览项目台账、复用本机已有 Bitvise 连接查看项目级或账号级队列与账务记录、手动安全断开在线同步，以及按只读安全边界核对调度退出码、程序终止状态与受限诊断日志（首批内置 Gaussian 阵列失败原因、优化步数与四项收敛判据解析）。

> **当前版本**：`v0.2.0`
> **已验收环境**：Windows x64、CPython `3.12.10`、PyInstaller `6.22.3`、Microsoft Edge WebView2 Runtime（独立原生 WebView2 桌面窗体承载每窗口随机令牌回环服务）

<p align="center">
  <img src="assets/desktop-overview.png" width="900" alt="HPC Workbench 桌面主界面预览（合成示例数据）">
  <br>
  <sub>桌面端主界面预览（使用合成示例数据；支持通过右上角 <code>中 / EN</code> 切换界面语言）</sub>
</p>

---

## 快速开始

下载 [`HPCWorkbench.exe`](https://github.com/qiransy/hpc-workbench/releases/download/v0.2.0/HPCWorkbench.exe) 后直接双击运行（Windows 10/11 通常已自带 Microsoft Edge WebView2 Runtime）。

```powershell
# 1. 源码启动桌面版（可选通过 --project 预先登记一个或多个项目目录）
python -B hpc_desktop.py
python -B hpc_desktop.py --project "<工作台项目或普通目录>"

# 2. 独立浏览器离线合成演示（与正式桌面版隔离，仅使用合成模拟数据）
python -B hpc_workbench_trial.py

# 3. 运行全部回归测试（57 项单元与集成测试）
python -B -m unittest -q test_hpc_desktop test_hpc_workbench test_hpc_trial_readonly test_hpc_trial_policy
```

- **界面语言**：桌面监控界面默认简体中文（`zh-CN`），可通过右上角 `中 / EN` 实时切换为英文（`desktop_ui/locales/zh-CN.json` 与 `en.json` 各含 213 个一致键；项目记录、备注与原始诊断行保留源文本）。
- **重新构建 EXE（可选）**：在 Windows x64 Python、`PyInstaller 6.22.3` 与 .NET Framework 4.x 环境下准备好 `Microsoft.Web.WebView2` SDK `1.0.3856.49`，执行 `.\build_hpc_desktop.ps1 -WebView2Sdk "<SDK目录>"`。构建脚本编译原生窗体 `HpcWorkbenchWindow.cs`、嵌入并校验 `assets/Flow-Route.ico` PE 图标资源，且仅打包 5 个正式前端文件并做逐字节校验（不包含 `preview.html` 与 `mock_api.js`）。

---

## 核心机制与主要能力

### 1. 原生 WebView2 桌面窗体与直接启动

- **无强制弹窗直进首页**：双击 `HPCWorkbench.exe` 或运行 `hpc_desktop.py` 直接进入原生 `1200×800` 桌面窗体（不再依赖 Edge 访客模式，顶部不出现访客标识），窗口标题栏直接展示应用图标。
- **最小权限隔离**：原生宿主（`HpcWorkbenchWindow.cs`）禁用开发工具、默认右键菜单、自动填充、下载与跨域导航，仅允许访问当前窗口带随机令牌的 `127.0.0.1` 回环地址。
- **旧版偏好一次性只读继承**：用户级配置保存在 `%LOCALAPPDATA%\HPCWorkbench\desktop.json`（发行包不携带任何用户配置）。首次初始化时若同目录存在旧版 `prefs.json` 且指向有效 `project.json`，会一次性只读继承该项目，不改写原文件。

### 2. 项目目录导入、离线台账与项目聚焦

- **原生目录选择器导入**：点击首页「项目」卡片中的 **「打开 / 导入项目」** 可登记已有工作台项目（含 `project.json`）或普通项目目录（无 `project.json`，台账显示 0 条记录），全程不向所选目录写入任何文件，重启后自动保留。
- **项目级与账号级双视角**：左侧队列默认按 **「当前项目」** 聚焦，仅展示当前连接下已核实属于所选项目的作业，避免不同课题记录混杂；也可随时切换为 **「全部作业」** 查看当前连接下的完整账号视图。
- **扩展历史台账与离线浏览**：支持合并展示本机扩展台账记录（`receipts.json`），并对超过 40 个已登记作业自动分批补查 `sacct` 历史；断开超算后仍可随时浏览和切换各项目的本地历史（界面明确区分离线台账与在线状态）。
- **项目切换独立于集群连接**：切换或导入本地项目不会中断或重置当前集群连接。

### 3. 复用本机连接、手动断开与只读队列监控

- **零凭据采集**：正式界面不设账号、密码、私钥或远端主机输入页，仅复用本机已登记项目与本地配置（`connections.json`）中的 Bitvise 连接，面板提供**选择连接**、**测试 / 重新测试**、**断开连接**与连接状态指示。
- **手动断开与防回写保护**：点击 **「断开连接」** 后立即停止轮询、清空左侧实时队列并递增连接代次（`connection_epoch`），确保断线前在途请求不会回写界面，同时右侧本地项目历史仍保持只读可看。
- **只读同步与断线缓存标记**：连接后仅执行账号级只读 `squeue --me` 与 `sacct` 查询（最小退避间隔 30 秒）；网络波动导致同步失败时保留上次成功快照并显著标示 **「数据已过期」**。

### 4. 受限失败诊断、优化进度与收敛指标

- **顶部醒目失败原因**：针对已通过安全校验的 Gaussian 阵列作业，详情页最顶部以红色卡片醒目呈现失败类别与原因：
  - `optimization_steps_exceeded` → **几何优化步数超限**
  - `scf_not_converged` → **SCF 未收敛**
  - `gaussian_error` → **Gaussian 异常终止**
- **中文优化步数与四项收敛指标**：同步展示构象编号（`candidate`）、优化步数进度条（`step / max_steps`）以及四项收敛指标表（**最大受力**、**均方根受力**、**最大位移**、**均方根位移**的当前值、收敛阈值及 `达标 / 未达标` 判定，未达标项高亮提醒）。
- **原始诊断证据默认折叠与只读过滤**：远端仅在清单（`candidates.txt`）与任务输入文件逐字节校验一致后读取尾部受限日志，服务端自动过滤坐标、命令行与绝对路径；前端默认将原始诊断行折叠在 `<details>` 中并严格以 `textContent` 渲染。
- **明确区分三类状态**：界面严格区分 **计算失败**（红）、**日志不可用**（灰蓝中性，含日志未找到 / 暂不可用 / 未验证，且绝不仅凭 Slurm 退出码推断失败原因）与 **连接失败**（琥珀色，断线或服务不可达），避免误判。

---

## 使用边界与已验证范围

### 明确边界（不声称的范围）

- **严格只读桌面监控**：正式桌面版不包含模拟审批、作业提交（`sbatch`）、远端取消（`scancel`）、删除记录或外部 Agent 自动通知功能；**本项目不声称在桌面版中提供或验证过真实超算提交、取消、自动审批或自动 Agent 通知**。（离线审批与计算流程推演仅存在于独立脚本 `hpc_workbench_trial.py`。）
- **前置条件**：在线队列查询依赖本机已配置可用的 Bitvise 命令行工具（`sexec`）与连接配置文件（`.tlp`）。
- **平台支持**：当前仅在 Windows x64 环境构建并验证。

### 验证状态总览

| 类别 | 状态 | 说明 |
| :--- | :--- | :--- |
| 57 项单元与集成回归测试 | 已通过 | 覆盖原生窗体回环路由、手动断开代次保护、超 40 作业历史分批查询、Gaussian 清单校验与诊断解析、离线台账与政策引擎 |
| EXE 封装与签名资源核对 | 已通过 | `dist/HPCWorkbench.exe` 内置 5 项正式前端与 `HpcWorkbenchWindow.exe` 逐字节一致、PE 图标完整、无预览脚本及私密配置 |
| 真实集群连线与手动断开验收 | 已通过 | 在原生桌面窗体完成真实 Slurm 连接、项目聚焦隔离与手动断开复验（等待 >30s 无回刷，离线历史可读） |
| 真实 Gaussian 失败样本诊断联调 | 已通过 | 已用真实失败样本完成端到端联调与正式 EXE 重打包；离线预览完成三类失败原因、收敛表、默认折叠日志、三态区分与中英切换实机核查 |
| 活动队列动态迁移 | 依赖现场负载 | 外部新作业进入队列及排队 → 运行 → 终态的现场迁移可在有日常活动作业时直接观察复核 |
