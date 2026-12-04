import json
import os
import tempfile
import threading
import unittest
from unittest import mock

from multi_machine import TestTarget, run_parallel, run_target, safe_target_name


class FakeDocker:
    TEST_STATE_RUNNING = "running"
    TEST_STATE_COMPLETED = "completed"
    TEST_STATE_ABNORMAL = "abnormal"
    code_mount_path = "/benchmark/code"

    def __init__(self, name, barrier):
        self.container_name = name
        self.barrier = barrier
        self.states = []
        self.downloaded_from = None

    def container_is_running(self):
        return True

    def write_script(self, script, filename):
        self.script = script
        return "/benchmark/code/" + filename

    def set_test_state(self, state):
        self.states.append(state)

    def run_script(self, filename, callback, timeout, stop_event):
        self.barrier.wait(timeout=5)
        callback("running\n")
        return 0

    def download_logs(self, remote_dir, result_dir, callback):
        self.downloaded_from = remote_dir
        log = os.path.join(result_dir, "test_1_8_8.log")
        with open(log, "w", encoding="utf-8") as handle:
            handle.write("test output")
        return [log]

    def download_extra_files(self, names, result_dir, callback):
        return []


class ParallelTests(unittest.TestCase):
    def test_target_names_are_safe_for_result_directories(self):
        self.assertEqual(safe_target_name("host-1.example"), "host-1.example")
        for name in ("..", "CON", "a/b", "host:", "name."):
            self.assertEqual(safe_target_name(name), "")

    def test_two_targets_run_concurrently_and_keep_results_separate(self):
        barrier = threading.Barrier(2)
        targets = [TestTarget(name, mock.Mock(host=name), FakeDocker(name, barrier))
                   for name in ("machine_a", "machine_b")]
        done = {}
        with tempfile.TemporaryDirectory() as directory, mock.patch(
                "multi_machine.parse_log_directory", side_effect=lambda folder, csv: [
                    {"input_len": 8}]):
            threads = run_parallel(
                targets, "script", "test_logs_123", directory, "comparison",
                threading.Event(), lambda name, message: None,
                lambda name, path, error: done.update({name: (path, error)}))
            for thread in threads:
                thread.join(timeout=6)
                self.assertFalse(thread.is_alive())
            self.assertEqual(set(done), {"machine_a", "machine_b"})
            for target in targets:
                path, error = done[target.name]
                self.assertIsNone(error)
                self.assertIn(target.name, path)
                self.assertEqual(target.docker.downloaded_from,
                                 "/benchmark/code/test_logs_123")
                self.assertEqual(target.docker.states,
                                 ["running", "completed"])
                with open(os.path.join(os.path.dirname(path), "task_info.json"),
                          encoding="utf-8") as handle:
                    self.assertEqual(json.load(handle)["target"], target.name)

    def test_cancelled_target_never_starts_script(self):
        docker = FakeDocker("a", threading.Barrier(1))
        cancel = threading.Event()
        cancel.set()
        with tempfile.TemporaryDirectory() as directory:
            result = run_target(TestTarget("a", mock.Mock(), docker), "script",
                                "logs", directory, "task", cancel, lambda _: None)
        self.assertIsNone(result)
        self.assertFalse(hasattr(docker, "script"))

    def test_download_error_marks_container_abnormal(self):
        docker = FakeDocker("a", threading.Barrier(1))
        docker.download_logs = mock.Mock(side_effect=OSError("download failed"))
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(OSError, "download failed"):
                run_target(TestTarget("a", mock.Mock(), docker), "script",
                           "logs", directory, "task", threading.Event(),
                           lambda _: None)
        self.assertEqual(docker.states[-1], "abnormal")
