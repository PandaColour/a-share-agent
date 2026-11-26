"""Host-collected financial baseline and fail-closed candidate admission checks."""
from datetime import timedelta
from pathlib import Path
import json
import re

from src.research.evidence_scope import evidence_available_at, evidence_matches_symbol
from src.research.industrial_evidence import cutoff_datetime
from src.utils.hold_stock_io import atomic_write_text


def report_period(title):
    title = re.sub(r'\s+', '', str(title))
    match = re.search(r'(20\d{2})年', title)
    if not match:
        return None
    for terms, ending in ((('第一季度','一季度'), '0331'), (('第三季度','三季度'), '0930'),
                          (('半年度','中期报告'), '0630'), (('年度报告','年报'), '1231')):
        if any(term in title for term in terms):
            return match[1]+ending
    return None


def disclosed_periods(catalog, symbol, as_of):
    return {period for record in catalog.values()
            if record.get('api') in {'announcement_search', 'announcement_text'}
            and evidence_matches_symbol(record, symbol) and evidence_available_at(record, as_of)
            for row in record.get('rows', [])
            if (period := report_period(row.get('title')))}


def collect_financial_baselines(candidates, catalog, directory, as_of, *, service_factory=None):
    from src.agents.data_skill_service import DataSkillService
    service_factory = service_factory or DataSkillService
    end = cutoff_datetime(as_of)
    for candidate in candidates:
        symbol = candidate['symbol']
        service = service_factory(Path(directory)/symbol, as_of=as_of, symbols=[symbol])
        attempts = []

        def query(api, params):
            record = service.query(api, params)
            attempts.append(record)
            if record.get('ok') and evidence_available_at(record, as_of):
                catalog[record['id']] = record
            return record

        bounds = {'ts_code':symbol, 'start_date':(end-timedelta(days=550)).strftime('%Y%m%d'),
                  'end_date':end.strftime('%Y%m%d')}
        indicators = query('fina_indicator', bounds)
        periods = [str(row['end_date']) for row in indicators.get('rows', []) if row.get('end_date')]
        latest = max(periods, default=None)
        # Search latest quarterly and segment-bearing annual/half-year reports.
        # These calls are independent of what COMPANY happened to read.
        documents = {}
        for keyword in ('季度报告', '半年度报告', '年度报告'):
            result = query('announcement_search', dict(bounds, keyword=keyword))
            rows = [r for r in result.get('rows', []) if report_period(r.get('title'))
                    and '摘要' not in r.get('title','') and '取消' not in r.get('title','')
                    and '英文' not in r.get('title','')
                    and (keyword!='年度报告' or '半年度' not in r.get('title',''))]
            if rows:
                newest = max(rows, key=lambda r:r.get('published_at',''))
                documents[newest['announcement_id']] = newest
        # 1 + 3 searches + at most 12 PDF chunks stays below the skill's 20-query budget.
        for identifier in documents:
            for start in (1,21,41,61):
                result = query('announcement_text', {'ts_code':symbol, 'announcement_id':identifier,
                                                       'page_start':start, 'page_count':20})
                if not result.get('ok') or not result.get('rows'):
                    break
                row = result['rows'][0]
                if start + 19 >= row.get('page_count',0):
                    break
        disclosed = disclosed_periods(catalog, symbol, as_of)
        latest = max([*periods, *disclosed], default=None)
        segment_period = max((p for p in disclosed if p.endswith(('0630','1231'))), default=None)
        candidate['financial_baseline'] = {
            'status':'AVAILABLE' if latest and indicators.get('id') in catalog else 'UNAVAILABLE',
            'latest_period':latest, 'segment_period':segment_period,
            'evidence_ids':[r['id'] for r in attempts if r['id'] in catalog],
            'limitations':['财报分页采集最多每份80页；未读到不等于未披露，缺关键分部须继续补读或暂缓。'],
            'failures':[{'api':r.get('api'),'error':r.get('error')} for r in attempts if not r.get('ok')]}
        atomic_write_text(Path(directory)/symbol/'financial_baseline.json',
                          json.dumps(candidate['financial_baseline'],ensure_ascii=False,indent=2))


def financial_gate(review, candidate, catalog, as_of):
    """Unknown current facts defer admission; future catalysts need not be realized."""
    symbol = candidate['symbol']
    baseline = candidate.get('financial_baseline') or {}
    financial = review.get('financial_review') or {}
    gaps = []

    def eligible(ids, apis=None):
        if not isinstance(ids,list):
            return []
        return [catalog[key] for key in ids if isinstance(key,str) and key in catalog
                and evidence_matches_symbol(catalog[key],symbol)
                and evidence_available_at(catalog[key],as_of)
                and (apis is None or catalog[key].get('api') in apis)]

    known = disclosed_periods(catalog, symbol, as_of)
    latest = max([p for p in [baseline.get('latest_period'), *known] if p], default=None)
    latest_refs = eligible(financial.get('latest_evidence_ids'), {'fina_indicator','announcement_text'})
    periods = {str(row.get('end_date')) for record in latest_refs
               if record.get('api')=='fina_indicator' for row in record.get('rows',[])}
    if (baseline.get('status') != 'AVAILABLE' or not latest or
            financial.get('latest_period') != latest or latest not in periods):
        gaps.append('最新已披露财务期间未核验，不能用半年报替代已披露三季报')
    if not any(r.get('api')=='announcement_text' and any(report_period(row.get('title'))==latest
               for row in r.get('rows',[])) for r in latest_refs):
        gaps.append('最新财务核验缺少对应期间的官方报告原文')
    segment_refs = eligible(financial.get('segment_evidence_ids'), {'announcement_text','fina_mainbz'})
    if financial.get('segment_status') != 'VERIFIED' or not segment_refs or not financial.get('segment_reason'):
        gaps.append('关键业务分部的收入/毛利及变化原因未核验；未读到不能写成未披露')
    segment_period = max([p for p in [baseline.get('segment_period'),
                        *(p for p in known if p.endswith(('0630','1231')))] if p], default=None)
    if not segment_period or not any(
            (report_period(row.get('title')) == segment_period if record.get('api')=='announcement_text'
             else str(row.get('end_date','')).replace('-','') == segment_period)
            for record in segment_refs for row in record.get('rows',[])):
        gaps.append('分部核验未覆盖最近已披露半年报/年报期间，旧分部数据不能替代当前依据')
    checks = review.get('invalidation_reviews')
    checks = checks if isinstance(checks,list) else []
    expected = candidate.get('invalidation_conditions',[])
    by_condition = {r.get('condition'):r for r in checks if isinstance(r,dict)}
    if len(by_condition)!=len(checks) or set(by_condition)!=set(expected):
        gaps.append('未逐项核验入池时失效条件，禁止先入池再发现已有反证')
    veto = False
    for condition in expected:
        item = by_condition.get(condition,{})
        status = item.get('status')
        if not item.get('reason') or status not in {'TRIGGERED','NOT_TRIGGERED','PENDING','UNKNOWN'}:
            gaps.append('失效条件缺少明确状态和理由：'+condition)
        elif status=='UNKNOWN':
            gaps.append('当前关键事实无法核验：'+condition)
        elif status in {'TRIGGERED','NOT_TRIGGERED'}:
            if not eligible(item.get('evidence_ids')):
                gaps.append('失效条件判断缺少同公司可得证据：'+condition)
            elif status=='TRIGGERED':
                veto = True
                gaps.append('入池前已经触发失效条件：'+condition)
        # PENDING means a future observation, not false current business facts.
    return gaps, veto
