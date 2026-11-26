"""Claude stream-reported API failures must survive process/result handling."""
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from src.agents.claude import parse_stream
from src.agents.runtime import AgentRuntime
from src.research.contracts.constants import AgentResultStatus
from src.research.contracts.task import AgentTask


API_ERROR = "API Error: The operation timed out."
ERROR_EVENT = {"type": "result", "subtype": "success", "is_error": True, "result": API_ERROR}


class ClaudeBackendErrorTests(unittest.TestCase):
    def execute(self, returncode, *, cancelled=False, event=None):
        with TemporaryDirectory() as tmp:
            task = AgentTask(task_id="claude-task", role="EVENT", as_of="2026-11-18", snapshot_id="snapshot",
                             output_dir=tmp, agent_type="claude", metadata={"max_retries": 0})

            class Process:
                def read_stdout_until_done(self, *, line_callback, **kwargs):
                    self.timeout = kwargs["timeout_seconds"]
                    Path(tmp, "result.json").write_text(json.dumps({"task_id": task.task_id,
                        "snapshot_id": task.snapshot_id, "as_of": task.as_of, "summary": "valid prior artifact"}))
                    line_callback(json.dumps(event or ERROR_EVENT) + "\n")
                    return SimpleNamespace(returncode=returncode, timed_out=False, cancelled=cancelled,
                                           stdout_text="", error="process cancelled" if cancelled else
                                           (f"process exited with code {returncode}" if returncode else None))

            process = Process()
            with patch("src.agents.runtime.start_process", return_value=process), redirect_stdout(io.StringIO()):
                result = AgentRuntime().execute(task, message="research")
            meta = json.loads(Path(tmp, "meta.json").read_text())
            self.assertIsNone(process.timeout)
            return result, meta

    def test_parser_records_explicit_backend_error_despite_success_subtype(self):
        state = {}
        with redirect_stdout(io.StringIO()):
            parse_stream(json.dumps(ERROR_EVENT), state)
        self.assertEqual(state.get("backend_error"), API_ERROR)

    def test_exit_one_preserves_api_error_and_is_not_local_timeout(self):
        result, meta = self.execute(1)
        self.assertEqual(result.status, AgentResultStatus.FAILURE)
        self.assertEqual(result.error_message, 'backend_error: '+API_ERROR)
        self.assertEqual(meta["last_error"], 'backend_error: '+API_ERROR)
        self.assertEqual(meta["status"], "FAILURE")
        self.assertIsNone(meta["timeout_seconds"])

    def test_exit_zero_and_valid_artifact_cannot_override_stream_error(self):
        result, _ = self.execute(0)
        self.assertEqual(result.status, AgentResultStatus.FAILURE)
        self.assertEqual(result.error_message, 'backend_error: '+API_ERROR)
        self.assertIsNone(result.payload)

    def test_manual_cancellation_has_priority_over_backend_error(self):
        result, meta = self.execute(-15, cancelled=True)
        self.assertEqual(result.status, AgentResultStatus.CANCELLED)
        self.assertEqual(result.error_message, "process cancelled")
        self.assertEqual(meta["status"], "CANCELLED")

    def test_successful_result_text_mentioning_error_is_not_failure(self):
        text = json.dumps({'status':'success','task_id':'claude-task', 'snapshot_id':'snapshot',
                           'as_of':'2026-11-18','payload':{'summary':API_ERROR}})
        result, _ = self.execute(0, event=dict(ERROR_EVENT, is_error=False, result=text))
        self.assertEqual(result.status, AgentResultStatus.SUCCESS)


if __name__ == "__main__":
    unittest.main()
