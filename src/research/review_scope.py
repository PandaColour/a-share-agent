"""Review evidence scope and relevance routing, independent of model prose."""
from copy import deepcopy
from datetime import timedelta
import re
import unicodedata

from src.research.industrial_evidence import cutoff_datetime

LEVEL_LABELS = {'STOCK':'个股经验', 'HOTSPOT':'热点经验', 'GENERAL':'共性经验', 'UNSCOPED':'历史未分层'}
FEEDBACK_LISTS = ('lessons','pending_lessons','expired_lessons','retired_lessons','lesson_registry')


def hotspot_key(value):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(value or ''))).strip()


def hotspot_names(*records):
    result = set()
    for record in records:
        if not isinstance(record, dict):
            continue
        for key in ('hotspot_context','hotspots'):
            for item in record.get(key) or []:
                name = (item.get('name') or item.get('title')) if isinstance(item, dict) else item
                if name:
                    result.add(hotspot_key(name))
        for key in ('thesis', 'entry_origin', 'original_thesis'):
            result.update(hotspot_names(record.get(key)))
    return sorted(result)


def evidence_symbols(refs):
    return {m.group(1) for ref in refs if isinstance(ref,str)
            for m in [re.match(r'(?:history|evaluation):([0-9]{6}\.(?:SH|SZ|BJ)):',ref)] if m}


def focus_hotspot_groups(context):
    """Assign evidence by admission cycle, even when a code is selected again."""
    groups = {}
    focus = set(context['focus_evidence_ids'])
    for symbol in context['focus_symbols']:
        stock = context['stocks'][symbol]
        cycles = {c['cycle_id']: c for c in stock['history'].get('cycles', [])}
        for report in stock['history']['previous_reports']:
            if report['id'] not in focus:
                continue
            cycle = cycles.get(report.get('cycle_id'))
            names = cycle.get('hotspots', []) if cycle is not None else stock.get('hotspots', [])
            refs = [report['id'], *[r['id'] for r in context['evaluations'] if r['history_id'] == report['id']]]
            for name in names:
                group = groups.setdefault(name, {'symbols': [], 'evidence_ids': []})
                group['symbols'] = sorted(set(group['symbols']) | {symbol})
                group['evidence_ids'] = sorted(set(group['evidence_ids']) | set(refs))
    return groups


def validate_hotspot_evidence(names, refs, context):
    for name in names:
        group = context.get('hotspot_groups', {}).get(hotspot_key(name))
        if not group or not evidence_symbols(refs) & set(group['symbols']):
            raise ValueError('热点经验缺少对应热点的股票证据')
        if 'evidence_ids' in group and not set(refs) & set(group['evidence_ids']):
            raise ValueError('热点证据不属于该入池周期')


def validate_lesson_scope(lesson, context):
    level = lesson.get('level')
    if level not in {'STOCK','HOTSPOT','GENERAL'}:
        raise ValueError('新经验必须指定 STOCK/HOTSPOT/GENERAL 层级')
    for key in ('symbols','hotspots'):
        values = lesson.get(key)
        if not isinstance(values,list) or any(not isinstance(v,str) or not v.strip() for v in values) or len(set(values)) != len(values):
            raise ValueError('经验归属必须为无重复的字符串列表')
    symbols, hotspots = set(lesson['symbols']), {hotspot_key(v) for v in lesson['hotspots']}
    if not symbols <= set(context.get('stocks',{})) or not hotspots <= set(context.get('hotspot_groups',{})):
        raise ValueError('经验引用了本轮不存在的股票或热点')
    refs = evidence_symbols(lesson['evidence_ids'])
    if level == 'STOCK' and (len(symbols) != 1 or not symbols <= refs):
        raise ValueError('个股经验必须归属一只股票并引用该股证据')
    if level == 'HOTSPOT':
        if not hotspots:
            raise ValueError('热点经验必须指定热点')
        validate_hotspot_evidence(hotspots, lesson['evidence_ids'], context)
        for name in hotspots:
            members = set(context['hotspot_groups'][name]['symbols'])
            if not refs & members or not symbols <= members:
                raise ValueError('热点经验缺少该热点股票证据或混入其他股票')
    if level == 'GENERAL' and (symbols or hotspots):
        raise ValueError('共性经验不绑定单一股票或热点；证据股票由引用记录')


def legacy_supported_symbols(row):
    """Recover a narrow routing scope, without promoting legacy claims to GENERAL."""
    if row.get('level', 'UNSCOPED') != 'UNSCOPED' or row.get('status') != 'ACTIVE':
        return set()
    refs = list(row.get('evidence_ids', []))
    for event in row.get('history', []):
        if event.get('status') == 'ACTIVE':
            refs.extend(event.get('evidence_ids', []))
    return evidence_symbols(refs)


def filter_review_feedback(feedback, *, symbols=(), hotspots=()):
    result = deepcopy(feedback)
    symbols, hotspots = set(symbols), {hotspot_key(v) for v in hotspots}
    def matches(row):
        level = row.get('level', 'UNSCOPED')
        return (level == 'GENERAL' or level == 'STOCK' and bool(symbols & set(row.get('symbols',[])))
                or level == 'HOTSPOT' and bool(hotspots & {hotspot_key(v) for v in row.get('hotspots',[])})
                or bool(symbols & legacy_supported_symbols(row)))
    for key in FEEDBACK_LISTS:
        result[key] = [r for r in result.get(key,[]) if matches(r)]
        for row in result[key]:
            supported = legacy_supported_symbols(row)
            if supported:
                row['routing_scope'] = dict(basis='legacy_active_evidence', symbols=sorted(supported),
                    note='旧未分层有效经验仅供原始及有效复核证据涉及的股票参考；不是共性规则，须核对适用条件。')
    result['summary'] = '仅载入匹配股票、热点和共性经验；待验证不代表有效。旧未分层有效经验仅按证据涉及股票传递，不推广为共性规则。'
    result['relevance_scope'] = {'symbols':sorted(symbols), 'hotspots':sorted(hotspots)}
    return result


