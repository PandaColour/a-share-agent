"""The public agent adapters use the same JSON/session runtime as research."""
import json
from datetime import datetime
from uuid import uuid4

from ._result import AgentRunResult
from src.utils.app_config import get_output_dir


def run_conversation(backend, work_dir, message, system_prompt=None, session_id=None, add_dirs=None):
    from .runtime import AgentRuntime
    from src.research.contracts.task import AgentTask
    task = AgentTask(task_id=f'{backend}-{uuid4().hex[:12]}', role='RESEARCH',
                     as_of=datetime.now().date().isoformat(), snapshot_id='conversation',
                     output_dir=str(get_output_dir(work_dir)), agent_type=backend)
    result = AgentRuntime().execute(task, message=message, system_prompt=system_prompt,
                                   session_id=session_id, add_dirs=add_dirs)
    success = result.status.value == 'SUCCESS'
    return AgentRunResult(json.dumps({'status':'success','payload':result.payload}, ensure_ascii=False) if success else result.raw_text or '',
                          result.session_id, 0 if success else result.returncode or -1, result.error_message)
