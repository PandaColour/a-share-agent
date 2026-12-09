"""Load editable prompt templates afresh for each invocation."""
import json
from pathlib import Path
from string import Template
from .payload_file import allows_payload_file

PROMPT_DIR = Path(__file__).resolve().parents[2] / 'config' / 'prompts' / 'agents'


def render_prompt(name, **values):
    return Template((PROMPT_DIR / f'{name}.md').read_text(encoding='utf-8')).substitute(values).strip()


def final_answer_prompt(task):
    identity = {'task_id': task.task_id, 'snapshot_id': task.snapshot_id, 'as_of': task.as_of}
    if task.stock_code:
        identity['stock_code'] = task.stock_code
    template = 'final_answner_file' if allows_payload_file(task) else 'final_answner'
    return render_prompt(template, identity=json.dumps(identity, ensure_ascii=False))
