"""DSH headless adapter, based on the supplied agent.zip and installed CLI help.

The installed harness emits --json run events (older starter used
--output-format json). Research uses the existing controlled AgentRuntime process
runner, not the reference adapter's unrestricted subprocess environment.
"""
import json


def parse_stream(line, state):
    try:
        data = json.loads(line)
    except (ValueError, TypeError):
        return ''
    if not isinstance(data, dict):
        return ''
    payload = data.get('data') if isinstance(data.get('data'), dict) else data
    session = data.get('sessionId') or payload.get('sessionId') or payload.get('session_id')
    if session:
        state['session_id'] = session
    if data.get('type') in {'error', 'run.failed'} or data.get('is_error') is True:
        error = data.get('error') or payload.get('error') or data.get('message') or 'DSH backend error'
        state['backend_error'] = error if isinstance(error, str) else json.dumps(error)
        return ''
    text = data.get('finalResponse') or payload.get('finalResponse')
    if data.get('type') == 'final':
        text = data.get('text', '')
    if isinstance(text, str):
        state['result_text'] = text
        return text
    return ''


class DshAgent:
    def run(self, work_dir=None, message='', system_prompt=None, session_id=None, add_dirs=None):
        from .conversation import run_conversation
        return run_conversation('dsh', work_dir, message, system_prompt, session_id, add_dirs)
