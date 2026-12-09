"""Keep dynamic context complete on disk and bounded when read by an agent."""
import json
from hashlib import sha256

from src.utils.hold_stock_io import atomic_write_text


def _encode(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False)


_DISCOVERY_FIELDS = (
    'id', 'kind', 'title', 'name', 'source', 'symbol', 'api', 'published_at', 'available_at', 'observed_at',
    'time_precision', 'session_date', 'author', 'issuer', 'stage', 'policy_stage', 'region',
    'historical', 'original_evidence_id', 'duplicate_of', 'event_cluster_id',
)


class _TreeWriter:
    """Replace oversized children with explicit references, never truncation."""
    def __init__(self, root, limit):
        self.root = root
        self.limit = max(256, limit)
        self.files = []

    def write(self, value, location):
        if isinstance(value, tuple):
            value = list(value)
        raw = _encode(value)
        if len(raw.encode()) > self.limit:
            if isinstance(value, dict):
                value = dict(value)
                for key in sorted(value, key=lambda key: len(_encode(value[key]).encode()), reverse=True):
                    value[key] = self.write(value[key], location + '/' + str(key))
                    if len(_encode(value).encode()) <= self.limit:
                        break
            elif isinstance(value, list):
                if len(value) == 1:
                    value = [self.write(value[0], location + '/0')]
                else:
                    middle = len(value) // 2
                    value = {'join': 'array', 'parts': [self.write(value[:middle], location + '/left'),
                                                       self.write(value[middle:], location + '/right')]}
            elif isinstance(value, str):
                # JSON escaping can multiply byte size, so bound the serialized part.
                parts, current, size = [], [], 0
                for char in value:
                    cost = len(_encode(char).encode()) - 2
                    if current and size + cost > self.limit // 2:
                        parts.append(''.join(current)); current, size = [], 0
                    current.append(char); size += cost
                if current:
                    parts.append(''.join(current))
                value = {'text_parts': self.write(parts, location + '/text-parts'),
                         'instruction': '按序拼接为完整原文，不得只读第一段'}
            raw = _encode(value)
            # Wide containers can still exceed the bound after child references.
            if len(raw.encode()) > self.limit:
                if isinstance(value, dict):
                    entries = list(value.items()); kind = 'object'
                else:
                    entries = value; kind = 'array'
                middle = max(1, len(entries) // 2)
                value = {'join': kind, 'parts': [self.write(entries[:middle], location + '/left'),
                                               self.write(entries[middle:], location + '/right')]}
                raw = _encode(value)
        relative = f'inputs/parts/{len(self.files):05d}.json'
        atomic_write_text(self.root / relative, raw)
        record = {'path': relative, 'location': location, 'bytes': len(raw.encode()),
                  'sha256': sha256(raw.encode()).hexdigest()}
        self.files.append(record)
        return {'$ref': relative}


def _discovery_index(writer, records):
    """Index every record while keeping original records in on-demand groups."""
    index = []
    group = []
    group_number = 0
    size = 2  # JSON array brackets.

    def flush():
        nonlocal group_number, size
        path = writer.write(group, f'evidence-body/{group_number}')['$ref']
        for position, record in enumerate(group):
            entry = {key: record[key] for key in _DISCOVERY_FIELDS if key in record and record[key] is not None}
            summary = record.get('summary')
            if isinstance(summary, str) and summary.strip():
                entry['summary_excerpt'] = summary.strip()[:160]
            index.append(dict(entry, body_path=path, body_item=position))
        group.clear()
        group_number += 1
        size = 2

    for record in records:
        record_size = len(_encode(record).encode())
        if group and size + 1 + record_size > writer.limit:
            flush()
        size += bool(group) + record_size
        group.append(record)
    if group:
        flush()
    return index


def write_input_package(task_dir, context, catalog, *, batch_chars=30000, role="HOTSPOT"):
    """Full originals plus a recursive read plan; bounds measure UTF-8 bytes."""
    atomic_write_text(task_dir / 'inputs/context_full.json', _encode(context))
    writer = _TreeWriter(task_dir, batch_chars)
    # Omit only duplicate evidence arrays from the navigable context; the frozen
    # catalog and original context preserve them verbatim, including all history.
    evidence_keys = {'news', 'social_attention', 'commentary', 'policies', 'overseas_market',
                     'historical_evidence', 'evidence_index'}
    navigable = {key: value for key, value in context.items() if key not in evidence_keys}
    roots = {key: writer.write(value, 'context/' + key) for key, value in navigable.items()}
    stage_catalog = catalog
    if role != 'HOTSPOT':
        from src.research.selection_evidence import referenced_evidence_ids
        references = referenced_evidence_ids(navigable, catalog)
        stage_catalog = {key: record for key, record in catalog.items() if key in references}
    discovery = role == 'HOTSPOT'
    evidence = _discovery_index(writer, stage_catalog.values()) if discovery else list(stage_catalog.values())
    plan = ('沿$ref阅读完整资料索引，按主题、异议、低频政策和历史线索读取所需原文。'
            'body_path指向原文组，沿组内$ref还原后按零起始下标body_item读取。'
            'summary_excerpt只是索引摘要，事实主张要查证全文。' if discovery else
            '沿$ref阅读本角色所引用的完整证据。')
    index = writer.write(evidence, 'evidence-index' if discovery else 'evidence')
    context_index = {'fields': roots, 'evidence_index': index,
                     'full_original': 'inputs/context_full.json'}
    atomic_write_text(task_dir / 'inputs/context.json', _encode(context_index))
    manifest = {'context_path': 'inputs/context.json', 'evidence_index': index,
                'original_context_path': 'inputs/context_full.json',
                'base_data_path': 'inputs/base_data.json',
                'evidence_catalog_path': 'inputs/evidence_catalog.json',
                'context_keys': list(context), 'evidence_count': len(stage_catalog),
                'full_evidence_count': len(catalog), 'role': role,
                'scope': 'HOTSPOT审阅全部索引并定向读原文；后续角色阅读全文覆盖上游及历史所引用的证据。',
                'part_count': len(writer.files),
                'audit_path': 'inputs/package_audit.json',
                'reading_rule': plan + '读取全部上下文字段与分片。原文和历史完整保留。'}
    atomic_write_text(task_dir / 'inputs/package_audit.json',
                      json.dumps({'files': writer.files}, ensure_ascii=False, indent=2))
    atomic_write_text(task_dir / 'inputs/manifest.json',
                      json.dumps(manifest, ensure_ascii=False, indent=2))
    return {'input_manifest': 'inputs/manifest.json', 'context_path': 'inputs/context.json',
            'research_timing': context['research_timing'], 'evidence_count': len(stage_catalog),
            'full_evidence_count': len(catalog), 'role': role,
            'part_count': len(writer.files),
            'instruction': plan + '读取全部上下文字段，text_parts按序拼接，join按object或array合并。'}
