"""Workspace-side data request: standard library only, no credentials or network."""
import argparse
import json
from pathlib import Path
import sys
import time
from uuid import uuid4


def main():
    parser = argparse.ArgumentParser(description='向当前任务宿主请求真实 Tushare 数据')
    parser.add_argument('--api', required=True)
    parser.add_argument('--params', default='{}')
    parser.add_argument('--fields', default='')
    args = parser.parse_args()
    root = Path.cwd()/'.data_requests'
    state = root/'service.json'
    if not state.is_file() or not json.loads(state.read_text()).get('running'):
        print(json.dumps({'ok':False, 'error':'data service is not running'}, ensure_ascii=False))
        return 1
    request_id = uuid4().hex
    path = root/'requests'/f'{request_id}.json'
    response = root/'responses'/path.name
    try:
        params = json.loads(args.params)
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps({'api':args.api,'params':params,'fields':args.fields}), encoding='utf-8')
        temporary.replace(path)
        # This bounds a data request, not the Agent execution or conversation.
        deadline = time.monotonic()+120
        while not response.is_file():
            if time.monotonic() >= deadline:
                raise RuntimeError('data request did not finish; inspect .data_requests')
            if not json.loads(state.read_text()).get('running'):
                raise RuntimeError('data service stopped')
            time.sleep(.1)
        result = json.loads(response.read_text(encoding='utf-8'))
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return 0 if result.get('ok') else 1
    except (ValueError, OSError, RuntimeError) as exc:
        print(json.dumps({'ok':False,'error':str(exc)}, ensure_ascii=False))
        return 1


if __name__ == '__main__':
    sys.exit(main())
