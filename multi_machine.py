"""Run one AISBench test plan concurrently on independent remote containers."""

import json
import os
import re
import threading
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Optional

from docker_manager import DockerManager
from log_parser import parse_log_directory


WINDOWS_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL"} | {
    f"{prefix}{number}" for prefix in ("COM", "LPT") for number in range(1, 10)}


def safe_target_name(name: str) -> str:
    """Return a path-safe target label, or an empty string if invalid."""
    if (not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]*", name or "")
            or name.endswith(".") or name.upper().split(".")[0] in WINDOWS_RESERVED_NAMES):
        return ""
    return name


@dataclass
class TestTarget:
    name: str
    ssh: object
    docker: DockerManager


def run_target(target: TestTarget, script: str, log_dir_name: str,
               output_dir: str, task_name: str, cancel: threading.Event,
               log: Callable[[str], None]) -> Optional[str]:
    """Run and collect one target; return its CSV path when results exist."""
    docker = target.docker
    if cancel.is_set():
        return None
    if not docker.container_is_running():
        raise RuntimeError("容器未运行")
    container_script = docker.write_script(script, "run_tests.sh")
    if not container_script:
        raise RuntimeError("无法写入测试脚本")
    docker.set_test_state(docker.TEST_STATE_RUNNING)
    completed = False
    try:
        code = docker.run_script("run_tests.sh", callback=log,
                                 timeout=7200, stop_event=cancel)
        if cancel.is_set():
            return None
        docker.set_test_state(docker.TEST_STATE_COMPLETED if code == 0
                              else docker.TEST_STATE_ABNORMAL)
        log(f"测试脚本退出码: {code}\n")
        remote_dir = f"{docker.code_mount_path}/{log_dir_name}"
        result_dir = os.path.join(output_dir, task_name, target.name)
        os.makedirs(result_dir, exist_ok=True)
        files = docker.download_logs(remote_dir, result_dir, callback=log)
        docker.download_extra_files(["aisbench_all.log", "aisbench_result.csv"],
                                    result_dir, callback=log)
        if not files:
            raise RuntimeError("未下载到测试日志")
        csv_path = os.path.join(result_dir, f"results_{target.name}.csv")
        rows = parse_log_directory(result_dir, csv_path)
        with open(os.path.join(result_dir, "task_info.json"), "w",
                  encoding="utf-8") as handle:
            json.dump({"task_name": task_name, "target": target.name,
                       "host": target.ssh.host,
                       "container_name": docker.container_name,
                       "status": ("partial_failure" if code else "completed")
                       if rows else "no_results",
                       "result_count": len(rows),
                       "finished_at": datetime.now().isoformat(timespec="seconds")},
                      handle, ensure_ascii=False, indent=2)
        if not rows:
            raise RuntimeError("日志中没有有效测试结果")
        completed = True
        return csv_path
    finally:
        if not completed:
            docker.set_test_state(docker.TEST_STATE_ABNORMAL)


def run_parallel(targets, script, log_dir_name, output_dir, task_name,
                 cancel, on_log, on_done):
    """Start one worker per target; callbacks may run on worker threads."""
    def worker(target):
        try:
            path = run_target(target, script, log_dir_name, output_dir,
                              task_name, cancel,
                              lambda message: on_log(target.name, message))
            on_done(target.name, path, None)
        except Exception as exc:
            on_done(target.name, None, str(exc))

    threads = []
    for target in targets:
        thread = threading.Thread(target=worker, args=(target,), daemon=True)
        thread.start()
        threads.append(thread)
    return threads
