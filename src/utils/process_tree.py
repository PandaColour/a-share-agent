"""Terminate only the owned analysis process and its agent descendants."""
import os
import psutil


def terminate_process_tree(pid):
    if not pid or int(pid) == os.getpid():
        return
    try:
        parent = psutil.Process(int(pid))
        descendants = parent.children(recursive=True)
    except psutil.NoSuchProcess:
        return
    for process in reversed(descendants):
        try:
            process.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    _, alive = psutil.wait_procs(descendants, timeout=0.25)
    for process in alive:
        try:
            process.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    try:
        parent.terminate()
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        pass
