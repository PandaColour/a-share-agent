import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from src.agents.runtime import AgentRuntime
from src.research.contracts.task import AgentTask


def event(backend, text, session, error=False):
    if backend == 'codex':
        return [{'type': 'thread.started', 'thread_id': session},
                {'type': 'error', 'message': 'provider failed'}] if error else [
                    {'type': 'thread.started', 'thread_id': session},
                    {'type': 'item.completed', 'item': {'type': 'agent_message', 'text': text}}]
    if backend == 'claude':
        return [{'type': 'result', 'session_id': session, 'result': text, 'is_error': error}]
    return [{'type': 'error' if error else 'final', 'sessionId': session, 'text': text,
             'error': 'provider failed' if error else None}]


def answer(status='success', **kwargs):
    return json.dumps(dict(status=status, task_id='task', snapshot_id='snap', as_of='2026-11-18',
                           payload={'summary': 'actual result'}, **kwargs))


def run_turns(tmp_path, backend, turns, *, retries=3, runtime=None, cancel_on=None):
    task = AgentTask(task_id='task', role='PRICE', as_of='2026-11-18', snapshot_id='snap',
                     output_dir=str(tmp_path), agent_type=backend, metadata={'max_retries': retries})
    runtime = runtime or AgentRuntime()
    calls = []
    def start(cmd, **options):
        index = len(calls)
        text, session, error = turns[index]
        calls.append((cmd, options))
        class Process:
            def terminate(self): pass
            def read_stdout_until_done(self, **kw):
                assert kw['timeout_seconds'] is None
                for item in event(backend, text, session, error):
                    kw['line_callback'](json.dumps(item))
                if cancel_on == index:
                    assert runtime.cancel(task.task_id)
                return SimpleNamespace(returncode=0, cancelled=False, timed_out=False,
                                       stdout_text='', error=None)
        return Process()
    with patch('src.agents.runtime.start_process', side_effect=start):
        result = runtime.execute(task, message='分析数据', add_dirs=['/tmp'])
    return result, calls


@pytest.mark.parametrize('backend', ['codex', 'claude', 'dsh'])
def test_empty_and_processing_resume_same_session(tmp_path, backend):
    result, calls = run_turns(tmp_path, backend, [('', 'original', False),
        (answer('processing'), 'original', False), ('说明\n```json\n'+answer()+'\n```\n完毕', 'original', False)])
    assert result.status.value == 'SUCCESS'
    assert result.payload['summary'] == 'actual result'
    assert all('original' in cmd for cmd, _ in calls[1:])
    assert all(Path(options['cwd']) == tmp_path for _, options in calls)
    assert json.loads((tmp_path/'session.json').read_text())['session_id'] == 'original'
    prompts = sorted((tmp_path/'turns').glob('*/prompt.md'))
    assert len(prompts) == 3
    for path in prompts:
        tail = path.read_text().split('## final_answner')[-1]
        assert 'status' in tail and '[ADDITIONAL DIRECTORIES]' not in tail


@pytest.mark.parametrize('backend', ['codex', 'claude', 'dsh'])
@pytest.mark.parametrize('bad,error', [('not json', False), (answer('error'), False),
    (answer('error', message='processing'), False), ('processing', True), ('API failed', True)])
def test_errors_create_new_session_and_replace_saved_id(tmp_path, backend, bad, error):
    result, calls = run_turns(tmp_path, backend, [(bad, 'old', error), (answer(), 'new', False)])
    assert result.status.value == 'SUCCESS'
    assert 'old' not in calls[1][0] and '--resume' not in calls[1][0] and 'resume' not in calls[1][0]
    assert result.session_id == 'new'
    assert json.loads((tmp_path/'session.json').read_text())['session_id'] == 'new'


def test_stale_result_file_cannot_override_empty_reply(tmp_path):
    (tmp_path/'result.json').write_text(answer())
    result, _ = run_turns(tmp_path, 'claude', [('', 's', False)], retries=0)
    assert result.status.value == 'FAILURE'


def test_processing_does_not_consume_error_budget_and_can_cancel(tmp_path):
    result, calls = run_turns(tmp_path, 'claude', [(answer('processing'), 's', False)]*3,
                             retries=0, cancel_on=2)
    assert result.status.value == 'CANCELLED'
    assert len(calls) == 3


def test_minimal_processing_reply_resumes_instead_of_starting_new_session(tmp_path):
    result, calls = run_turns(tmp_path, 'claude', [('{"status":"processing"}', 's', False),
                                                (answer(), 's', False)], retries=0)
    assert result.status.value == 'SUCCESS'
    assert '--resume' in calls[1][0] and 's' in calls[1][0]


def test_json_extraction_handles_braces_strings_and_ignores_prose():
    from src.agents.json_protocol import extract_json_object
    value = {'status': 'success', 'payload': {'text': 'quote " } {', 'nested': [{'x': 1}]}}
    assert extract_json_object('说明 {不是JSON}\n```json\n'+json.dumps(value)+'\n```\n说明') == value
    with pytest.raises(ValueError):
        extract_json_object('{"status":"success","payload":{"x":NaN}}')
    with pytest.raises(ValueError):
        extract_json_object('{"status":"success","payload":{"x":1e999}}')


def test_missing_session_does_not_silently_resume_an_unrelated_conversation(tmp_path):
    result, calls = run_turns(tmp_path, 'claude', [('', None, False), (answer(), 'fresh', False)])
    assert result.status.value == 'SUCCESS'
    assert '--resume' not in calls[1][0]


@pytest.mark.parametrize('backend', ['codex', 'claude', 'dsh'])
def test_success_identity_mismatch_starts_new_conversation(tmp_path, backend):
    bad = json.loads(answer())
    bad['payload']['task_id'] = 'different-task'
    result, calls = run_turns(tmp_path, backend, [(json.dumps(bad), 'wrong', False), (answer(), 'new', False)])
    assert result.status.value == 'SUCCESS'
    assert 'wrong' not in calls[1][0]


def test_editable_final_prompt_is_loaded_each_turn(tmp_path):
    from src.agents import prompts
    directory = tmp_path/'templates'
    directory.mkdir()
    (directory/'final_answner.md').write_text('## final_answner\ncustom status schema $identity')
    with patch.object(prompts, 'PROMPT_DIR', directory):
        result, _ = run_turns(tmp_path/'work', 'claude', [(answer(), 's', False)])
    assert result.status.value == 'SUCCESS'
    assert 'custom status schema' in (tmp_path/'work'/'prompt.md').read_text()


def test_public_agent_remembers_replacement_session_for_next_message(tmp_path):
    from src.agents.agent import Agent
    from src.agents._result import AgentRunResult
    agent = Agent('conversation', work_dir=str(tmp_path), agent_type='claude')
    replies = [AgentRunResult('{"status":"success","payload":{"text":"ok"}}', session, 0)
               for session in ('old', 'replacement', 'replacement')]
    with patch.object(agent.agent_impl, 'run', side_effect=replies) as run:
        for _ in range(3):
            assert agent.send_message('继续')['status'] == 'success'
    assert [call.kwargs['session_id'] for call in run.call_args_list] == [None, 'old', 'replacement']
    assert agent.session_id == 'replacement'
