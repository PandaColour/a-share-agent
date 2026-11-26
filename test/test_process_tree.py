import subprocess
import sys
import time
import unittest
import psutil

class ProcessTreeTests(unittest.TestCase):
    def test_cancel_reaps_child_agent_process(self):
        from src.utils.process_tree import terminate_process_tree
        code='import subprocess,sys,time; p=subprocess.Popen([sys.executable,"-c","import time; time.sleep(60)"]); print(p.pid,flush=True); time.sleep(60)'
        parent=subprocess.Popen([sys.executable,'-u','-c',code],stdout=subprocess.PIPE,text=True)
        child=int(parent.stdout.readline())
        try:
            terminate_process_tree(parent.pid)
            parent.wait(timeout=5)
            self.assertTrue(not psutil.pid_exists(child) or psutil.Process(child).status()==psutil.STATUS_ZOMBIE)
        finally:
            if parent.poll() is None: parent.kill()
            try: psutil.Process(child).kill()
            except psutil.NoSuchProcess: pass
