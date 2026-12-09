import hashlib
import json

import pytest

from src.agents.prompts import final_answer_prompt
from src.agents.runtime import AgentRuntime
from src.research.contracts.task import AgentTask


IDENTITY = {'task_id': 'selection-hotspot', 'snapshot_id': 'snapshot', 'as_of': '2026-12-02'}
FILENAME = 'agent_payload.json'


def task_at(path, *, enabled=True):
    return AgentTask(**IDENTITY, role='HOTSPOT', output_dir=str(path),
                     metadata={'allow_payload_file': enabled})


def result_for(task, envelope, **changes):
    options = {'returncode': 0, 'cancelled': False, 'timed_out': False, 'outcome_error': None,
               'raw_text': json.dumps(envelope)}
    return AgentRuntime()._resolve_structured_result(task, **(options | changes))


def save_reply(path, payload):
    content = json.dumps(payload, ensure_ascii=False).encode()
    (path/FILENAME).write_bytes(content)
    return dict(IDENTITY, status='success', payload_file=FILENAME,
                payload_sha256=hashlib.sha256(content).hexdigest())


def test_large_file_result_uses_verified_payload_and_canonical_result(tmp_path):
    payload = dict(IDENTITY, summary='产业分析正文'*17_000)
    reply = save_reply(tmp_path, payload)
    task = task_at(tmp_path)
    status, error, returned, path = result_for(task, reply)
    assert status.value == 'SUCCESS' and error is None
    assert returned == payload
    assert path == str(tmp_path/'result.json')
    assert json.loads((tmp_path/'result.json').read_text()) == payload
    assert 'payload_file' in final_answer_prompt(task)
    assert 'payload_file' not in final_answer_prompt(task_at(tmp_path, enabled=False))


def test_runtime_publishes_file_payload_with_host_evidence(tmp_path, monkeypatch):
    from types import SimpleNamespace

    task = task_at(tmp_path)
    payload = dict(IDENTITY, summary='完整产业分析', supplemental_evidence=[{'id': 'fake'}])

    def start(*args, **kwargs):
        class Process:
            def read_stdout_until_done(self, **options):
                reply = save_reply(tmp_path, payload)
                options['line_callback'](json.dumps({'type': 'final', 'sessionId': 'file-smoke',
                                                     'text': json.dumps(reply)}))
                return SimpleNamespace(returncode=0, cancelled=False, timed_out=False,
                                       stdout_text='', error=None)
        return Process()

    monkeypatch.setattr('src.agents.runtime.start_process', start)
    from dataclasses import replace
    result = AgentRuntime().execute(replace(task, agent_type='dsh'), message='分析产业资料')
    assert result.status.value == 'SUCCESS'
    assert result.payload['summary'] == payload['summary']
    assert result.payload['supplemental_evidence'] == []
    assert json.loads((tmp_path/'result.json').read_text()) == result.payload


@pytest.mark.parametrize('invalid', ['hash', 'outside', 'symlink', 'hardlink', 'identity', 'missing_identity',
                                     'not_opted_in', 'inline_also', 'missing_hash', 'empty', 'not_json',
                                     'nonfinite', 'unpaired_surrogate', 'oversized'])
def test_unsafe_or_ambiguous_file_results_are_rejected(tmp_path, invalid):
    work = tmp_path/'task'
    work.mkdir()
    payload = dict(IDENTITY, summary='正文')
    reply = save_reply(work, payload)
    if invalid == 'hash':
        reply['payload_sha256'] = 'a'*64
    elif invalid == 'outside':
        reply['payload_file'] = '../outside.json'
    elif invalid in {'symlink', 'hardlink'}:
        outside = tmp_path/'outside.json'
        (work/FILENAME).rename(outside)
        if invalid == 'symlink':
            (work/FILENAME).symlink_to(outside)
        else:
            (work/FILENAME).hardlink_to(outside)
    elif invalid == 'identity':
        reply = save_reply(work, dict(payload, task_id='different'))
    elif invalid == 'missing_identity':
        reply = save_reply(work, {'summary': '正文'})
    elif invalid == 'inline_also':
        reply['payload'] = payload
    elif invalid == 'missing_hash':
        del reply['payload_sha256']
    elif invalid == 'empty':
        reply = save_reply(work, {})
    elif invalid == 'nonfinite':
        reply = save_reply(work, dict(payload, value=float('inf')))
    elif invalid == 'unpaired_surrogate':
        reply = save_reply(work, dict(payload, value=r'\ud800'))
        content = (work/FILENAME).read_bytes().replace(br'\\ud800', br'\ud800')
        (work/FILENAME).write_bytes(content)
        reply['payload_sha256'] = hashlib.sha256(content).hexdigest()
    elif invalid == 'oversized':
        from src.agents.payload_file import MAX_PAYLOAD_BYTES
        with (work/FILENAME).open('r+b') as stream:
            stream.truncate(MAX_PAYLOAD_BYTES + 1)
    elif invalid == 'not_json':
        content = (work/FILENAME).read_bytes() + b' extra'
        (work/FILENAME).write_bytes(content)
        reply['payload_sha256'] = hashlib.sha256(content).hexdigest()
    status, _, result, path = result_for(task_at(work, enabled=invalid != 'not_opted_in'), reply)
    assert status.value == 'FAILURE' and result is None and path is None
    assert not (work/'result.json').exists()


@pytest.mark.parametrize('failure', ['backend', 'nonzero', 'error', 'empty'])
def test_staged_file_does_not_override_terminal_failure(tmp_path, failure):
    reply = save_reply(tmp_path, dict(IDENTITY, summary='真实结果'))
    overrides = {'backend': {'backend_error': 'provider error'}, 'nonzero': {'returncode': 1},
                 'empty': {'raw_text': ''}, 'error': {}}[failure]
    if failure == 'error':
        reply.update(status='error', message='agent error')
    status, _, payload, path = result_for(task_at(tmp_path), reply, **overrides)
    assert status.value == 'FAILURE' and payload is None and path is None
    assert not (tmp_path/'result.json').exists()


def test_file_can_contain_one_complete_success_envelope(tmp_path):
    body = {'reviews': [{'symbol': '000001.SZ', 'verdict': 'APPROVE'}]}
    reply = save_reply(tmp_path, dict(IDENTITY, status='success', payload=body))
    status, error, result, _ = result_for(task_at(tmp_path), reply)
    assert status.value == 'SUCCESS' and error is None
    assert result == IDENTITY | body
    assert json.loads((tmp_path/'result.json').read_text()) == result


@pytest.mark.parametrize('change', [
    {'status': 'processing'}, {'status': 'error'}, {'status': 'unknown'}, {'payload': {}},
    {'payload': []}, {'task_id': 'wrong-task'},
    {'payload': {'reviews': [], 'snapshot_id': 'wrong-snapshot'}},
    {'payload_file': FILENAME}, {'payload_sha256': 'f' * 64},
    {'payload': {'payload_file': FILENAME}}, {'payload': {'payload_sha256': 'f' * 64}},
    {'payload': {'status': 'success', 'payload': {'reviews': []}}},
    {'payload': {'status': 'processing', 'reviews': []}}, {'stock_code': '000001.SZ'},
])
def test_file_envelope_rejects_nested_references_status_and_identity_conflicts(tmp_path, change):
    wrapped = dict(IDENTITY, status='success', payload={'reviews': []})
    reply = save_reply(tmp_path, wrapped | change)
    status, _, result, path = result_for(task_at(tmp_path), reply)
    assert status.value == 'FAILURE' and result is None and path is None
    assert not (tmp_path/'result.json').exists()
