import json
import sys




def _extract_text(data):
    if not isinstance(data, dict):
        return ""
    for key in ("text", "content", "delta"):
        value = data.get(key)
        if isinstance(value, str) and value:
            return value
        if isinstance(value, dict):
            nested = _extract_text(value)
            if nested:
                return nested
    return ""


def parse_stream(json_line, stream_state):
    try:
        data = json.loads(json_line.strip())
    except json.JSONDecodeError:
        if json_line.strip():
            sys.stdout.write(json_line)
            sys.stdout.flush()
        return ""

    event_type = data.get("type", "")
    if event_type in {'error', 'turn.failed'}:
        error = data.get('error') or data.get('message') or 'Codex backend error'
        stream_state['backend_error'] = error if isinstance(error, str) else json.dumps(error)
        return ''
    if event_type == "thread.started":
        thread_id = data.get("thread_id")
        if thread_id:
            stream_state["session_id"] = thread_id
        return ""
    if event_type in {"item.started", "item.completed"}:
        item = data.get("item", {})
        if item.get("type") == "agent_message":
            text = item.get("text", "")
            if event_type == 'item.completed':
                stream_state['result_text'] = text
        elif item.get("type") in {"reasoning", "thinking"}:
            sys.stdout.write("\r[Codex thinking] ")
            sys.stdout.flush()
            return ""
        else:
            text = ''
    elif event_type in {"agent_message", "agent_message_delta", "message", "text"}:
        text = _extract_text(data)
    elif event_type in {"thinking", "turn.started", "turn.completed", "done", "tool_call", "error"}:
        text = ""
    else:
        text = _extract_text(data)

    if text:
        sys.stdout.write(text)
        sys.stdout.flush()
    return text


class CodexAgent:
    def run(self, work_dir=None, message='', system_prompt=None, session_id=None, add_dirs=None):
        from .conversation import run_conversation
        return run_conversation('codex', work_dir, message, system_prompt, session_id, add_dirs)
