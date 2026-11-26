"""User policy: research agents run until completion or manual cancellation."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch
import unittest
from src.research.contracts.task import AgentTask
from src.agents.runtime import AgentRuntime, RuntimeOptions
from src.agents.permissions import AgentPermissionConfig

class NoDeadlineTests(unittest.TestCase):

    def test_runtime_none_never_falls_back_to_configured_timeout(self):
        with TemporaryDirectory() as tmp:
            task = AgentTask(task_id='t', role='PRICE', as_of='2026-11-18', snapshot_id='s', output_dir=tmp, agent_type='claude', metadata={'max_retries': 0})

            class Proc:

                def read_stdout_until_done(self, **kw):
                    self.deadline = kw['timeout_seconds']
                    Path(tmp, 'result.json').write_text(json.dumps({'task_id': 't', 'as_of': '2026-11-18', 'snapshot_id': 's'}))
                    kw['line_callback'](json.dumps({'type':'result', 'session_id':'s', 'result':json.dumps({
                        'status':'success','task_id':'t','as_of':'2026-11-18','snapshot_id':'s','payload':{'ok':True}})}))
                    return SimpleNamespace(returncode=0, timed_out=False, cancelled=False, stdout_text='', error=None)
            proc = Proc()
            with patch('src.agents.runtime.start_process', return_value=proc):
                result = AgentRuntime(RuntimeOptions(permission_config=AgentPermissionConfig(default_timeout_seconds=1))).execute(task, message='research')
            self.assertEqual(result.status.value, 'SUCCESS')
            self.assertIsNone(proc.deadline)
            meta = json.loads(Path(tmp, 'meta.json').read_text())
            self.assertIsNone(meta['timeout_seconds'])

    def test_live_tasks_have_no_deadline_or_reasoning_override(self):
        from src.research.live_agents import LiveResearchAgents
        row = {'symbol': '000001.SZ', 'conclusion': 'range', 'direction': 'NEUTRAL', 'evidence_ids': ['bars:000001.SZ'], 'predicted_return_5d_pct': 1.0, 'forecast_range_5d_pct': [-2, 3], 'scenarios': {'bull': [1, 3], 'base': [-1, 1], 'bear': [-3, -1]}}
        row['prediction_reason'] = 'fixture reasoning'

        class Runtime:

            def execute(self, task, **kwargs):
                self.task = task
                return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'), payload={'stocks': [row]})
        with TemporaryDirectory() as tmp:
            for backend in ('codex', 'claude', 'dsh'):
                runtime = Runtime()
                agents = LiveResearchAgents(Path(tmp) / backend, backend=backend, runtime=runtime)
                agents.run_role('PRICE', context={'snapshot_id': 's', 'as_of': '2026-11-18', 'stocks': {}}, symbols=['000001.SZ'], evidence_ids={'000001.SZ': {'bars:000001.SZ'}})
                self.assertIsNone(runtime.task.timeout_seconds)
                self.assertNotIn('claude_effort', runtime.task.metadata)

    def test_research_settings_retire_legacy_deadlines(self):
        from src.research.config import merge_v2_defaults
        from src.research.orchestration.types import DEFAULT_TIMEOUT_SEC
        from src.research.cli_parser import parse_cli_argv
        self.assertIsNone(merge_v2_defaults({'timeout_seconds': 300})['timeout_seconds'])
        self.assertIsNone(DEFAULT_TIMEOUT_SEC)
        self.assertIsNone(AgentPermissionConfig().default_timeout_seconds)
        with self.assertRaises(SystemExit):
            parse_cli_argv(['--agent-timeout', '300'])

    def test_resume_ignores_persisted_node_deadline(self):
        import asyncio
        import time
        from src.research.orchestration import DurableOrchestrator, SqliteTaskStateStore
        from src.research.orchestration.state_store import NodeRecord, RunRecord
        from src.research.orchestration.types import NodeStatus, RunStatus, NodeExecutionResult

        class Runtime:

            async def execute(self, ctx):
                self.context = ctx
                await asyncio.sleep(0.02)
                return NodeExecutionResult(status=NodeStatus.SUCCESS)

            async def cancel(self, node_id):
                raise AssertionError('Legacy deadline must not cancel a research agent')
        with TemporaryDirectory() as tmp:
            store = SqliteTaskStateStore(Path(tmp) / 'state.sqlite')
            now = time.time()
            store.create_run(RunRecord(run_id='old', dag_id='old', snapshot_id='s', workspace_root=tmp, task_id='t', status=RunStatus.RUNNING, created_at=now, updated_at=now), [NodeRecord(run_id='old', node_id='PRICE', role='PRICE', depends_on=(), status=NodeStatus.READY, attempt=0, max_retries=0, timeout_sec=0.001, work_dir=tmp, idempotency_key='old:PRICE')])
            runtime = Runtime()
            result = asyncio.run(DurableOrchestrator(runtime, state_store=store).resume('old'))
            self.assertEqual(result.status, RunStatus.SUCCESS)
            self.assertIsNone(runtime.context.timeout_sec)
