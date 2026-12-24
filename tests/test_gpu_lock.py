import contextlib
import io
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import gpu_lock  # noqa: E402

TOOL = [sys.executable, str(ROOT / "gpu_lock.py")]


class GpuLockTest(unittest.TestCase):
    """These tests start real programs, because the lock works between programs."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        os.environ["GPU_LOCK_FILE"] = str(self.folder / "lock")
        self.addCleanup(os.environ.pop, "GPU_LOCK_FILE")

    def start_holder(self, seconds=60):
        """Starts a program that takes the lock and waits until it really has it."""
        code = (f"import sys, time; sys.path.insert(0, {str(ROOT)!r}); import gpu_lock\n"
                f"with gpu_lock.GpuLock('holder'): print('ready', flush=True); time.sleep({seconds})")
        holder = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        self.addCleanup(holder.stdout.close)
        self.addCleanup(holder.wait)
        self.addCleanup(holder.kill)
        self.assertEqual(holder.stdout.readline().strip(), "ready")
        return holder

    def run_tool(self, *arguments):
        return subprocess.run([*TOOL, *arguments], capture_output=True, text=True, timeout=30)

    def test_owner_is_shown_with_minutes_or_seconds(self):
        for seconds, text in [(5, "for 5 s"), (59, "for 59 s"), (60, "for 1 min"), (754, "for 12 min")]:
            owner = {"name": "render", "pid": 1, "since": time.time() - seconds - 0.5}
            self.assertIn(text, gpu_lock.describe_owner(owner))

    def test_lock_is_free_before_and_after_use(self):
        self.assertIsNone(gpu_lock.status())
        with gpu_lock.GpuLock("test"):
            self.assertEqual(gpu_lock.status()["name"], "test")
        self.assertIsNone(gpu_lock.status())

    def test_lock_is_free_after_an_error(self):
        with self.assertRaises(ValueError):
            with gpu_lock.GpuLock("test"):
                raise ValueError
        self.assertIsNone(gpu_lock.status())

    def test_lock_can_be_freed_while_somebody_reads_the_owner(self):
        with gpu_lock.GpuLock("test"):
            reader = open(gpu_lock.owner_path())
            self.addCleanup(reader.close)
        self.assertIsNone(gpu_lock.status())

    def test_same_object_cannot_be_used_twice(self):
        lock = gpu_lock.GpuLock("test")
        with lock:
            with self.assertRaises(RuntimeError):
                with lock:
                    pass
            self.assertEqual(gpu_lock.status()["name"], "test")

    def test_second_program_waits_for_the_first(self):
        self.start_holder(seconds=2)
        start = time.monotonic()
        with contextlib.redirect_stderr(io.StringIO()) as output, gpu_lock.GpuLock("second"):
            self.assertGreater(time.monotonic() - start, 1)
        self.assertIn("GPU is used by holder", output.getvalue())

    def test_killed_program_frees_the_lock(self):
        holder = self.start_holder()
        holder.kill()
        holder.wait()
        with gpu_lock.GpuLock("next", timeout=5):
            self.assertEqual(gpu_lock.status()["name"], "next")

    def test_timeout_names_the_owner(self):
        self.start_holder()
        with self.assertRaisesRegex(TimeoutError, "holder"):
            with gpu_lock.GpuLock("test", timeout=0):
                pass

    def test_child_can_use_the_lock_of_its_parent(self):
        result = self.run_tool("run", "--", *TOOL, "run", "--timeout", "0", "--",
                               sys.executable, "-c", "print('inner')")
        self.assertEqual(result.stdout.strip(), "inner")
        self.assertEqual(result.returncode, 0)

    def test_run_returns_the_exit_code_of_the_command(self):
        result = self.run_tool("run", "--", sys.executable, "-c", "raise SystemExit(7)")
        self.assertEqual(result.returncode, 7)

    def test_run_gives_up_after_the_timeout(self):
        self.start_holder()
        result = self.run_tool("run", "--timeout", "0", "--", sys.executable, "-c", "print('no')")
        self.assertEqual(result.returncode, gpu_lock.EXIT_TIMEOUT)
        self.assertEqual(result.stdout, "")

    def test_run_reports_an_unknown_command(self):
        self.assertEqual(self.run_tool("run", "--", "no-such-program").returncode, 127)

    def test_lock_path_that_cannot_be_opened(self):
        os.environ["GPU_LOCK_FILE"] = str(self.folder / "missing" / "lock")
        self.assertEqual(self.run_tool("status").returncode, 2)
        self.assertEqual(self.run_tool("run", "--", sys.executable, "-V").returncode, 2)

    def test_status_command(self):
        self.assertEqual(self.run_tool("status").stdout.strip(), "GPU is free")
        self.start_holder()
        result = self.run_tool("status")
        self.assertIn("holder", result.stdout)
        self.assertEqual(result.returncode, 1)

    def test_many_programs_never_overlap(self):
        log = self.folder / "log.txt"
        code = ("import sys, time; log = open(sys.argv[1], 'a'); log.write('start\\n'); log.flush(); "
                "time.sleep(0.05); log.write('end\\n'); log.close()")
        programs = [subprocess.Popen([*TOOL, "run", "--", sys.executable, "-c", code, str(log)],
                                     stderr=subprocess.DEVNULL) for _ in range(5)]
        for program in programs:
            self.assertEqual(program.wait(60), 0)
        self.assertEqual(log.read_text().split(), ["start", "end"] * 5)


if __name__ == "__main__":
    unittest.main()
