"""Auditable observations of public social lists, never reconstructed history.

List metrics describe platform attention only. They do not establish orders,
industry demand, a change from past attention, or factual truth of a title.
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import html
import json
import math
from pathlib import Path
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

import requests

SHANGHAI = ZoneInfo('Asia/Shanghai')
WEIBO_URL = 'https://weibo.com/ajax/side/hotSearch'
BILIBILI_URL = 'https://api.bilibili.com/x/web-interface/search/square'


def _datetime(value):
    stamp = datetime.fromisoformat(value) if isinstance(value, str) else value
    if not isinstance(stamp, datetime):
        raise ValueError('as_of must be an ISO datetime')
    return stamp.replace(tzinfo=SHANGHAI) if stamp.tzinfo is None else stamp.astimezone(SHANGHAI)


def _reject_synthetic(value):
    if isinstance(value, dict):
        if (value.get('data_identity', 'real') != 'real' or value.get('mock') is True or value.get('is_mock') is True
                or value.get('synthetic') is True):
            raise ValueError('non-real social payload rejected')
        for item in value.values():
            _reject_synthetic(item)
    elif isinstance(value, list):
        for item in value:
            _reject_synthetic(item)


def _metric(value):
    # Missing/invalid metrics stay absent, never filled with list position.
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (ValueError, TypeError):
        return None
    return number if math.isfinite(number) and number >= 0 else None


def _write(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')


class SocialAttentionProvider:
    def __init__(self, *, http_get=None, clock=None):
        self.http_get = http_get or requests.get
        self.clock = clock or (lambda: datetime.now(SHANGHAI))

    def collect(self, run_dir, *, as_of=None):
        """Return social_attention/attention_sources and retain response audit files.

        Omit as_of for a live collection, then freeze the host snapshot after this
        method returns. Explicit cutoffs exclude any subsequently observed list.
        No source in this collector supplies historical observation timestamps.
        """
        cutoff = _datetime(as_of) if as_of is not None else None
        run_dir = Path(run_dir).resolve()
        run_dir.mkdir(parents=True, exist_ok=True)
        entries, sources = [], []
        feeds = [('weibo_hot_search', WEIBO_URL, {}),
                 ('bilibili_hot_search', BILIBILI_URL, {'limit': 10})]
        for source, url, params in feeds:
            record = {'source': source, 'url': url, 'params': params, 'status': 'unavailable',
                      'accepted': 0, 'rejected_future': 0, 'rejected_invalid': 0,
                      'scope': 'current public social hot-search list; no historical comparison'}
            sources.append(record)
            try:
                response = self.http_get(url, params=params, timeout=(5, 15),
                                         headers={'User-Agent': 'Mozilla/5.0', 'Referer': url})
                observed = _datetime(self.clock())
                record.update(fetched_at=observed.isoformat(), observed_at=observed.isoformat(),
                              available_at=observed.isoformat(), http_status=getattr(response, 'status_code', None))
                try:
                    payload = response.json()
                except (ValueError, requests.exceptions.JSONDecodeError):
                    payload = {'response_text': response.text}
                path = run_dir / f'attention_{source}.json'
                _write(path, {key: record[key] for key in (
                    'source', 'url', 'params', 'fetched_at', 'observed_at', 'available_at', 'http_status')}
                    | {'payload': payload})
                record['raw_path'] = str(path)
                response.raise_for_status()
                rows = self._rows(payload, source)
                if cutoff is not None and observed > cutoff:
                    record.update(error_type='ObservedAfterCutoff', rejected_future=len(rows))
                    continue
                accepted = []
                for row in rows:
                    try:
                        accepted.append(self._entry(row, source, url, observed, path))
                    except (TypeError, ValueError, KeyError):
                        record['rejected_invalid'] += 1
                accepted = list({row['id']: row for row in accepted}.values())
                if accepted:
                    record.update(status='ok', accepted=len(accepted), data_identity='real')
                    entries.extend(accepted)
                else:
                    record['error_type'] = 'NoValidSocialAttention'
            except Exception as exc:
                # Exception text can echo credentials or arbitrary upstream HTML.
                record.update(error_type=type(exc).__name__)
            if 'fetched_at' not in record:
                record['fetched_at'] = _datetime(self.clock()).isoformat()
        _write(run_dir / 'attention_sources.json', sources)
        return {'social_attention': entries, 'attention_sources': sources}

    @staticmethod
    def _rows(payload, source):
        _reject_synthetic(payload)
        if source == 'weibo_hot_search':
            if payload.get('ok') != 1:
                raise ValueError('weibo source unavailable')
            rows = payload['data']['realtime']
        else:
            if payload.get('code') != 0:
                raise ValueError('bilibili source unavailable')
            rows = payload['data']['trending']['list']
        if not isinstance(rows, list):
            raise ValueError('invalid social list')
        return rows

    @staticmethod
    def _entry(row, source, source_url, observed, raw_path):
        if not isinstance(row, dict):
            raise ValueError('invalid social item')
        keyword = row.get('word') if source == 'weibo_hot_search' else row.get('keyword')
        if not isinstance(keyword, str) or not keyword.strip():
            raise ValueError('missing social topic')
        keyword = keyword.strip()
        title = row.get('show_name') or keyword
        if not isinstance(title, str) or not title.strip():
            raise ValueError('missing social title')
        metric = 'num' if source == 'weibo_hot_search' else 'heat_score'
        heat = _metric(row.get(metric))
        target = ('https://s.weibo.com/weibo?' + urlencode({'q': keyword})
                  if source == 'weibo_hot_search'
                  else 'https://search.bilibili.com/all?' + urlencode({'keyword': keyword}))
        identity = f'{source}:{keyword}:{observed.isoformat()}'
        return {'id': 'social:' + hashlib.sha256(identity.encode()).hexdigest()[:20],
                'data_identity': 'real', 'source': source, 'source_url': source_url,
                'url': target, 'title': html.unescape(title.strip()), 'keyword': keyword,
                'rank': _metric(row.get('rank')), 'heat': heat,
                'heat_metric': metric if heat is not None else None,
                'published_at': None, 'observed_at': observed.isoformat(),
                'available_at': observed.isoformat(), 'raw_path': str(raw_path),
                'limitations': '仅为采集时的平台注意力；无发布时间或可比历史，不代表订单、需求或热度上升。'}
