# -*- coding: utf-8 -*-
"""
受控子进程执行：超时、取消、资源回收（R-003-AC-06）。

stdout 读取在独立线程进行，主循环以短超时轮询 cancel_event / deadline，
避免真实管道无输出时阻塞 readline 导致超时与取消失效（R003-BUG-001）。
"""

from __future__ import annotations

import queue
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional, Sequence, TextIO

PopenFactory = Callable[..., subprocess.Popen]

_POLL_SLICE_SECONDS = 0.05


@dataclass
class ProcessOutcome:
    returncode: int
    stdout_text: str
    timed_out: bool = False
    cancelled: bool = False
    error: Optional[str] = None


class CancellableProcess:
    """包装 Popen，支持超时与外部 cancel。"""

    def __init__(
        self,
        popen: subprocess.Popen,
        *,
        cancel_event: Optional[threading.Event] = None,
    ) -> None:
        self.popen = popen
        self.cancel_event = cancel_event or threading.Event()
        self._killed = False

    @property
    def pid(self) -> Optional[int]:
        return self.popen.pid

    def request_cancel(self) -> None:
        self.cancel_event.set()
        self.terminate()

    def terminate(self) -> None:
        if self.popen.poll() is not None:
            return
        self._killed = True
        if isinstance(self.popen, subprocess.Popen):
            from src.utils.process_tree import terminate_process_tree
            terminate_process_tree(self.popen.pid)
        try:
            self.popen.terminate()
        except ProcessLookupError:
            return
        try:
            self.popen.wait(timeout=2)
        except subprocess.TimeoutExpired:
            try:
                self.popen.kill()
            except ProcessLookupError:
                pass
            try:
                self.popen.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass

    def read_stdout_until_done(
        self,
        *,
        timeout_seconds: Optional[float],
        line_callback: Optional[Callable[[str], None]] = None,
        stdin_text: Optional[str] = None,
    ) -> ProcessOutcome:
        if stdin_text is not None and self.popen.stdin is not None:
            self.popen.stdin.write(stdin_text)
            self.popen.stdin.close()

        chunks: list[str] = []
        deadline = (
            time.monotonic() + timeout_seconds if timeout_seconds is not None else None
        )
        stdout: Optional[TextIO] = self.popen.stdout
        line_queue: queue.Queue[tuple[str, Optional[str]]] = queue.Queue()
        timed_out = False
        cancelled = False

        def _emit(line: str) -> None:
            chunks.append(line)
            if line_callback:
                # 按行回调；整块残留按行拆分
                if "\n" in line[:-1] or line.count("\n") > 1:
                    for part in line.splitlines(keepends=True):
                        line_callback(part)
                else:
                    line_callback(line)

        def reader() -> None:
            try:
                if stdout is None:
                    return
                while True:
                    line = stdout.readline()
                    if line:
                        line_queue.put(("line", line))
                        continue
                    # EOF 或假进程空读：进程已结束则排空并退出
                    if self.popen.poll() is not None:
                        remainder = stdout.read() or ""
                        if remainder:
                            line_queue.put(("line", remainder))
                        break
                    # 仍在运行但暂无输出（Fake hang）：短暂让出，避免读线程占死
                    time.sleep(0.01)
            finally:
                line_queue.put(("done", None))

        reader_thread = threading.Thread(
            target=reader, name="agent-stdout-reader", daemon=True
        )
        reader_thread.start()

        while True:
            if self.cancel_event.is_set():
                cancelled = True
                self.terminate()
                break
            if deadline is not None and time.monotonic() >= deadline:
                timed_out = True
                self.terminate()
                break

            wait_for = _POLL_SLICE_SECONDS
            if deadline is not None:
                wait_for = min(wait_for, max(0.001, deadline - time.monotonic()))

            try:
                kind, data = line_queue.get(timeout=wait_for)
            except queue.Empty:
                continue

            if kind == "done":
                break
            if kind == "line" and data:
                _emit(data)

        # 外部 cancel()/超时终止后，读线程可能先于主循环标志位放入 done：收尾再核对
        if self.cancel_event.is_set():
            cancelled = True
        elif deadline is not None and time.monotonic() >= deadline:
            timed_out = True

        if not cancelled and not timed_out:
            # 正常结束：排空队列残留
            while True:
                try:
                    kind, data = line_queue.get_nowait()
                except queue.Empty:
                    break
                if kind == "line" and data:
                    _emit(data)

        reader_thread.join(timeout=2.0)
        # 超时/取消后尽量排空已读到的行，不阻塞
        while True:
            try:
                kind, data = line_queue.get_nowait()
            except queue.Empty:
                break
            if kind == "line" and data:
                _emit(data)

        if self.popen.poll() is None:
            self.terminate()
        returncode = self.popen.poll()
        if returncode is None:
            returncode = -1

        # 取消优先于超时，避免 SIGTERM 被误报为普通 FAILURE
        error = None
        if cancelled:
            error = "process cancelled"
        elif timed_out:
            error = f"process timed out after {timeout_seconds}s"
        elif returncode != 0:
            error = f"process exited with code {returncode}"

        return ProcessOutcome(
            returncode=returncode,
            stdout_text="".join(chunks),
            timed_out=timed_out,
            cancelled=cancelled,
            error=error,
        )


def default_popen_factory(*args, **kwargs) -> subprocess.Popen:
    return subprocess.Popen(*args, **kwargs)


def start_process(
    cmd: Sequence[str],
    *,
    cwd: str,
    env: Optional[dict[str, str]] = None,
    stdin_pipe: bool = True,
    popen_factory: Optional[PopenFactory] = None,
    cancel_event: Optional[threading.Event] = None,
) -> CancellableProcess:
    factory = popen_factory or default_popen_factory
    popen = factory(
        list(cmd),
        cwd=cwd,
        env=env,
        stdin=subprocess.PIPE if stdin_pipe else subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        bufsize=1,
    )
    return CancellableProcess(popen, cancel_event=cancel_event)
