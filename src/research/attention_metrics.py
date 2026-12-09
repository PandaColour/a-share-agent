"""Deterministic within-source attention comparisons over observed commentary."""
from collections import defaultdict
from datetime import datetime, timedelta
import re
from unicodedata import normalize
from urllib.parse import urldefrag
from zoneinfo import ZoneInfo

RULE_VERSION = 'attention-v2'
ZONE = ZoneInfo('Asia/Shanghai')


def stamp(value):
    dt = datetime.fromisoformat(value) if isinstance(value, str) else value
    return dt.replace(tzinfo=ZONE) if dt.tzinfo is None else dt.astimezone(ZONE)


def precise_stamp(value):
    """Accept only explicitly zoned instants for observation and generation."""
    dt = datetime.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(dt, datetime) or dt.utcoffset() is None:
        raise ValueError('missing or imprecise timestamp')
    return dt.astimezone(ZONE)


def _eligible_posts(records, start, end):
    per_source = defaultdict(list)
    for row in records:
        if (row.get('kind') != 'commentary' or row.get('data_identity') != 'real'
                or row.get('time_precision') in {'date', 'day', 'unknown'} or not row.get('id')
                or row.get('window_eligible') is False):
            continue
        try:
            if len(str(row['published_at'])) <= 10:
                continue
            published = stamp(row['published_at'])
            observed = precise_stamp(row['observed_at'])
            available = precise_stamp(row['available_at'])
        except (AttributeError, KeyError, TypeError, ValueError):
            continue
        if start < published <= min(observed, available) <= max(observed, available) <= end:
            per_source[row.get('source', 'unknown')].append((published, row))
    return per_source


def _normalize(value):
    return re.sub(r'\W+', '', normalize('NFKC', str(value))).casefold()


def _post_keys(row):
    content = _normalize(row.get('content') or row.get('title') or '')
    url = row.get('url') or row.get('source_url')
    keys = [('id', row['id'])]
    if row.get('duplicate_of'):
        keys.append(('id', row['duplicate_of']))
    if row.get('source_item_id'):
        keys.append(('item', str(row['source_item_id'])))
    if url:
        keys.append(('url', urldefrag(str(url)).url))
    if content:
        keys.append(('content', content))
    if row.get('content_hash'):
        keys.append(('hash', str(row['content_hash'])))
    return keys


def _unique_posts(posts, members, middle):
    parents = list(range(len(posts)))
    keys = {}

    def root(index):
        while index != parents[index]:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    for index, (_, row) in enumerate(posts):
        for key in _post_keys(row):
            other = keys.setdefault(key, index)
            parents[root(other)] = root(index)

    components = defaultdict(list)
    for index, post in enumerate(posts):
        components[root(index)].append(post)

    windows = [[], []]
    for copies in components.values():
        ordered = sorted(copies, key=lambda post: (post[0], str(post[1]['id'])))
        first_seen = ordered[0][0]
        original = next((row for _, row in ordered if not row.get('duplicate_of')), ordered[0][1])
        author = _normalize(original.get('author') or '')
        belongs = any(row['id'] in members for _, row in copies)
        windows[0 if first_seen > middle else 1].append((author, belongs))
    return windows


def _count(window):
    topic = [author for author, belongs in window if belongs]
    authors = {author for author in topic if author}
    topic_views = len(authors) + topic.count('')
    all_authors = {author for author, _ in window if author}
    total_views = len(all_authors) + sum(not author for author, _ in window)
    return {'total_unique_posts': len(window), 'topic_unique_posts': len(topic),
            'total_independent_views': total_views, 'topic_independent_views': topic_views,
            'identified_authors': len(authors), 'share': topic_views / total_views if total_views else None}


def _status(current, previous, manifest, start, end, calendar_comparable):
    if not calendar_comparable or manifest.get('coverage_status') != 'COMPLETE':
        return 'NOT_COMPARABLE'
    try:
        if stamp(manifest['window_start']) > start or stamp(manifest['window_end']) < end:
            return 'NOT_COMPARABLE'
    except (AttributeError, KeyError, TypeError, ValueError):
        return 'NOT_COMPARABLE'
    if min(current['total_independent_views'], previous['total_independent_views']) < 20:
        return 'NOT_COMPARABLE'
    if current['identified_authors'] < 3:
        return 'NOT_COMPARABLE'
    if previous['topic_unique_posts'] == 0:
        return 'NEW_IN_SAMPLE'
    a, b = current['share'], previous['share']
    if a - b >= .02 and a >= b * 1.5 and current['identified_authors'] > previous['identified_authors']:
        return 'RISING'
    if b - a >= .02 and a <= b / 1.5 and current['identified_authors'] < previous['identified_authors']:
        return 'FALLING'
    return 'STABLE'


def compare_attention(member_ids, records, sources, cutoff, *, calendar_comparable=True):
    end = stamp(cutoff)
    middle, start = end - timedelta(hours=24), end - timedelta(hours=48)
    members = set(member_ids)
    manifests = {row['source']: row for row in sources if row.get('source') and 'coverage_status' in row}
    # This guard also applies to standalone use without an exchange manifest.
    calendar_comparable &= ((end - timedelta(hours=12)).weekday() < 5) == (
        (end - timedelta(hours=36)).weekday() < 5)
    stats = []
    for source, posts in sorted(_eligible_posts(records, start, end).items()):
        current, previous = map(_count, _unique_posts(posts, members, middle))
        manifest = manifests.get(source, {})
        status = _status(current, previous, manifest, start, end, calendar_comparable)
        stats.append({'source': source, 'status': status, 'current': current, 'previous': previous,
                      'coverage_status': manifest.get('coverage_status', 'UNKNOWN'),
                      'reason': '覆盖、样本、作者或交易日条件不足' if status == 'NOT_COMPARABLE' else '同来源完整窗口比较'})
    directions = {row['status'] for row in stats if row['status'] != 'NOT_COMPARABLE'}
    status = next(iter(directions)) if len(directions) == 1 else ('SOURCE_DIVERGENCE' if directions else 'NOT_COMPARABLE')
    return {'status': status, 'sources': stats, 'rule_version': RULE_VERSION, 'cutoff': end.isoformat(),
            'scope': '平台公开评论样本；不代表全市场共识', 'current_window': [middle.isoformat(), end.isoformat()],
            'previous_window': [start.isoformat(), middle.isoformat()]}
