"""Tkinter controls for concurrent comparison runs."""

import re
import shlex
import threading
import tkinter as tk
from datetime import datetime
from tkinter import ttk, filedialog

from docker_manager import DockerManager
from i18n import showerror, showwarning
from multi_machine import TestTarget, run_parallel, safe_target_name
from result_compare import ResultCompareDialog
from ssh_manager import SSHManager


class MultiMachineDialog:
    def __init__(self, app):
        self.app = app
        self.targets = {}
        self.borrowed = set()
        self.results = {}
        self.pending = set()
        self.cancel = threading.Event()
        self.window = tk.Toplevel(app.root)
        self.window.title("多机对比测试")
        self.window.geometry("940x660")
        self.window.minsize(760, 520)
        self.window.transient(app.root)
        self.window.grab_set()
        self.window.protocol("WM_DELETE_WINDOW", self._close)
        self._build()
        for identity, record in app._targets.items():
            ssh = record["ssh"]
            docker = (app.docker if identity == app._active_target else
                      record["state"]["docker"])
            if not ssh.connected or not docker or not docker.container_name:
                continue
            base = re.sub(r"[^A-Za-z0-9_.-]", "_", f"host_{ssh.host}_{ssh.port}")
            name = base
            suffix = 2
            while name in self.targets:
                name = f"{base}_{suffix}"
                suffix += 1
            self.targets[name] = TestTarget(name, ssh, docker)
            self.borrowed.add(name)
            self._update_row(name, "已连接", docker.container_name)
        self.tree.selection_set(self.tree.get_children())
        self.progress.config(text=f"已加载 {len(self.targets)} 台已部署测试机")

    def _build(self):
        form = tk.LabelFrame(self.window, text="添加已部署的测试机", padx=10, pady=8)
        form.pack(fill=tk.X, padx=10, pady=8)
        self.fields = {}
        labels = [("名称", "name", ""), ("主机", "host", ""),
                  ("端口", "port", "22"), ("用户", "user", "root"),
                  ("容器名", "container", "")]
        for index, (label, key, default) in enumerate(labels):
            tk.Label(form, text=label).grid(row=0, column=index, sticky=tk.W)
            var = tk.StringVar(value=default)
            self.fields[key] = var
            tk.Entry(form, textvariable=var, width=16 if key != "container" else 27).grid(
                row=1, column=index, padx=(0, 7), sticky=tk.EW)
        form.columnconfigure(4, weight=1)
        tk.Label(form, text="密码").grid(row=2, column=0, sticky=tk.W, pady=(8, 0))
        self.password = tk.StringVar()
        tk.Entry(form, textvariable=self.password, show="*").grid(
            row=3, column=0, sticky=tk.EW, padx=(0, 7))
        tk.Label(form, text="密钥路径").grid(row=2, column=1, sticky=tk.W, pady=(8, 0))
        self.key_path = tk.StringVar()
        tk.Entry(form, textvariable=self.key_path).grid(
            row=3, column=1, columnspan=2, sticky=tk.EW, padx=(0, 7))
        tk.Button(form, text="浏览", command=self._browse_key).grid(row=3, column=3)
        self.add_button = tk.Button(form, text="连接并添加", command=self._add)
        self.add_button.grid(row=3, column=4, sticky=tk.E)

        columns = ("name", "host", "container", "status")
        self.tree = ttk.Treeview(self.window, columns=columns, show="headings",
                                 selectmode="extended", height=7)
        for key, title, width in [("name", "名称", 130), ("host", "SSH 主机", 190),
                                  ("container", "容器", 330), ("status", "状态", 180)]:
            self.tree.heading(key, text=title)
            self.tree.column(key, width=width)
        self.tree.pack(fill=tk.X, padx=10)
        tk.Label(self.window, text="选中本次参与测试的机器（Ctrl 可多选）"
                 ).pack(anchor=tk.W, padx=10, pady=(3, 0))
        tk.Button(self.window, text="移除选中机器", command=self._remove).pack(
            anchor=tk.W, padx=10, pady=5)

        options = tk.Frame(self.window)
        options.pack(fill=tk.X, padx=10, pady=6)
        tk.Label(options, text="任务名称").pack(side=tk.LEFT)
        self.task_name = tk.StringVar(value=self.app.task_name_var.get().strip())
        tk.Entry(options, textvariable=self.task_name, width=23).pack(side=tk.LEFT, padx=5)
        tk.Label(options, text="结果目录").pack(side=tk.LEFT, padx=(10, 0))
        self.output_dir = tk.StringVar(value=self.app.local_output_var.get())
        tk.Entry(options, textvariable=self.output_dir).pack(
            side=tk.LEFT, fill=tk.X, expand=True, padx=5)
        tk.Button(options, text="浏览", command=self._browse_output).pack(side=tk.LEFT)

        actions = tk.Frame(self.window)
        actions.pack(fill=tk.X, padx=10, pady=5)
        self.start_button = tk.Button(actions, text="并行执行测试", command=self._start)
        self.start_button.pack(side=tk.LEFT)
        self.stop_button = tk.Button(actions, text="终止全部", command=self._stop,
                                     state=tk.DISABLED)
        self.stop_button.pack(side=tk.LEFT, padx=7)
        self.compare_button = tk.Button(actions, text="对比结果", command=self._compare,
                                        state=tk.DISABLED)
        self.compare_button.pack(side=tk.LEFT)
        self.progress = tk.Label(actions, text="连接至少两台已部署并配置的测试机")
        self.progress.pack(side=tk.LEFT, padx=12)
        self.log = tk.Text(self.window, height=12, wrap=tk.WORD, state=tk.DISABLED)
        self.log.pack(fill=tk.BOTH, expand=True, padx=10, pady=(4, 10))

    def _browse_key(self):
        path = filedialog.askopenfilename(parent=self.window)
        if path:
            self.key_path.set(path)

    def _browse_output(self):
        path = filedialog.askdirectory(parent=self.window)
        if path:
            self.output_dir.set(path)

    def _append(self, text):
        self.log.config(state=tk.NORMAL)
        self.log.insert(tk.END, text)
        self.log.see(tk.END)
        self.log.config(state=tk.DISABLED)

    def _update_row(self, name, status, container=None):
        target = self.targets.get(name)
        host = target.ssh.host if target else ""
        container = container or (target.docker.container_name if target else "")
        values = (name, host, container, status)
        if self.tree.exists(name):
            self.tree.item(name, values=values)
        else:
            self.tree.insert("", tk.END, iid=name, values=values)

    def _add(self):
        values = {key: var.get().strip() for key, var in self.fields.items()}
        name = values["name"] or values["host"]
        if not safe_target_name(name):
            showwarning("提示", "名称只能包含英文字母、数字、下划线、点和短横线")
            return
        if not values["host"] or not values["user"] or not values["container"]:
            showwarning("提示", "请填写主机、用户和已部署容器名")
            return
        if name in self.targets:
            showwarning("提示", "该名称已添加")
            return
        try:
            port = int(values["port"])
            if not 1 <= port <= 65535:
                raise ValueError()
        except ValueError:
            showwarning("提示", "SSH 端口必须为 1-65535")
            return
        for target in self.targets.values():
            if (target.ssh.host, target.ssh.port,
                    target.docker.container_name) == (
                    values["host"], port, values["container"]):
                showwarning("提示", "该容器已添加")
                return
        password = self.password.get() or None
        key_path = self.key_path.get().strip() or None
        if not password and not key_path:
            showwarning("提示", "请填写密码或密钥路径")
            return
        self.add_button.config(state=tk.DISABLED)
        self.progress.config(text=f"正在连接 {values['host']}...")

        def connect():
            ssh = SSHManager()
            ok, message = ssh.connect(values["host"], port, values["user"],
                                      password, key_path)
            if ok:
                docker = DockerManager(ssh)
                docker.container_name = values["container"]
                ok = docker.container_is_running()
                if ok:
                    code, _, _ = ssh.execute(
                        "docker exec " + shlex.quote(values["container"]) +
                        " test -f " + shlex.quote(docker.code_mount_path + "/config.py"))
                    ok = code == 0
                    if not ok:
                        message = "容器内缺少 AISBench config.py"
                else:
                    message = "容器不存在或未运行"
            if not ok:
                ssh.disconnect()
            self.app.root.after(0, lambda: self._added(name, ssh, docker if ok else None,
                                                       message))

        threading.Thread(target=connect, daemon=True).start()

    def _added(self, name, ssh, docker, message):
        if not self.window.winfo_exists():
            ssh.disconnect()
            return
        self.add_button.config(state=tk.NORMAL)
        if docker:
            self.targets[name] = TestTarget(name, ssh, docker)
            self._update_row(name, "已连接")
            self.tree.selection_add(name)
            self.password.set("")
            self.progress.config(text=f"已连接 {len(self.targets)} 台测试机")
        else:
            self.progress.config(text=message)
            showerror("连接失败", message)

    def _remove(self):
        if self.pending:
            return
        for name in self.tree.selection():
            target = self.targets.pop(name)
            if name not in self.borrowed:
                target.ssh.disconnect()
            self.borrowed.discard(name)
            self.tree.delete(name)

    def _start(self):
        if self.app._test_running:
            showwarning("提示", "请等待当前单机测试结束")
            return
        if self.app._deploy_running or self.app._cleanup_running:
            showwarning("提示", "请等待当前部署或清理完成")
            return
        selected = list(self.tree.selection())
        if len(selected) < 2:
            showwarning("提示", "请至少选择两台已部署的测试机")
            return
        if not self.app.designer.test_cases:
            showwarning("提示", "请先生成测试用例")
            return
        name = self.task_name.get().strip()
        from main import sanitize_task_name
        name = sanitize_task_name(name)
        if not name or not self.output_dir.get().strip():
            showwarning("提示", "请填写任务名称和结果目录")
            return
        if not self.app._sync_request_rate():
            showwarning("提示", "请求发送速率无效")
            return
        self.cancel.clear()
        self.results.clear()
        self.pending = set(selected)
        self._run_target_count = len(selected)
        self.start_button.config(state=tk.DISABLED)
        self.stop_button.config(state=tk.NORMAL)
        self.compare_button.config(state=tk.DISABLED)
        commands = self.app.designer.generate_commands()
        script, log_dir_name = self.app.designer.generate_shell_script(commands)
        self.progress.config(text=f"运行中: {len(self.pending)} 台")
        for target_name in selected:
            self._update_row(target_name, "运行中")
        run_name = f"{name}_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}"
        run_parallel([self.targets[target_name] for target_name in selected],
                     script, log_dir_name,
                     self.output_dir.get().strip(), run_name, self.cancel,
                     lambda target, message: self.app.root.after(
                         0, lambda: self._append(f"[{target}] {message}")),
                     lambda target, path, error: self.app.root.after(
                         0, lambda: self._finished(target, path, error)))

    def _finished(self, name, path, error):
        if not self.window.winfo_exists():
            return
        self.pending.discard(name)
        if path:
            self.results[name] = path
        self._update_row(name, "完成" if path else ("已终止" if self.cancel.is_set()
                                              else f"失败: {error}"))
        if error:
            self._append(f"[{name}] {error}\n")
        if not self.pending:
            self.start_button.config(state=tk.NORMAL)
            self.stop_button.config(state=tk.DISABLED)
            self.compare_button.config(state=tk.NORMAL if len(self.results) >= 2
                                       else tk.DISABLED)
            self.progress.config(text=f"完成: {len(self.results)}/{self._run_target_count} 台")

    def _stop(self):
        self.cancel.set()
        self.stop_button.config(state=tk.DISABLED)
        self.progress.config(text="正在终止...")
        for name in list(self.pending):
            target = self.targets[name]
            threading.Thread(target=target.docker.stop_script,
                             args=("run_tests.sh",), daemon=True).start()

    def _compare(self):
        names = list(self.results)
        dialog = ResultCompareDialog(self.window)
        dialog.file_a_var.set(self.results[names[0]])
        dialog.file_b_var.set(self.results[names[1]])
        dialog.label_a_var.set(names[0])
        dialog.label_b_var.set(names[1])
        dialog._load_data()

    def _close(self):
        if self.pending:
            showwarning("提示", "请先终止测试并等待任务结束")
            return
        for name, target in self.targets.items():
            if name not in self.borrowed:
                target.ssh.disconnect()
        self.window.destroy()
