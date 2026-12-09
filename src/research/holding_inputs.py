"""Read-only holding provenance and real, time-bounded evidence collection."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

import requests

from src.research.industrial_evidence import cutoff_datetime
from src.research.evidence_scope import source_timestamp
from src.research.tushare_data import TushareResearchClient
from src.utils.hold_stock_io import atomic_write_text, _shanghai_datetime

FLOW_FIELDS = 'ts_code,trade_date,buy_lg_amount,sell_lg_amount,buy_elg_amount,sell_elg_amount,net_mf_amount'
BLOCK_FIELDS = 'ts_code,trade_date,price,vol,amount,buyer,seller'


def _same_shanghai_day(first, second):
    if not first:
        return False
    try:
        return _shanghai_datetime(first).date() == _shanghai_datetime(second).date()
    except (ValueError, TypeError):
        return False


def holding_category(selected, as_of=None):
    """Classify explicit ownership separately from admission-day eligibility."""
    status = selected.get('buy_flag')
    if status is True or (isinstance(status, str) and status.strip().lower() == 'buy'):
        return 'BOUGHT'
    return 'NEW_TODAY' if _same_shanghai_day(selected.get('first_selected_at'), as_of) else 'WATCHING'


def holding_provenance(selected, as_of):
    entry = selected.get('first_selected_at')
    origin = selected.get('entry_origin') or {}
    thesis = selected.get('thesis') or {}
    # Latest thesis is not silently relabelled as the original admission thesis.
    same_day = bool(thesis.get('as_of') and _same_shanghai_day(entry, thesis['as_of']))
    original = origin or (thesis if same_day else {})
    names = {h['id']: h['name'] for h in original.get('hotspot_context', [])}
    roles = [dict(r, hotspot_name=names.get(r.get('hotspot_id'), r.get('hotspot_id')))
             for r in original.get('hotspot_roles', [])]
    category = holding_category(selected, as_of)
    manual = origin.get('selection_source') == 'manual'
    return {'category':category, 'entered_at':entry, 'purchase_date':selected.get('purchase_date') or None,
            'selection_source': origin.get('selection_source'),
            'selection_reason': origin.get('selection_reason'),
            'hotspot_roles':roles, 'thesis_ref':original.get('thesis_ref'),
            'origin_status':'RECORDED' if origin else ('SAME_DAY_THESIS' if roles else 'UNKNOWN'),
            'note': '用户主动选择，未指定热点或产业假设；请独立研究，不补造原始选股结论。' if manual else (
                '同日存档假设，尚无独立首次入池快照' if roles and not origin else (
                '缺少首次入池热点/端归属记录，不以最新选股原因补造历史' if not roles else ''))}


def past_performance(bars, entry):
    result = {'history_start':bars.dates[0], 'history_end':bars.dates[-1],
              'reference_close':bars.close[-1], 'entry_return_pct':None,
              'note':'缺少入池时间，无法计算入池后表现'}
    if entry:
        stamp = cutoff_datetime(entry)
        indices = [i for i, day in enumerate(bars.dates)
                   if cutoff_datetime(day+'T15:00:00+08:00') >= stamp]
        if str(entry)[:10] < bars.dates[0]:
            result['note'] = '入池早于已采集历史范围，未计算入池后累计收益'
        elif indices:
            i = indices[0]
            result.update(entry_anchor_date=bars.dates[i], entry_anchor_close=bars.close[i],
                          entry_return_pct=(bars.close[-1]/bars.close[i]-1)*100,
                          note='从入池后首个可得收盘至最新收盘的观察收益；不是买入收益')
        else:
            result['note'] = '入池后尚无完整交易日，不能将入池前行情算作入池后表现'
    return result


def parse_social_posts(document, symbol, *, start, cutoff, observed):
    match = re.search(r'\bvar\s+article_list\s*=\s*', document)
    if not match:
        raise ValueError('social article list missing')
    payload, _ = json.JSONDecoder().raw_decode(document[match.end():])
    result = []
    for row in payload.get('re', []):
        if str(row.get('stockbar_code')) != symbol[:6]:
            continue
        published = cutoff_datetime(str(row.get('post_publish_time', '')).replace(' ', 'T'))
        if not start <= published <= cutoff or published > observed:
            continue
        identifier = row.get('post_id')
        if not re.fullmatch(r'\d+', str(identifier)):
            continue
        result.append({'id':f'guba:{symbol}:{identifier}', 'symbol':symbol, 'kind':'social',
            'data_identity':'real', 'title':re.sub('<[^>]*>', '', str(row.get('post_title', ''))),
            'published_at':published.isoformat(), 'available_at':published.isoformat(),
            'observed_at':observed.isoformat(), 'source':'eastmoney_guba',
            'url':f'https://guba.eastmoney.com/news,{symbol[:6]},{identifier}.html',
            'scope':'当前列表帖子标题，非全文，当前互动数不可倒填历史情绪'})
    return result


class HoldingEvidenceProvider:
    def __init__(self, *, client=None, http_get=None):
        self.client = client or TushareResearchClient()
        self.http_get = http_get or requests.get

    def collect(self, symbol, name, selected, as_of, directory):
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=True)
        cutoff = cutoff_datetime(as_of)
        now = datetime.now(cutoff.tzinfo)
        requested_cutoff = cutoff
        live = as_of == now.date().isoformat()
        cutoff = min(cutoff, now)
        entry = selected.get('first_selected_at')
        start = cutoff_datetime(entry) if entry else cutoff - timedelta(days=30)
        bounded_start = max(start, cutoff-timedelta(days=365))
        records, sources = [], []
        coverage = {'from':bounded_start.isoformat(), 'to':cutoff.isoformat(),
                    'entry_known':bool(entry), 'truncated_history':start < bounded_start,
                    'limitations':['新闻/股吧只采集当前页面，非入池以来完整历史；缺失不等于没有事件。',
                                   '帖子标题仅代表样本观点，不能证明事实、全市场情绪或因果。']}
        for api, fields in [('moneyflow', FLOW_FIELDS), ('block_trade', BLOCK_FIELDS)]:
            source = {'source':'tushare_'+api, 'status':'unavailable', 'count':0}
            sources.append(source)
            try:
                params = {'ts_code':symbol, 'start_date':bounded_start.strftime('%Y%m%d'),
                          'end_date':cutoff.strftime('%Y%m%d')}
                rows = self.client.query(api, params, fields)
                atomic_write_text(directory/f'{api}_raw.json', json.dumps(rows, ensure_ascii=False))
                eligible = []
                for row in rows:
                    # Daily aggregates have no intraday release time; available next day.
                    day = datetime.strptime(row['trade_date'], '%Y%m%d').replace(tzinfo=cutoff.tzinfo)
                    available = source_timestamp(row['trade_date'], 'financial_trade_date')
                    if row.get('ts_code') != symbol:
                        raise ValueError('financial event symbol mismatch')
                    if day < bounded_start or available > cutoff:
                        continue
                    eligible.append(row)
                source.update(status='available' if eligible else 'empty', count=len(eligible),
                              limit_warning=len(rows) >= (6000 if api == 'moneyflow' else 1000))
                if eligible:
                    records.append({'id':f'holding:{api}:{symbol}', 'symbol':symbol, 'api':api,
                        'kind':'financial', 'rows':eligible, 'available_at':cutoff.isoformat(),
                        'data_identity':'real', 'source':'tushare', 'url':'https://api.tushare.pro',
                        'scope':'大单金额为万元；大宗成交不代表市场单边净流入；日级记录无法区分入池当天盘中时点'})
            except Exception as exc:
                source['error'] = type(exc).__name__ + ': ' + str(exc)[:180]
        source = {'source':'eastmoney_guba', 'status':'unavailable', 'count':0}
        sources.append(source)
        try:
            url = f'https://guba.eastmoney.com/list,{symbol[:6]}.html'
            response = self.http_get(url, headers={'User-Agent':'Mozilla/5.0'}, timeout=(5,15))
            response.raise_for_status()
            observed = datetime.now(cutoff.tzinfo)
            atomic_write_text(directory/'social_raw.html', response.text)
            posts = parse_social_posts(response.text, symbol, start=bounded_start, cutoff=cutoff, observed=observed)
            records.extend(posts)
            source.update(status='available' if posts else 'empty', count=len(posts), url=url,
                          observed_at=observed.isoformat(), scope='current list, title samples only')
        except Exception as exc:
            source['error'] = type(exc).__name__
        sources_news = []
        market_event_records = []
        try:
            from src.research.market_news import MarketNewsProvider
            articles = MarketNewsProvider(directory, client=self.client, http_get=self.http_get)._news(
                None if live else cutoff, directory, sources_news)
            if live:
                cutoff = min(requested_cutoff, datetime.now(cutoff.tzinfo))
            outside = [row for row in articles if any(
                row.get(key) and source_timestamp(row[key]) > cutoff
                for key in ('published_at', 'available_at', 'observed_at', 'collected_at'))]
            if outside:
                coverage['limitations'].append(f'{len(outside)} 条新闻在研究截止后发布或观察，已排除。')
                excluded = {row['id'] for row in outside}
                articles = [row for row in articles if row['id'] not in excluded]
            from src.research.major_events import build_major_events
            event_ids = {ref for event in build_major_events(articles, cutoff.isoformat())
                         for ref in event['evidence_ids']}
            market_event_records = [row for row in articles if row['id'] in event_ids]
            for row in articles:
                if (cutoff_datetime(row['published_at']) >= bounded_start
                        and any(token in (row.get('title','')+' '+row.get('content','')) for token in (symbol[:6], name) if token)):
                    records.append(dict(row, symbol=symbol, kind='news', data_identity='real'))
        except Exception as exc:
            coverage['limitations'].append('个股新闻不可用：'+type(exc).__name__)
        if live:
            coverage['to'] = min(requested_cutoff, datetime.now(cutoff.tzinfo)).isoformat()
            coverage['cutoff_mode'] = 'live_observed'
        sources.extend(sources_news)
        result = {'records':records, 'sources':sources, 'coverage':coverage,
                  'market_event_records':market_event_records}
        atomic_write_text(directory/'holding_evidence.json', json.dumps(result, ensure_ascii=False, indent=2))
        return result
