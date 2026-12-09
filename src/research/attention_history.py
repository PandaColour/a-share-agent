"""Immutable topic summaries with their actual availability time."""
from datetime import datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from src.research.attention_metrics import ZONE, precise_stamp, stamp
from src.research.evidence_scope import evidence_available_at


def _normalize(name):
    return re.sub(r'\W+', '', str(name)).casefold()


def stable_topic_id(name, aliases, history):
    names = {_normalize(value) for value in [name, *aliases] if value}
    matches = {
        topic.get('topic_id')
        for entry in history for topic in entry.get('attention_topics', [])
        if names & {_normalize(value) for value in [topic.get('name', ''), *topic.get('aliases', [])]}
    }
    matches.discard(None)
    if len(matches) == 1:
        return next(iter(matches))
    return 'topic:' + hashlib.sha256(_normalize(name).encode()).hexdigest()[:16]


def _outcome(row):
    directory = row.get('research_artifacts')
    return Path(directory).resolve() / 'outcome.json' if directory else None


def _catalog_hash(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def _frozen_records(entry):
    outcome = _outcome(entry)
    if not outcome or entry.get('report_path') != str(outcome):
        raise ValueError('invalid topic history reference')
    if 'evidence_catalog_path' not in entry and 'evidence_catalog_sha256' not in entry:
        if not outcome.is_file():
            raise ValueError('missing legacy topic outcome')
        return []
    catalog = outcome.with_name('evidence_catalog.json')
    if entry.get('evidence_catalog_path') != str(catalog):
        raise ValueError('invalid frozen evidence reference')
    raw = catalog.read_bytes()
    if entry.get('evidence_catalog_sha256') != hashlib.sha256(raw).hexdigest():
        raise ValueError('frozen evidence has changed')
    records = json.loads(raw)
    if not isinstance(records, list):
        raise ValueError('invalid frozen evidence records')
    return records


def _topic_refs(value):
    for key, child in value.items():
        if key == 'evidence_id' or key.endswith('_evidence_id'):
            if isinstance(child, str):
                yield child
        elif key == 'evidence_ids' or key.endswith('_evidence_ids'):
            if isinstance(child, list):
                yield from (item for item in child if isinstance(item, str))
        elif isinstance(child, dict):
            yield from _topic_refs(child)
        elif isinstance(child, list):
            for item in child:
                if isinstance(item, dict):
                    yield from _topic_refs(item)


def _remap_refs(value, remap):
    if isinstance(value, list):
        return [_remap_refs(child, remap) for child in value]
    if not isinstance(value, dict):
        return value
    result = {}
    for key, child in value.items():
        if key == 'evidence_id' or key.endswith('_evidence_id'):
            if isinstance(child, str) and child in remap:
                result[key] = remap[child]
        elif key == 'evidence_ids' or key.endswith('_evidence_ids'):
            result[key] = list(dict.fromkeys(remap[item] for item in child
                                            if isinstance(item, str) and item in remap)) if isinstance(child, list) else []
        else:
            result[key] = _remap_refs(child, remap)
    return result


def _available_record(record, as_of):
    if not (record.get('source') or record.get('api') or record.get('url')):
        return False
    if not evidence_available_at(record, as_of.isoformat()):
        return False
    try:
        return all(precise_stamp(record[key]) <= as_of for key in ('observed_at', 'collected_at')
                   if record.get(key) is not None)
    except (ValueError, TypeError):
        return False


def _materialize(entry, as_of):
    topics = entry.get('attention_topics', [])
    needed = {key for topic in topics for key in _topic_refs(topic)}
    records = []
    remap = {}
    for record in _frozen_records(entry):
        if not isinstance(record, dict) or record.get('id') not in needed or not _available_record(record, as_of):
            continue
        original = record.get('original_evidence_id') or record['id']
        material = {key: value for key, value in record.items() if key not in {'historical', 'original_evidence_id'}}
        material['id'] = original
        serialized = json.dumps(material, sort_keys=True, ensure_ascii=False, allow_nan=False)
        history_id = 'history:' + hashlib.sha256(serialized.encode()).hexdigest()[:32]
        remap[record['id']] = history_id
        records.append(dict(record, id=history_id, historical=True, original_evidence_id=original))
    return dict(entry, attention_topics=_remap_refs(topics, remap), evidence_catalog=records)


def load_attention_history(root, cutoff):
    if root is None:
        return []
    end = stamp(cutoff)
    start = end - timedelta(days=7)
    result = []
    for offset in range(8):
        folder = Path(root) / 'attention' / (end - timedelta(days=offset)).date().isoformat()
        for path in sorted(folder.glob('*/topics.json')):
            try:
                entry = json.loads(path.read_text(encoding='utf-8'))
                as_of = stamp(entry['as_of'])
                generated = precise_stamp(entry['generated_at'])
                available = precise_stamp(entry['available_at'])
                if entry.get('data_identity') == 'real' and start <= as_of <= generated <= available <= end:
                    result.append((as_of, available, _materialize(entry, as_of)))
            except (AttributeError, OSError, ValueError, KeyError, TypeError):
                continue
    return [entry for _, _, entry in sorted(result, key=lambda item: item[:2])]


def save_attention_history(root, report, *, clock=None):
    if not report.get('ok') or report.get('report_version', 0) < 5 or report.get('data_identity') != 'real':
        return
    outcome = _outcome(report)
    if outcome is None or not outcome.is_file():
        return
    as_of = stamp(report['as_of'])
    generated = precise_stamp(clock() if clock is not None else datetime.now(ZONE))
    if generated < as_of:
        return
    key = str(report.get('task_id', report['as_of']))
    task = hashlib.sha256(key.encode()).hexdigest()[:20]
    folder = Path(root) / 'attention' / as_of.date().isoformat() / task
    folder.mkdir(parents=True, exist_ok=True)
    topic_fields = ('topic_id', 'name', 'aliases', 'summary', 'research_status', 'attention_change',
                    'evidence_ids', 'missing_information', 'bull_case', 'bear_case', 'neutral_case',
                    'catalysts', 'industry_themes')
    value = {'as_of': report['as_of'], 'data_identity': 'real', 'task_id': report.get('task_id'),
             'generated_at': generated.isoformat(), 'available_at': generated.isoformat(),
             'report_path': str(outcome), 'research_artifacts': str(outcome.parent),
             'attention_topics': [{key: topic[key] for key in topic_fields if key in topic}
                                  for topic in report.get('attention_topics', [])]}
    path = folder / 'topics.json'
    if path.exists():
        return
    catalog = outcome.with_name('evidence_catalog.json')
    if catalog.is_file():
        value.update(evidence_catalog_path=str(catalog), evidence_catalog_sha256=_catalog_hash(catalog))
    body = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)
    with NamedTemporaryFile(mode='w', dir=folder, encoding='utf-8', delete=False) as temp:
        temporary = Path(temp.name)
        try:
            temp.write(body)
        except BaseException:
            temporary.unlink(missing_ok=True)
            raise
    try:
        os.link(temporary, path)
    except FileExistsError:
        pass
    finally:
        temporary.unlink(missing_ok=True)
