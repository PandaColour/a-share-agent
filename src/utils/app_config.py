"""Editable application paths; independent of credentials and research settings."""
import json
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parents[2] / 'config.json'


def load_app_config():
    data = json.loads(CONFIG_PATH.read_text(encoding='utf-8'))
    if not isinstance(data, dict):
        raise ValueError('config.json 必须为 JSON 对象')
    directory = data.get('output_dir', 'outputs')
    retries = data.get('agent_max_retries', 3)
    workers = data.get('holding_max_workers', 5)
    if not isinstance(directory, str) or not directory.strip():
        raise ValueError('config.json output_dir 必须为非空路径')
    if type(retries) is not int or not 0 <= retries <= 20:
        raise ValueError('config.json agent_max_retries 必须为 0–20 的整数')
    if type(workers) is not int or not 1 <= workers <= 8:
        raise ValueError('config.json holding_max_workers 必须为 1–8 的整数')
    return dict(data, output_dir=directory, agent_max_retries=retries, holding_max_workers=workers)


def get_output_dir(override=None):
    if override is not None:
        return Path(override).expanduser().resolve()
    path = Path(load_app_config()['output_dir']).expanduser()
    return (path if path.is_absolute() else CONFIG_PATH.parent / path).resolve()
