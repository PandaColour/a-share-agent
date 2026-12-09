"""Load an explicitly acknowledged file result from the task workspace."""
import hashlib
import os
import re
import stat

from .json_protocol import strict_json_decoder

PAYLOAD_FILENAME = 'agent_payload.json'
MAX_PAYLOAD_BYTES = 16 * 1024 * 1024
_FILE_REFERENCE_FIELDS = {'payload_file', 'payload_sha256'}
_TASK_IDENTITY_FIELDS = ('task_id', 'snapshot_id', 'as_of')


def allows_payload_file(task):
    return (task.metadata or {}).get('allow_payload_file') is True


def _unwrap_file_payload(document, receipt):
    if _FILE_REFERENCE_FIELDS.intersection(document):
        raise ValueError('payload_file cannot contain a file reference')
    status = document.get('status')
    if isinstance(status, str) and status.lower() in {'processing', 'error'}:
        raise ValueError('payload_file can only contain a completed result')
    if 'status' not in document or 'payload' not in document:
        return document
    if not isinstance(status, str) or status.lower() != 'success':
        raise ValueError('payload_file envelope must have success status')
    payload = document['payload']
    if not isinstance(payload, dict) or not payload:
        raise ValueError('success payload must be a non-empty object')
    if _FILE_REFERENCE_FIELDS.intersection(payload) or 'payload' in payload:
        raise ValueError('payload_file envelope cannot contain a nested result or file reference')
    if isinstance(payload.get('status'), str) and payload['status'].lower() in {'processing', 'error'}:
        raise ValueError('payload_file can only contain a completed result')
    identity_fields = _TASK_IDENTITY_FIELDS
    if 'stock_code' in receipt or 'stock_code' in document or 'stock_code' in payload:
        identity_fields += ('stock_code',)
    identity = {}
    for field in identity_fields:
        if field not in receipt or field not in document or document[field] != receipt[field]:
            raise ValueError(f'payload_file envelope {field} does not match the receipt')
        if field in payload and payload[field] != document[field]:
            raise ValueError(f'payload_file payload {field} does not match the envelope')
        identity[field] = document[field]
    return {**payload, **identity}


def read_payload_file(output_dir, envelope):
    if 'payload' in envelope:
        raise ValueError('inline payload and payload_file are mutually exclusive')
    if envelope.get('payload_file') != PAYLOAD_FILENAME:
        raise ValueError(f'payload_file must be {PAYLOAD_FILENAME}')
    expected = envelope.get('payload_sha256')
    if not isinstance(expected, str) or re.fullmatch(r'[a-f0-9]{64}', expected) is None:
        raise ValueError('payload_sha256 must be a lowercase SHA-256 digest')

    path = output_dir / PAYLOAD_FILENAME
    flags = os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0) | getattr(os, 'O_BINARY', 0)
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise ValueError('payload_file must be a regular task-local file')
        with os.fdopen(os.open(path, flags), 'rb') as stream:
            opened = os.fstat(stream.fileno())
            if not os.path.samestat(info, opened) or not stat.S_ISREG(opened.st_mode) or opened.st_nlink != 1:
                raise ValueError('payload_file changed or is not a regular task-local file')
            if not 0 < opened.st_size <= MAX_PAYLOAD_BYTES:
                raise ValueError('payload_file size exceeds the allowed range')
            raw = stream.read(MAX_PAYLOAD_BYTES + 1)
    except OSError as exc:
        raise ValueError('unable to read the task-local payload_file') from exc
    if len(raw) > MAX_PAYLOAD_BYTES:
        raise ValueError('payload_file size exceeds the allowed range')
    if hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError('payload_sha256 does not match the file')
    try:
        payload = strict_json_decoder().decode(raw.decode('utf-8-sig').strip())
    except (ValueError, RecursionError) as exc:
        raise ValueError('payload_file must contain exactly one valid UTF-8 JSON object') from exc
    if not isinstance(payload, dict) or not payload:
        raise ValueError('success payload must be a non-empty object')
    return _unwrap_file_payload(payload, envelope)
