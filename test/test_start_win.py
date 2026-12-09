"""Verify launcher lifetime without opening Qt or accessing market data."""
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest


class StartWinTest(unittest.TestCase):
    def test_launcher_returns_and_app_survives_terminal_hangup(self):
        for shell in ("sh", "bash"):
            with self.subTest(shell=shell), tempfile.TemporaryDirectory(prefix="start win ") as directory:
                root = Path(directory)
                shutil.copy(Path(__file__).resolve().parents[1] / "start_win.sh", root)
                (root / "win_main.py").write_text(
                    "import json, os, pathlib, sys, time\n"
                    "pathlib.Path('started.json').write_text(json.dumps([os.getpid(), sys.argv[1:]]))\n"
                    "print('app ready', flush=True)\n"
                    "time.sleep(30)\n"
                )
                # Avoid creating real power assertions in this process-lifetime test.
                (root / "caffeinate").write_text(
                    "#!/bin/sh\nprintf '%s\\n' \"$@\" > caffeinate.args\n"
                    "shift\nif [ \"$1\" != '-w' ]; then exec \"$@\"; fi\n"
                )
                (root / "caffeinate").chmod(0o755)
                process = subprocess.Popen(
                    [shell, str(root / "start_win.sh"), "argument with spaces"],
                    cwd="/tmp", start_new_session=True,
                    env={**os.environ, "PYTHON_BIN": sys.executable,
                         "PATH": str(root) + os.pathsep + os.environ["PATH"]},
                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                )
                second = None
                try:
                    try:
                        output, error = process.communicate(timeout=3)
                    except subprocess.TimeoutExpired:
                        self.fail("启动脚本仍占用前台，未在 3 秒内返回")
                    self.assertEqual(process.returncode, 0, error)
                    deadline = time.monotonic() + 3
                    while (not (root / "started.json").exists()
                           or not (root / "caffeinate.args").exists()) and time.monotonic() < deadline:
                        time.sleep(0.02)
                    pid, arguments = json.loads((root / "started.json").read_text())
                    self.assertEqual(arguments, ["argument with spaces"])
                    os.killpg(process.pid, signal.SIGHUP)
                    time.sleep(0.1)
                    os.kill(pid, 0)
                    self.assertIn(str(pid), output)
                    self.assertIn("app ready", (root / "logs/win_main.log").read_text())
                    self.assertEqual((root / "caffeinate.args").read_text().splitlines(),
                                     ["-is", "-w", str(pid)])
                    second = subprocess.Popen(
                        [shell, str(root / 'start_win.sh')], cwd='/tmp', start_new_session=True,
                        env={**os.environ, 'PYTHON_BIN':sys.executable,
                             'PATH':str(root)+os.pathsep+os.environ['PATH']},
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                    second_output, second_error = second.communicate(timeout=3)
                    self.assertEqual(second.returncode, 0, second_error)
                    self.assertIn('跳过重复启动', second_output)
                    self.assertIn(str(pid), second_output)
                    self.assertEqual(json.loads((root / 'started.json').read_text())[0], pid)
                finally:
                    if second is not None:
                        try:
                            os.killpg(second.pid, signal.SIGKILL)
                        except ProcessLookupError:
                            pass
                        second.communicate(timeout=3)
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                    process.communicate(timeout=3)


if __name__ == "__main__":
    unittest.main()
