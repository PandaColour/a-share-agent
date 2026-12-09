"""Independent public news/social collectors; publish only completed snapshots."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import hashlib
import re
from uuid import uuid4

import requests

from src.research.market_news import MarketNewsProvider
from src.research.social_attention import SocialAttentionProvider
from src.research.holding_inputs import parse_social_posts
from src.research.intraday_state import local_time, write_json


def deduplicate(rows):
    result = {}
    for row in rows:
        # Exact normalized story duplicates only; don't merge vaguely similar claims.
        text = str(row.get('content') or row.get('title') or row.get('id'))
        key = hashlib.sha256(re.sub(r'\W+', '', text).encode()).hexdigest()
        if key not in result:
            result[key] = dict(row, duplicate_sources=[])
        else:
            result[key]['duplicate_sources'].append({k: row.get(k) for k in ('id', 'source', 'url')})
    return list(result.values())


def social_changes(rows, previous):
    old = {(r.get('source'), r.get('keyword')): r for r in previous if r.get('keyword')}
    comparisons = []
    for row in rows:
        before = old.get((row.get('source'), row.get('keyword')))
        if not before:
            continue
        item = {'id': row['id'], 'keyword': row['keyword'], 'source': row['source']}
        for metric in ('heat', 'rank'):
            a, b = before.get(metric), row.get(metric)
            if isinstance(a, (int, float)) and isinstance(b, (int, float)):
                item[metric+'_change'] = b-a
        comparisons.append(item)
    old_ids = {r.get('id') for r in previous}
    return {'baseline_only': not bool(previous), 'comparisons': comparisons,
            'new_post_ids': [r['id'] for r in rows if r.get('kind') == 'social' and r['id'] not in old_ids] if previous else [],
            'scope': '同来源相邻采样比较；当前页可能漏帖，标题情绪不代表市场整体'}


class IntradayFeeds:
    def __init__(self, store, client, clock=local_time, http_get=None):
        self.store, self.client, self.clock = store, client, clock
        self.http_get = http_get or requests.get

    def collect(self, kind, stocks):
        started = self.clock()
        folder = self.store.root/started.date().isoformat()/'raw'/f'{kind}-{started:%H%M%S}-{uuid4().hex[:8]}'
        folder.mkdir(parents=True, exist_ok=True)
        sources, items, error = [], [], None
        previous = self.store.feeds(started).get(kind, {})
        try:
            if kind == 'news':
                provider = MarketNewsProvider(folder, client=self.client, http_get=self.http_get, clock=self.clock)
                items = deduplicate(provider._news(None, folder, sources))
            elif kind == 'social':
                data = SocialAttentionProvider(http_get=self.http_get, clock=self.clock).collect(folder)
                items, sources = data['social_attention'], data['attention_sources']
                with ThreadPoolExecutor(max_workers=3) as executor:
                    for posts, source in executor.map(lambda stock:self._posts(stock, folder), stocks):
                        items.extend(posts)
                        sources.append(source)
                if not any(s.get('status') == 'ok' for s in sources):
                    error = '全部社交来源不可用'
            else:
                raise ValueError('unknown collector')
        except Exception as exc:
            error = type(exc).__name__
        completed = self.clock()
        for row in items:
            row.setdefault('observed_at', completed.isoformat())
            row['available_at'] = completed.isoformat()
        if kind == 'social':
            changes = social_changes(items, previous.get('items', []))
            write_json(folder/'changes.json', changes)
            sources.append({'source':'sample_comparison', 'status':'ok', **changes})
        return self.store.publish_feed(kind, items, sources, completed, error=error)

    def _posts(self, stock, folder):
        symbol = stock['symbol']
        url = f'https://guba.eastmoney.com/list,{symbol[:6]}.html'
        source = {'source':'eastmoney_guba','symbol':symbol,'url':url,'status':'unavailable',
                  'scope':'当前列表标题样本，无全文和全市场情绪覆盖'}
        try:
            response = self.http_get(url, headers={'User-Agent':'Mozilla/5.0'}, timeout=(5,15))
            response.raise_for_status()
            observed = self.clock()
            (folder/f'{symbol}-guba.html').write_text(response.text, encoding='utf-8')
            rows = parse_social_posts(response.text, symbol, start=observed-timedelta(hours=24), cutoff=observed, observed=observed)
            source.update(status='ok', accepted=len(rows), observed_at=observed.isoformat())
            return rows, source
        except Exception as exc:
            source['error'] = type(exc).__name__
            return [], source
