import json
import sys




def _extract_text(data, seen=None):
    if seen is None:
        seen = set()
    if id(data) in seen:
        return ""
    seen.add(id(data))

    if isinstance(data, dict):
        parts = []
        text = data.get("text")
        if isinstance(text, str) and text.strip():
            parts.append(text)
        for key in ("delta", "content", "input", "message"):
            value = data.get(key)
            if isinstance(value, (dict, list)):
                parts.append(_extract_text(value, seen))
        result = data.get("result")
        if isinstance(result, str) and result.strip():
            parts.append(result)
        return "".join(parts)
    if isinstance(data, list):
        return "".join(_extract_text(item, seen) for item in data)
    return data if isinstance(data, str) and data.strip() else ""


def parse_stream(json_line, stream_state):
    try:
        data = json.loads(json_line.strip())
    except json.JSONDecodeError:
        if json_line.strip():
            sys.stdout.write(json_line)
            sys.stdout.flush()
        return ""

    session_id = data.get("session_id")
    if isinstance(session_id, str) and session_id:
        stream_state["session_id"] = session_id
    event_type = data.get("type", "")

    if event_type == "thinking":
        sys.stdout.write("\r[Claude thinking] ")
        sys.stdout.flush()
        return ""
    if event_type == "stream_event":
        return parse_stream(json.dumps(data.get("event") or data.get("content_block") or {}), stream_state)
    if event_type == "content_block_delta":
        delta = data.get("delta", {})
        text = delta.get("text") or delta.get("partial_json") or _extract_text(delta)
        if text:
            stream_state.setdefault("delta_parts", []).append(text)
    elif event_type == "content_block_start":
        block = data.get("content_block", {})
        if block.get("type") == "tool_use":
            sys.stdout.write(f"\n[Claude tool] {block.get('name', 'unknown')}")
            sys.stdout.flush()
        text = _extract_text(block)
    elif event_type == "assistant":
        text = _extract_text(data)
        if text:
            stream_state["assistant_text"] = text
    elif event_type == "result":
        text = _extract_text(data)
        stream_state["result_text"] = text
        if data.get("is_error") is True:
            stream_state["backend_error"] = text or "Claude backend returned result.is_error=true"
    elif event_type == "system":
        text = ""
    elif event_type in {"content_block_stop", "message_start", "message_delta", "message_stop", "user", "ping"}:
        text = ""
    else:
        text = _extract_text(data)

    # assistant 是完整的中间消息，result 是同一轮的最终汇总；两者不能
    # 都加入返回值，否则生成的文案会被拼接两遍。
    should_display = event_type not in {"assistant", "result"}
    if event_type == "result":
        should_display = not stream_state.get("delta_parts")
    if text and should_display:
        sys.stdout.write(text)
        sys.stdout.flush()
    return text if should_display else ""


class ClaudeAgent:
    def run(self, work_dir=None, message='', system_prompt=None, session_id=None, add_dirs=None):
        from .conversation import run_conversation
        return run_conversation('claude', work_dir, message, system_prompt, session_id, add_dirs)