def weekly_focus(context, previous_evaluations=()):
    cutoff = cutoff_datetime(context['cutoff'])
    start = (cutoff-timedelta(days=cutoff.weekday())).date().isoformat()
    end = cutoff.date().isoformat()
    context['review_window'] = {'start':start,'end':end,'basis':'本周发布变化、本周到期；历史未结算补账单列，旧结果只作背景'}
    pending_ids = {r['id'] for r in previous_evaluations if r.get('status') in {'PENDING','DATA_UNAVAILABLE'}}
    focus = set()
    for row in context['evaluations']:
        due, published = row.get('due_date') or '', (row.get('generated_at') or '')[:10]
        role = 'BACKGROUND'
        if start <= due <= end:
            role = 'DUE_THIS_WEEK'
        elif row['id'] in pending_ids and row.get('status') == 'MATURED' and due < start:
            role = 'LATE_SETTLEMENT'
        elif start <= published <= end:
            role = 'NEW_THIS_WEEK'
        row['review_role'] = role
        if role != 'BACKGROUND':
            focus.update((row['id'],row['history_id']))
    for stock in context['stocks'].values():
        for report in stock['history']['previous_reports']:
            if start <= report['generated_at'][:10] <= end:
                focus.add(report['id'])
            report['review_role'] = 'FOCUS' if report['id'] in focus else 'BACKGROUND'
    context['focus_evidence_ids'] = sorted(focus)


def validate_layered_result(payload, context, updates):
    focus = set(context['focus_evidence_ids'])
    known = set(context['evidence_ids'])
    previous = {r['id']:r for r in (context.get('review_feedback') or {}).get('lesson_registry',[])}
    result = {}
    for key, identity, expected in (
            ('stock_reviews','symbol',set(context['focus_symbols'])),
            ('hotspot_reviews','hotspot',set(context['hotspot_groups']))):
        rows = payload.get(key)
        if not isinstance(rows,list):
            raise ValueError('分层复盘缺少 '+key)
        seen = set()
        for row in rows:
            if not isinstance(row,dict) or set(row) != {identity,'summary','evidence_ids'}:
                raise ValueError('分层复盘条目字段无效')
            name = row[identity]
            if not isinstance(name,str) or name not in expected or name in seen:
                raise ValueError('分层复盘覆盖未知或重复对象')
            seen.add(name)
            refs = row['evidence_ids']
            if not isinstance(refs,list) or not refs or any(not isinstance(r,str) or r not in known for r in refs) or not set(refs)&focus:
                raise ValueError('分层复盘必须引用本周主线或补账证据')
            members = {name} if identity=='symbol' else set(context['hotspot_groups'][name]['symbols'])
            if not evidence_symbols(refs)&members:
                raise ValueError('分层复盘证据不属于指定对象')
            if identity == 'hotspot':
                validate_hotspot_evidence([name], refs, context)
            if not isinstance(row['summary'],str) or not row['summary'].strip():
                raise ValueError('分层复盘摘要为空')
            if re.search(r'\d+(?:\.\d+)?\s*(?:%|％|个百分点|分(?:数)?)',row['summary']):
                raise ValueError('分层总结仅定性，数值由 Python 计算')
        if seen != expected:
            raise ValueError('分层复盘覆盖不完整：'+key)
        result[key] = deepcopy(rows)
    for lesson in payload['lessons']:
        refs = set(lesson['evidence_ids'])
        if not refs & focus:
            raise ValueError('新增经验必须包含本周主线或补账证据，不能重复总结旧案例')
        for old in previous.values():
            if (old.get('topic')==lesson['topic'] and old.get('level')==lesson['level']
                    and set(old.get('symbols',[]))==set(lesson['symbols']) and set(old.get('hotspots',[]))==set(lesson['hotspots'])):
                raise ValueError('已有相同层级与主题经验，请通过 lesson_updates 复核或以更具体主题替代')
    for update in updates:
        if not set(update['evidence_ids']) & focus:
            raise ValueError('经验更新必须引用本周主线或补账的新证据')
        old = previous[update['lesson_id']]
        if update['status']=='ACTIVE' and old.get('level', 'UNSCOPED')=='UNSCOPED':
            raise ValueError('未分层经验不能直接确认为有效；请创建明确分层的新经验并以 SUPERSEDED 关联，保留原文')
        if update['status']=='ACTIVE' and old.get('level')=='GENERAL':
            refs = [*old['evidence_ids'], *update['evidence_ids']]
            if len(evidence_symbols(refs)) < 2:
                raise ValueError('共性经验有效化需要至少两只股票的证据，单股仍作候选')
        if old.get('level') == 'STOCK' and not set(old.get('symbols',[])) & evidence_symbols(update['evidence_ids']):
            raise ValueError('个股经验更新必须引用该股新证据')
        if old.get('level') == 'HOTSPOT':
            validate_hotspot_evidence(old.get('hotspots', []), update['evidence_ids'], context)
    return result
