"""Live adapter for Gemini's workbench layout. The standalone preview remains a demo."""

import argparse
import os
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from hpc_core import EDITABLE, TERMINAL, Workbench, WorkbenchError, je, read, write
from hpc_slurm import RemoteError
from hpc_workbench_preview import WorkbenchApp, enable_dpi_awareness, parse_sbatch_meta

PREFS = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "HpcWorkbench" / "prefs.json"
ATTENTION = {"DRAFT", "PENDING_REVIEW", "NEEDS_INPUT", "REVISION_REQ", "SUBMIT_UNKNOWN", "SUBMIT_FAILED", "PARTIAL_FAIL"}


def widgets(parent):
    for child in parent.winfo_children():
        yield child
        yield from widgets(child)


class LiveWorkbench(WorkbenchApp):
    def __init__(self, root, project=None, service=None):
        self.service = None
        self.context = {}
        self.pending = queue.Queue()
        self.busy = False
        self.live = False
        self.detail_resubmit_btn = None
        self.show_voided = tk.BooleanVar(master=root, value=False)
        self._poll_id = None
        super().__init__(root)
        self.live = True
        self.runs = []
        self.sync_badge.set("未连接")
        self.status_var.set("打开或初始化本地课题。")
        self.project_path_var.set("")
        self._shell_actions()
        self.show_home()
        if service:
            self.service = service
            self._reload()
        else:
            if not project and PREFS.is_file():
                try:
                    project = read(PREFS).get("project")
                except (ValueError, OSError):
                    pass
            if project:
                try:
                    self._set_project(project)
                except (ValueError, OSError) as exc:
                    self.status_var.set(str(exc))
        self._poll_id = self.root.after(70, self._receive)
        self.root.bind("<Destroy>", self._shutdown, add="+")

    def _shutdown(self, event):
        if event.widget is self.root and self._poll_id is not None:
            self.root.after_cancel(self._poll_id)
            self._poll_id = None

    def _label(self, style, prefix):
        return next((w for w in widgets(self.root) if isinstance(w, ttk.Label) and
                     w.cget("style") == style and str(w.cget("text")).startswith(prefix)), None)

    @staticmethod
    def _action(parent, prefix, callback):
        item = next((w for w in widgets(parent) if isinstance(w, ttk.Button) and
                     str(w.cget("text")).startswith(prefix)), None)
        if item:
            item.configure(command=callback)
        return item

    def _shell_actions(self):
        self._action(self.root, "切换课题", self.choose_project)
        self._action(self.root, "打开 Bitvise", self.open_bitvise)
        self._action(self.root, "刷新队列状态", self.simulate_refresh)
        self._action(self.root, "登记远端任务", self.show_adopt_demo)

    def _require(self):
        if self.service is None:
            messagebox.showinfo("请打开课题", "先点「切换课题…」，选择本地课题目录。", parent=self.root)
            return False
        if self.busy:
            self.status_var.set("正在处理上一条请求。")
            return False
        return True

    def _run(self, message, operation, callback=None):
        if not self._require():
            return
        self.busy = True
        self.status_var.set(message)

        def work():
            try:
                value = operation()
            except Exception as exc:
                self.pending.put((False, exc, None))
            else:
                self.pending.put((True, value, callback))

        threading.Thread(target=work, daemon=True).start()

    def _receive(self):
        self._poll_id = None
        try:
            ok, value, callback = self.pending.get_nowait()
        except queue.Empty:
            pass
        else:
            self.busy = False
            try:
                if not ok:
                    self._reload(redraw=False)
                    raise value
                self._reload(redraw=False)
                summary = callback(value) if callback else None
                self.status_var.set(summary or "本轮操作已处理，状态以记录详情为准。")
            except (ValueError, OSError, RemoteError) as exc:
                self.status_var.set(str(exc))
                messagebox.showerror("HPC Workbench", str(exc), parent=self.root)
        self._poll_id = self.root.after(70, self._receive)

    def _set_project(self, folder):
        self.service = Workbench(folder)
        write(PREFS, je(dict(project=str(self.service.root))))
        self._reload()

    def choose_project(self):
        if self.busy:
            self.status_var.set("请等当前操作结束后切换课题。")
            return
        name = filedialog.askdirectory(parent=self.root, title="选择本地课题目录")
        if not name:
            return
        try:
            if not (Path(name) / "project.json").is_file():
                where = simpledialog.askstring("初始化课题", "输入此课题专用的超算绝对目录，例如 /home/账号/project",
                                               parent=self.root)
                if not where:
                    return
                Workbench.init(name, where)
            self._set_project(name)
        except (OSError, ValueError) as exc:
            messagebox.showerror("无法打开课题", str(exc), parent=self.root)

    def _reload(self, redraw=True):
        self.context, self.runs = self.service.load_project()
        self.project_path_var.set(f"远端：{self.context['remote_root']}  ·  本地：{self.service.root}")
        project_badge = self._label("CardTitle.TLabel", "课题：")
        if project_badge:
            project_badge.configure(text="课题：" + self.context["project_name"])
        grant_badge = self._label("GrantBadge.TLabel", "")
        if grant_badge:
            grants = sum(g["remaining_submissions"] > 0 for g in self.context["active_grants"])
            grant_badge.configure(text=f"可用批次授权 {grants}")
        last = self.context.get("last_synced_at") or "尚未确认"
        self.sync_badge.set(("离线缓存 · " if self.context.get("is_offline") else "") + f"上次查询：{last}")
        if redraw:
            self.show_home()

    def _runs_for_section(self, sec):
        if not self.live:
            return super()._runs_for_section(sec)
        if sec == "attention":
            return [r for r in self.runs if r["workflow_code"] in ATTENTION]
        if sec == "active":
            return [r for r in self.runs if r["workflow_code"] in
                    {"QUEUED", "RUNNING", "PARTIAL_FAIL", "CANCEL_REQUESTED", "SUBMITTING"}
                    and any(t.get("slurm_state") not in TERMINAL for t in r["tasks"])]
        return [r for r in self.runs if r["workflow_code"] != "VOIDED" or self.show_voided.get()]

    def show_section(self, section_key):
        super().show_section(section_key)
        if not self.live or not self.service or section_key not in {"attention", "results"}:
            return
        tree = next(w for w in widgets(self.page_host) if isinstance(w, ttk.Treeview))
        foot = self.page_host.winfo_children()[-1]
        runs = self._runs_for_section(section_key)

        def selected():
            items = tree.selection()
            return runs[int(items[0])] if items else None

        def void_selected():
            run = selected()
            if not run or not self.service.can_void_draft(run) or not self._require():
                return
            run_id = run["run_id"]
            if not messagebox.askokcancel("作废草稿",
                                          f"作废 {run_id}？\n\n该轮会从默认列表移除，快照和操作记录仍可查看。",
                                          parent=self.root):
                return

            def done(_):
                if self.current_page == "section":
                    self.show_section(self.current_section)
                elif self.current_page == "home":
                    self.show_home()
                elif self.current_page == "detail":
                    self._redraw_detail(run_id)
                return f"{run_id} 已作废，可在「全部任务与结果」查看。"

            self._run("正在作废草稿…", lambda: self.service.void_draft(run_id), done)

        discard = ttk.Button(foot, text="作废选中草稿…", command=void_selected, state="disabled")
        discard.pack(side="right", padx=(0, 8))

        def update_button(_event):
            run = selected()
            discard.configure(state="normal" if run and self.service.can_void_draft(run) else "disabled")

        tree.bind("<<TreeviewSelect>>", update_button)
        if section_key == "results":
            ttk.Checkbutton(foot, text="显示已作废", variable=self.show_voided,
                            command=lambda: self.show_section(section_key)).pack(side="left")

    def show_home(self):
        super().show_home()
        if not self.live:
            return
        replacements = (
            ("1 项待拍板", f"{len(self._runs_for_section('attention'))} 项有待处理"),
            ("1 个 48 构象", f"{len(self._runs_for_section('active'))} 项已提交或在提交"),
            ("已归档 CREST", f"{sum(r['workflow_code']=='ARCHIVED' for r in self.runs)} 项调度已结束"),
        )
        for old, new in replacements:
            item = self._label("MutedSm.TLabel", old)
            if item:
                item.configure(text=new)
        if self.service is None:
            project = self._label("CardTitle.TLabel", "课题：")
            grant = self._label("GrantBadge.TLabel", "")
            if project:
                project.configure(text="课题：尚未选择")
            if grant:
                grant.configure(text="可用批次授权 0")

    def show_task_detail(self, run, from_section=None):
        if self.live and self.service:
            run = self.service.get(run["run_id"])
            # After a local process exits mid-submit, the same protected button can resume reconciliation.
            if run["workflow_code"] == "SUBMITTING":
                run["workflow_code"], run["workflow_hint"] = "SUBMIT_UNKNOWN", "提交状态待核对"
        self.detail_resubmit_btn = None
        super().show_task_detail(run, from_section)
        if not self.service:
            return
        self._action(self.page_host, "安全下载结果", self.download_results)
        many_logs = 1 < len(run["tasks"]) <= 64
        log_button = self._action(self.page_host, "拉取最新 80 行",
                                  self.fetch_run_logs if many_logs else self.fetch_log_tail)
        if many_logs and log_button:
            log_button.configure(text="刷新本轮状态与日志")
        header = self.page_host.winfo_children()[0]
        if run["workflow_code"] in {"DRAFT", "PENDING_REVIEW", "SUBMIT_FAILED"}:
            ttk.Button(header, text="审阅并提交…", style="Accent.TButton",
                       command=self._approve_current_run).pack(side="right", padx=(0, 6))
        if run.get("slurm_job_id") and run["workflow_code"] in {"QUEUED", "RUNNING", "PARTIAL_FAIL"} and any(
                t.get("slurm_state") not in TERMINAL for t in run["tasks"]):
            ttk.Button(header, text="取消作业…", command=self.cancel_current).pack(side="right", padx=(0, 6))
        elif run.get("slurm_job_id") and all(t.get("slurm_state") in TERMINAL for t in run["tasks"]):
            ttk.Button(header, text="记录人工核查…", command=self.verify_current).pack(side="right", padx=(0, 6))

    def _redraw_detail(self, run_id=None):
        if self.current_page != "detail" or (run_id and self.current_run["run_id"] != run_id):
            return
        run = self.current_run
        tab_index = self.detail_nb.index("current")
        details_file = self.selected_snapshot_file
        selected = self.task_tree.selection()
        task = run["tasks"][int(selected[0])]["task_id"] if selected else None
        overrides = {t["task_id"]: t["retry"] for t in run["tasks"] if t["retry"] != t.get("default_retry")}
        reply = self.reply_var.get() if run["workflow_code"] == "NEEDS_INPUT" else None
        self.show_task_detail(run, self.parent_section_for_detail)
        for item in self.current_run["tasks"]:
            if item["task_id"] in overrides:
                item["retry"] = overrides[item["task_id"]]
        if overrides:
            self._render_subtasks()
        if details_file in self.snapshot_tree.get_children():
            self.snapshot_tree.selection_set(details_file)
            self.snapshot_tree.see(details_file)
        for index, item in enumerate(self.current_run["tasks"]):
            if item["task_id"] == task:
                self.task_tree.selection_set(str(index))
                self.task_tree.see(str(index))
                self._on_subtask_selected()
                break
        if reply is not None and self.current_run["workflow_code"] == "NEEDS_INPUT":
            self.reply_var.set(reply)
        self.detail_nb.select(tab_index)

    def simulate_refresh(self):
        if not self._require():
            return

        def show(result):
            if self.current_page == "detail":
                self._redraw_detail()
            elif self.current_page == "section":
                self.show_section(self.current_section)
            elif self.current_page == "home":
                self.show_home()
            ctx, _ = result
            return "队列已刷新" if not ctx["is_offline"] else "连接未恢复，保留上次确认的队列状态"

        self._run("正在查询 Slurm…", self.service.refresh_status, show)

    def open_bitvise(self):
        if self._require():
            profile = Path(self.context["bitvise_profile"])
            try:
                os.startfile(profile)
            except OSError as exc:
                messagebox.showerror("无法打开 Bitvise", str(exc), parent=self.root)

    def show_about_info(self):
        if self._require():
            if messagebox.askyesno("关于与连接", f"Bitvise 配置：{self.context['bitvise_profile']}\n\n检查 Slurm 只读连接？",
                                   parent=self.root):
                self._run("正在检查连接…", self.service.test_connection,
                          lambda version: messagebox.showinfo("连接正常", version, parent=self.root))

    def show_adopt_demo(self):
        if not self._require():
            return
        jid = simpledialog.askstring("登记远端任务", "Slurm 主作业号", parent=self.root)
        if not jid:
            return
        where = simpledialog.askstring("登记远端任务", "远端绝对工作目录", parent=self.root)
        if not where:
            return
        script = simpledialog.askstring("登记远端任务", "脚本文件名", initialvalue="submit.slurm", parent=self.root)
        if script:
            self._run("正在读取 Slurm 作业信息…", lambda: self.service.adopt_remote_job(jid, where, script),
                      lambda run: self.show_task_detail(run))

    def _return_to_agent(self):
        if not self._require():
            return
        run_id, reply = self.current_run["run_id"], self.reply_var.get()
        self._run("正在保存批示…", lambda: self.service.return_for_revision(run_id, reply),
                  lambda run: self.show_task_detail(run, "attention"))

    def takeover_current_run(self, initial_file=None):
        if not self._require():
            return
        run = self.current_run
        if run["workflow_code"] in {"SUBMITTING", "SUBMIT_UNKNOWN"}:
            messagebox.showinfo("请先核对原提交", "作业号确认后可从本轮接手。", parent=self.root)
            return
        if run["workflow_code"] in EDITABLE:
            self.show_takeover_editor(run, self.parent_section_for_detail, initial_file)
            return
        self._run("正在从历史快照创建草稿…", lambda: self.service.fork_run_as_draft(run["run_id"]),
                  lambda draft: self.show_takeover_editor(draft, "attention", initial_file))

    def open_resubmit_confirm(self):
        if not self._require():
            return
        src = self.current_run
        chosen = [t for t in src["tasks"] if t["retry"] and t["input_rel"]]
        if not chosen:
            messagebox.showinfo("重提", "请选择有明确输入映射的子任务。", parent=self.root)
            return
        lines = "\n".join(f"{t['label']}  {t['input_rel']}" for t in chosen)
        if messagebox.askokcancel("确认重提清单", f"从 {src['run_id']} 创建新草稿：\n\n{lines}", parent=self.root):
            self._run("正在创建重提草稿…",
                      lambda: self.service.fork_run_as_draft(src["run_id"], [t["task_id"] for t in chosen]),
                      lambda run: self.show_takeover_editor(run, "attention"))

    def _sync_sbatch(self):
        try:
            super()._sync_sbatch()
        except (KeyError, ValueError) as exc:
            messagebox.showerror("脚本参数", str(exc), parent=self.root)

    def _load_edit_file(self, path):
        # The preview trims trailing newlines for display; Gaussian input keeps them.
        super()._load_edit_file(path)
        files, editable = self._editor_view_files()
        self._suppress_edit = True
        self.editor_box.configure(state="normal")
        self.editor_box.delete("1.0", "end")
        self.editor_box.insert("1.0", files[path])
        if not editable:
            self.editor_box.configure(state="disabled")
        self._suppress_edit = False

    def _on_editor_key(self):
        if self._suppress_edit:
            return
        files, editable = self._editor_view_files()
        if editable:
            files[self.current_edit_file] = self.editor_box.get("1.0", "end-1c")
            self._refresh_edit_file_tree()
            self._update_editor_diff()

    def _editor_data(self):
        files, editable = self._editor_view_files()
        if not editable:
            raise WorkbenchError("请先切回工作副本。")
        self._on_editor_key()
        v = parse_sbatch_meta(files["scripts/submit.slurm"], self.current_run["stage"])
        controls = {"cpus": self.cpus_var, "mem": self.mem_var, "partition": self.part_var,
                    "time": self.time_var, "array": self.array_var}
        if any(var.get().strip() != v[k] for k, var in controls.items()):
            raise WorkbenchError("请先核对资源表单并和脚本同步，再保存版本。")
        return dict(files), self.remote_dir_var.get().strip(), self.draft_note_var.get().strip()

    def _save_editor_revision(self):
        if not self._require():
            return
        try:
            files, remote, note = self._editor_data()
        except ValueError as exc:
            messagebox.showinfo("保存版本", str(exc), parent=self.root)
            return
        run = self.current_run
        key, current_file = run["run_id"], self.current_edit_file

        def save():
            saved = self.service.save_draft_working(key, files, remote, note, expected_hash=run["working_hash"])
            return self.service.freeze_revision(key, expected_hash=saved["working_hash"])

        self._run("正在保存并冻结版本…", save, lambda record: self.show_takeover_editor(record, "attention", current_file))

    def _approve_current_run(self):
        if not self._require():
            return
        run = self.current_run
        if run["workflow_code"] not in EDITABLE:
            messagebox.showinfo("批准版本", "当前轮次已经提交或正在核对。", parent=self.root)
            return
        if self.current_page == "editor":
            try:
                files, remote, note = self._editor_data()
            except ValueError as exc:
                messagebox.showinfo("批准版本", str(exc), parent=self.root)
                return
            if (files != run["revisions"][-1]["files"] or remote != run["remote_dir"] or note != run["note"]):
                messagebox.showinfo("批准版本", "请先保存工作副本为新版本，再核对差异。", parent=self.root)
                return
        reply = self.reply_var.get().strip() if self.current_page == "detail" and run["workflow_code"] == "NEEDS_INPUT" else ""
        if run["questions"] and reply:
            messagebox.showinfo("此批示需要先落实", "请保存批示退回 Agent，或在工作副本落实后保存新版本。", parent=self.root)
            return
        confirmation = (f"轮次：{run['run_id']}\n版本：{run['current_rev']}\n"
                        f"SHA-256：{run['review_hash']}\n\n确认采用这一版实际提交 Slurm？")
        if messagebox.askyesno("确认提交", confirmation, parent=self.root):
            self._run("正在准备独立目录并提交…",
                      lambda: self.service.approve_and_submit(run["run_id"], run["current_rev"], run["review_hash"],
                                                               reply, accept_current=True),
                      lambda record: self.show_task_detail(record))

    def simulate_reconcile_current(self):
        if self._require():
            run_id = self.current_run["run_id"]
            self._run("正在核对原提交令牌…", lambda: self.service.reconcile_submit(run_id),
                      lambda run: self.show_task_detail(run))

    def fetch_log_tail(self):
        if not self._require() or not self.task_tree.selection():
            return
        run = self.current_run
        run_id = run["run_id"]
        task = run["tasks"][int(self.task_tree.selection()[0])]["task_id"]

        def display(_):
            self._redraw_detail(run_id)
            return f"{run_id} 子任务 {task} 的日志已更新"

        self._run("正在读取所选子任务日志…", lambda: self.service.fetch_log_tail(run_id, task), display)

    def fetch_run_logs(self):
        if not self._require():
            return
        run = self.current_run
        run_id = run["run_id"]
        still_active = any(t.get("slurm_state") not in TERMINAL for t in run["tasks"])

        def read():
            if still_active:
                context, _ = self.service.refresh_status([run_id])
                if context["is_offline"]:
                    return None
            return self.service.fetch_run_logs(run_id)

        def display(info):
            self._redraw_detail(run_id)
            if info is None:
                return "未能确认连接，仍显示上次状态和日志"
            summary = f"{run_id} 已读取 {info['found']}/{info['requested']} 项日志"
            return summary + (f"，{len(info['missing'])} 项暂无日志" if info["missing"] else "")

        self._run("正在更新本轮状态和日志…", read, display)

    def download_results(self):
        if not self._require():
            return
        run_id = self.current_run["run_id"]

        def finished(info):
            if info["folder"]:
                messagebox.showinfo("结果已核验", f"{info['downloaded']} 项\n{info['folder']}", parent=self.root)
            else:
                messagebox.showinfo("结果", f"当前没有可保存的文件。跳过 {info['skipped']} 项。", parent=self.root)
            self._redraw_detail(run_id)
            return f"{run_id} 下载并核验 {info['downloaded']} 项"

        self._run("正在通过 SFTP 下载并校验结果…", lambda: self.service.download_results(run_id), finished)

    def cancel_current(self):
        if self._require():
            run = self.current_run
            if messagebox.askyesno("取消作业", f"向 Slurm 请求取消整轮 {run['slurm_job_id']}？", parent=self.root):
                self._run("正在发送取消请求…", lambda: self.service.cancel_job(run["run_id"]),
                          lambda record: self.show_task_detail(record))

    def verify_current(self):
        if self._require():
            run_id = self.current_run["run_id"]
            note = simpledialog.askstring("人工核查", "记录核查结论或依据", parent=self.root)
            if note and note.strip():
                self._run("正在保存人工核查…", lambda: self.service.mark_verified(run_id, note),
                          lambda record: self.show_task_detail(record))

    def show_grant_info(self):
        if not self._require():
            return
        grants = self.service.manage_grants("list")
        text = "\n".join(f"{g['grant_id']} · 剩余 {g['remaining_submissions']} 次 · {g['expires_at']}" for g in grants)
        choice = messagebox.askyesnocancel("批次授权管理",
                    (text or "还没有批次授权。") + "\n\n是：创建授权    否：撤销授权    取消：返回", parent=self.root)
        if choice is None:
            return
        if not choice:
            gid = simpledialog.askstring("撤销授权", "授权编号", parent=self.root)
            if gid:
                self._run("正在撤销授权…", lambda: self.service.manage_grants("revoke", {"grant_id": gid}),
                          lambda _: self.show_home())
            return
        raw = simpledialog.askstring("创建批次授权", "输入已冻结的草稿轮次，用逗号分隔", parent=self.root)
        if not raw:

            return
        ids = list(dict.fromkeys(x.strip() for x in raw.split(",") if x.strip()))
        if not ids:
            return
        hours = simpledialog.askinteger("授权期限", "授权有效小时数", initialvalue=12, minvalue=1, parent=self.root)
        if not hours:
            return
        try:
            selected = [self.service.get(key) for key in ids]
        except (OSError, ValueError) as e:
            messagebox.showerror("授权", str(e), parent=self.root)
            return
        scope = {r["run_id"]: dict(rev=r["current_rev"], hash=r["review_hash"]) for r in selected}
        summary = "\n".join(f"{k} {v['rev']} {v['hash'][:12]}" for k, v in scope.items())
        if messagebox.askyesno("确认批次授权", f"允许 Agent 提交以下已审阅版本，有效 {hours} 小时：\n\n{summary}", parent=self.root):
            data = dict(run_ids=ids, max_submissions=len(ids), valid_hours=hours, expected_scope=scope)
            self._run("正在登记批次授权…", lambda: self.service.manage_grants("create", data),
                      lambda grant: messagebox.showinfo("授权已登记", grant["grant_id"], parent=self.root))


def main():
    parser = argparse.ArgumentParser(description="启动 HPC Workbench")
    parser.add_argument("--project")
    args = parser.parse_args()
    enable_dpi_awareness()
    root = tk.Tk()
    LiveWorkbench(root, args.project)
    root.mainloop()


if __name__ == "__main__":
    main()
