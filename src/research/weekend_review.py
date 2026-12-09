"""Read-only, point-in-time review of recorded forecasts and admission theses."""
from __future__ import annotations

from dataclasses import asdict, is_dataclass
from datetime import datetime, timedelta
import hashlib
import json
import math
from pathlib import Path
import re
from uuid import uuid4
from zoneinfo import ZoneInfo

from src.agents.prompts import render_prompt
from src.agents.runtime import AgentRuntime
from src.research.agent_settings import resolve_agent_settings
from src.research.contracts.task import AgentTask
from src.research.holding_history import collect_holding_history, HISTORY_PUBLICATION_LIMITATION
from src.research.industrial_evidence import cutoff_datetime
from src.research.run_workspace import create_run_workspace, save_base
from src.research.report_retention import cleanup_analysis_reports
from src.research.tushare_data import TusharePriceSeriesPort, TushareResearchClient
from src.utils.hold_stock_io import atomic_write_text, holding_analysis_eligible, validate_stock_symbol

ZONE = ZoneInfo('Asia/Shanghai')
FORECAST_HORIZONS = {'week': 5, 'month': 20}
NOTE = ('区间命中仅指到期收盘收益是否落入原预测区间，不代表期间价格路径命中或成交收益。'
        '历史区间原样保留；新预测区间总宽度一周不超过5个百分点、一月不超过12个百分点。'
        '少量或未到期样本不能证明准确率提升。')


def review_cutoff(as_of, *, now=None):
    """Date-only today cannot grant access to this afternoon's closing prices."""
    current = now or datetime.now(ZONE)
    if current.tzinfo is None:
        current = current.replace(tzinfo=ZONE)
    return min(cutoff_datetime(as_of), current.astimezone(ZONE))


def _close(day):
    return cutoff_datetime(day + 'T15:00:00+08:00')


def _finite(value):
    return type(value) in (int, float) and math.isfinite(value)


def _bar_dict(bar):
    return asdict(bar) if is_dataclass(bar) else dict(bar)


def evaluate_forecast(forecast, bars, sessions, as_of):
    """Score only the exact original anchor and due session in one adjustment scale."""
    result = dict(forecast, status='DATA_UNAVAILABLE', due_date=forecast.get('due_date'), actual_return_pct=None,
                  error_pp=None, absolute_error_pp=None, interval_hit=None, direction_hit=None,
                  range_width_pp=None, reason='缺少可验证的完整交易日历或原始锚点。')
    cutoff = review_cutoff(as_of)
    anchor = forecast.get('anchor_date')
    horizon = forecast.get('horizon_sessions')
    if anchor not in sessions or horizon not in (5, 20):
        return result
    future = sorted(set(day for day in sessions if day > anchor))
    due = forecast.get('due_date')
    if len(future) >= horizon:
        derived = result['derived_due_date'] = future[horizon-1]
        due = result['due_date'] = due or derived
        result['due_date_source'] = 'recorded' if forecast.get('due_date') else 'derived_from_real_calendar'
        if due != derived:
            result.update(status='CALENDAR_MISMATCH', reason='原到期日与真实交易日历不一致，保留原值但不评分。')
            return result
    published = forecast.get('generated_at')
    try:
        generated = cutoff_datetime(published)
    except (ValueError, TypeError):
        result.update(status='PUBLICATION_UNKNOWN', reason='缺少有效发布时刻，不能证明预测先于结果。')
        return result
    if due and generated >= _close(due):
        result.update(status='POSTHOC_EXCLUDED', reason='预测发布不早于到期收盘，属于事后生成，不计入评分。')
        return result
    if len(published) == 10:
        result.update(status='PUBLICATION_UNKNOWN', reason='只有发布日期，没有时刻，不计入评分。')
        return result
    if future and generated >= _close(future[0]):
        result.update(status='POSTHOC_EXCLUDED', reason='预测发布时首个预测交易日已收盘，窗口已有已知结果，不计入评分。')
        return result
    if generated > cutoff:
        result.update(status='PUBLICATION_AFTER_CUTOFF', reason='预测发布晚于复盘截止时点，不计入评分。')
        return result
    if generated < _close(anchor):
        result.update(status='ANCHOR_NOT_AVAILABLE', reason='原锚点收盘晚于预测发布时刻，不计入评分。')
        return result
    point, band = forecast.get('predicted_return_pct'), forecast.get('range_pct')
    if point is None:
        result.update(status='NO_FORECAST', reason='原报告明确未提供数值预测，不计入评分。')
        return result
    if (not _finite(point) or not isinstance(band, (list, tuple)) or len(band) != 2
            or not all(_finite(v) for v in band) or band[0] > band[1]):
        result.update(status='INVALID_FORECAST', reason='原预测数值或区间无效，不计入评分。')
        return result
    result['range_width_pp'] = band[1] - band[0]
    if len(future) < horizon:
        if due and _close(due) <= cutoff:
            result.update(status='CALENDAR_MISMATCH', reason='原到期日已过，但真实交易日历尚未满原预测窗口，不评分。')
        else:
            result.update(status='PENDING', reason='截止时点尚未满原预测窗口，等待后续交易日；不猜测未发布的交易日历。')
        return result
    if _close(due) > cutoff:
        result.update(status='PENDING', reason='尚未到期收盘，等待真实结果。')
        return result
    prices = {}
    try:
        for raw in bars:
            bar = _bar_dict(raw)
            day, close = bar['date'], bar['close']
            if day in prices or not _finite(close) or close <= 0:
                raise ValueError('duplicate or invalid bar')
            if _close(day) <= cutoff:
                prices[day] = close
    except (KeyError, ValueError, TypeError):
        result['reason'] = '真实价格存在重复或无效记录，不能结算。'
        return result
    if anchor not in prices or due not in prices:
        result['reason'] = '缺少原锚点或到期当日真实复权收盘；不以随后交易日、旧前复权价格或估计值代替。'
        return result
    actual = (prices[due] / prices[anchor] - 1) * 100
    if not math.isfinite(actual):
        result['reason'] = '复权收益非有限值，不能结算。'
        return result
    sign = lambda value: (value > 0) - (value < 0)
    interval_hit = ((actual >= band[0] or math.isclose(actual, band[0], abs_tol=1e-10))
                    and (actual <= band[1] or math.isclose(actual, band[1], abs_tol=1e-10)))
    result.update(status='MATURED', actual_return_pct=actual, error_pp=actual-point,
                  absolute_error_pp=abs(actual-point), interval_hit=interval_hit,
                  direction_hit=sign(actual) == sign(point),
                  reason='同一固定复权尺度下原锚点至到期日收盘收益；误差为实际减预测。')
    return result


def review_metrics(evaluations):
    matured = [row for row in evaluations if row['status'] == 'MATURED']
    count = len(matured)
    return {'total_count': len(evaluations), 'matured_count': count,
            'pending_count': sum(row['status'] == 'PENDING' for row in evaluations),
            'unavailable_count': sum(row['status'] == 'DATA_UNAVAILABLE' for row in evaluations),
            'excluded_count': sum(row['status'] not in {'MATURED', 'PENDING', 'DATA_UNAVAILABLE'} for row in evaluations),
            'mean_absolute_error_pp': sum(row['absolute_error_pp'] for row in matured)/count if count else None,
            'interval_hit_rate': sum(row['interval_hit'] for row in matured)/count if count else None,
            'direction_hit_rate': sum(row['direction_hit'] for row in matured)/count if count else None,
            'scope': '仅已到期且发布/锚点/真实行情有效的预测；重叠窗口不是独立样本。'}


class _RecordingClient:
    """Retain provider rows without persisting a client, token, or HTTP headers."""
    def __init__(self):
        self.client = TushareResearchClient()
        self.records = []

    def query(self, api, params, fields):
        rows = self.client.query(api, params, fields)
        self.records.append({'api': api, 'params': params, 'fields': fields, 'rows': rows})
        return rows


def _calendar(price_port, start, end):
    rows = price_port.client.query('trade_cal', {
        'exchange': 'SSE', 'start_date': start.replace('-', ''), 'end_date': end.replace('-', '')},
        'exchange,cal_date,is_open')
    parsed = {}
    for row in rows:
        day = datetime.strptime(row['cal_date'], '%Y%m%d').date().isoformat()
        if day in parsed or str(row.get('is_open')) not in {'0', '1'} or not start <= day <= end:
            raise ValueError('invalid trading calendar')
        parsed[day] = str(row['is_open']) == '1'
    # A missing calendar day must not silently shift a five-session endpoint.
    cursor, stop = datetime.fromisoformat(start), datetime.fromisoformat(end)
    while cursor <= stop:
        if cursor.date().isoformat() not in parsed:
            raise ValueError('incomplete trading calendar')
        cursor += timedelta(days=1)
    return rows, sorted(day for day, opened in parsed.items() if opened)


def _forecasts(symbol, history):
    forecasts = []
    for previous in history['previous_reports']:
        identifier = hashlib.sha256(json.dumps([symbol, previous['source_path'], previous.get('task_id'),
            previous['generated_at']], ensure_ascii=False).encode()).hexdigest()[:16]
        history_id = f'history:{symbol}:{identifier}'
        previous['id'] = history_id
        for horizon, sessions in FORECAST_HORIZONS.items():
            value = previous.get(horizon)
            if not isinstance(value, dict):
                continue
            forecasts.append({'id': f'evaluation:{symbol}:{identifier}:{horizon}',
                'symbol': symbol, 'horizon': horizon, 'horizon_sessions': value.get('horizon_sessions', sessions),
                'anchor_date': (previous.get('anchor') or {}).get('date'), 'due_date': value.get('due_date'),
                'generated_at': previous['generated_at'], 'source_report': previous['source_path'],
                'history_id': history_id, 'predicted_return_pct': value.get('predicted_return_pct'),
                'range_pct': value.get('range_pct'), 'prediction_reason': value.get('reason'),
                'final_conclusion': previous.get('final_conclusion'), 'entry_review': previous.get('entry_review'),
                'cycle_id':previous.get('cycle_id'), 'evidence_archive_path':previous.get('evidence_archive_path')})
    return forecasts


def build_review_input(root, as_of, *, price_port, work, histories=None, monday_baseline=None):
    """Freeze pool, original logic, prior reports and fetched price/calendar rows."""
    root, work = Path(root), Path(work)
    cutoff = review_cutoff(as_of)
    pool_path = root/'hold_stock.json'
    pool = json.loads(pool_path.read_text(encoding='utf-8')) if pool_path.exists() else {'hold_stocks': []}
    if not isinstance(pool, dict) or not isinstance(pool.get('hold_stocks'), list):
        raise ValueError('股票池格式无效')
    save_base(work, 'review_pool.json', pool)
    context = {'as_of': as_of, 'cutoff': cutoff.isoformat(), 'data_identity': 'real', 'stocks': {},
               'evaluations': [], 'limitations': [NOTE,HISTORY_PUBLICATION_LIMITATION], 'evidence_ids': [], 'errors': []}
    raw = {'pool_path': str(pool_path), 'pool': pool, 'calendar': [], 'bars': {}, 'histories': {},
           'price_scale': 'Tushare raw OHLC × adj_factor; one fixed scale, no old qfq denominator'}
    forecasts = []
    if histories is None:
        from src.research.review_history import capture_review_histories
        histories = capture_review_histories(root, as_of)
    for symbol, stock in histories.items():
        validate_stock_symbol(symbol)
        history = stock['history']
        if not history['previous_reports']:
            continue
        items = _forecasts(symbol, history)
        history['id'] = f'history:{symbol}:admission'
        if not history.get('tracked_since'):
            history['limitations'].append('开始跟踪日期未知；现有报告仅是可见历史，不能视为完整入池以来样本。')
        context['stocks'][symbol] = stock
        context['evidence_ids'].extend([history['id'], *(row['id'] for row in history['previous_reports'])])
        raw['histories'][symbol] = history
        forecasts.extend(items)
    from src.research.review_history import previous_evaluations, save_evaluations
    previous = previous_evaluations(root, cutoff.isoformat())
    previous_by_id = {r['id']:r for r in previous}
    week_start = (cutoff-timedelta(days=cutoff.weekday())).date().isoformat()
    reused = {}
    for row in forecasts:
        old = previous_by_id.get(row['id'])
        if (old and old.get('status') not in {'PENDING','DATA_UNAVAILABLE','CALENDAR_MISMATCH'}
                and (old.get('due_date') or old.get('generated_at','')[:10]) < week_start
                and row.get('generated_at','')[:10] < week_start):
            reused[row['id']] = dict(row, **old)
    unsettled = [r for r in forecasts if r['id'] not in reused]
    sessions = []
    baseline_anchors = {}
    if monday_baseline:
        for row in monday_baseline['selection_rows']:
            anchor = (row.get('quarter_outlook') or {}).get('reference_date')
            if anchor:
                baseline_anchors.setdefault(row['symbol'], []).append(anchor)
        for row in monday_baseline['holding_rows']:
            anchor = row['anchor'].get('date')
            if anchor:
                baseline_anchors.setdefault(row['symbol'], []).append(anchor)
    anchors = [row['anchor_date'] for row in unsettled if isinstance(row['anchor_date'], str)]
    anchors.extend(anchor for values in baseline_anchors.values() for anchor in values)
    if anchors:
        try:
            start = min(anchors)
            datetime.strptime(start, '%Y-%m-%d')
            end = cutoff.date().isoformat()
            raw['calendar'], sessions = _calendar(price_port, start, end)
        except (AttributeError, KeyError, ValueError, TypeError, RuntimeError) as exc:
            context['errors'].append('交易日历不可用：'+type(exc).__name__)
    last_complete = max((day for day in sessions if _close(day) <= cutoff), default=None)
    context['latest_complete_session'] = last_complete
    for symbol in sorted(set(context['stocks']) | set(baseline_anchors)):
        stock_forecasts = [row for row in forecasts if row['symbol'] == symbol]
        stock_anchors = [row['anchor_date'] for row in stock_forecasts if row['id'] not in reused and row.get('anchor_date') in sessions]
        baseline_sessions = [anchor for anchor in baseline_anchors.get(symbol, []) if anchor in sessions]
        fetched = []
        requested = stock_anchors + baseline_sessions
        if requested and last_complete and min(requested) <= last_complete:
            try:
                fetched = [_bar_dict(bar) for bar in price_port.get_bars(symbol, min(requested), last_complete)]
            except Exception as exc:
                if stock_anchors:
                    context['errors'].append(f'{symbol} 真实行情不可用：{type(exc).__name__}')
                else:
                    context['limitations'].append(f'{symbol} 周一基线进展行情不可用：{type(exc).__name__}')
        raw['bars'][symbol] = fetched
        for forecast in stock_forecasts:
            evaluation = reused.get(forecast['id'])
            if evaluation is None:
                evaluation = evaluate_forecast(forecast, fetched, sessions, cutoff.isoformat())
                evaluation['price_evidence_id'] = f'bars:{symbol}'
            context['evaluations'].append(evaluation)
            context['evidence_ids'].append(evaluation['id'])
    recorder = getattr(price_port, 'client', None)
    if isinstance(recorder, _RecordingClient):
        raw['market_requests'] = recorder.records
    from src.research.review_scope import weekly_focus
    weekly_focus(context, previous)
    focus_rows = [r for r in context['evaluations'] if r['review_role'] != 'BACKGROUND']
    context['historical_metrics'] = review_metrics(context['evaluations'])
    context['metrics'] = review_metrics(focus_rows)
    context['metrics']['scope'] = '本周到期/新报告与历史未结算补账；旧结算仅作背景，重叠窗口非独立样本。'
    context['metrics']['by_horizon'] = {h:review_metrics([r for r in focus_rows if r['horizon']==h]) for h in FORECAST_HORIZONS}
    from src.research.review_scope import focus_hotspot_groups
    focus_ids = set(context['focus_evidence_ids'])
    context['focus_symbols'] = sorted({r['symbol'] for r in focus_rows} | {
        symbol for symbol, stock in context['stocks'].items() if any(r['id'] in focus_ids for r in stock['history']['previous_reports'])})
    context['hotspot_groups'] = focus_hotspot_groups(context)
    context['scope_version'] = 2
    context['coverage'] = {'eligible_stock_count': len(context['focus_symbols']),
        'usable_history_report_count': sum(len(row['history']['previous_reports']) for row in context['stocks'].values()),
        'forecast_count': len(context['evaluations']), 'focus_forecast_count':len(focus_rows),
        'background_forecast_count':len(context['evaluations'])-len(focus_rows),
        'note':'本周主线与背景分开；含已卖出/淘汰股票的到期预测，清理前台账保留原始证据。'}
    if monday_baseline is not None:
        from src.research.weekly_baseline import build_monday_comparison
        comparison = build_monday_comparison(monday_baseline, raw, cutoff)
        context['monday_metrics'] = comparison.pop('metrics')
        context['monday_baseline'] = comparison
    context['raw_input_path'] = str(save_base(work, 'review_raw.json', raw))
    save_base(work, 'review_context.json', context)
    save_evaluations(root, work, context)
    return context


def _max_retries():
    from src.utils.app_config import load_app_config
    return load_app_config()['agent_max_retries']


def validate_review_lessons(payload, context):
    """Agents explain evidence; they cannot supply or replace host-calculated scores."""
    if not isinstance(payload, dict):
        raise ValueError('复盘 Agent 结果必须为对象')
    if set(payload) - {'task_id', 'snapshot_id', 'as_of', 'summary', 'lessons', 'lesson_updates', 'supplemental_evidence', 'stock_reviews', 'hotspot_reviews'}:
        raise ValueError('Agent 仅可返回 summary/lessons；量化指标只能由 Python 计算')
    if payload.get('supplemental_evidence') not in (None, []):
        raise ValueError('复盘只使用冻结输入，不能加入新采集资料')
    summary, lessons = payload.get('summary'), payload.get('lessons')
    if not isinstance(summary, str) or not summary.strip() or not isinstance(lessons, list):
        raise ValueError('复盘缺少 summary 或 lessons')
    allowed = set(context['evidence_ids'])
    text = [summary]
    validated = []
    keys = {'topic', 'observation', 'evidence_ids', 'adjustment', 'verification'}
    for lesson in lessons:
        if not isinstance(lesson, dict) or not keys <= set(lesson) or set(lesson)-keys-{'applicability','level','symbols','hotspots'}:
            raise ValueError('经验条目字段无效')
        for key in keys - {'evidence_ids'}:
            if not isinstance(lesson[key], str) or not lesson[key].strip():
                raise ValueError('经验说明、调整和验证条件不能为空')
            text.append(lesson[key])
        refs = lesson['evidence_ids']
        if not isinstance(refs, list) or not refs or any(not isinstance(ref, str) or ref not in allowed for ref in refs):
            raise ValueError('经验引用了不存在的历史或评估证据')
        if 'applicability' in lesson:
            if not isinstance(lesson['applicability'], str) or not lesson['applicability'].strip():
                raise ValueError('经验适用条件不能为空')
            text.append(lesson['applicability'])
        if context.get('scope_version') == 2:
            from src.research.review_scope import validate_lesson_scope
            validate_lesson_scope(lesson, context)
        validated.append(dict(lesson))
    from src.research.review_lessons import validate_updates
    updates = validate_updates(payload.get('lesson_updates', []),
        (context.get('review_feedback') or {}).get('lesson_registry', []), validated, allowed=allowed)
    evaluations = {row['id']: row for row in context.get('evaluations', [])}
    for update in updates:
        if update['status'] in {'ACTIVE', 'INVALID'}:
            refs = update['evidence_ids']
            if all(ref in evaluations and evaluations[ref]['status'] != 'MATURED' for ref in refs):
                raise ValueError('未到期、缺数据或排除的预测不能单独证实或证伪经验')
    text.extend(u['reason'] for u in updates)
    if any(re.search(r'\d+(?:\.\d+)?\s*(?:%|％|个百分点|分(?:数)?)', value) for value in text):
        raise ValueError('Agent 总结只允许定性解释；数值统计由 Python 单独展示')
    result = {'summary': summary.strip(), 'lessons': validated, 'lesson_updates': updates}
    if context.get('scope_version') == 2:
        from src.research.review_scope import validate_layered_result
        result.update(validate_layered_result(payload, context, updates))
    return result


def _research(context, work, backend, runtime):
    correction = ''
    retries = _max_retries()
    for attempt in range(retries+1):
        task_id = f"{context['snapshot_id']}-REVIEW-{attempt+1}"
        task_dir = Path(work)/'agents'/'review'/f'attempt-{attempt+1}'
        task_dir.mkdir(parents=True, exist_ok=False)
        task = AgentTask(task_id=task_id, role='REVIEW', as_of=context['as_of'],
            snapshot_id=context['snapshot_id'], output_dir=str(task_dir), agent_type=backend,
            snapshot_ref=context['raw_input_path'], timeout_seconds=None)
        atomic_write_text(task_dir/'inputs/context.json', json.dumps(context, ensure_ascii=False, indent=2, allow_nan=False))
        from src.research.review_prompt import indexed_review_context
        prompt_context = indexed_review_context(context, task_dir)
        prompt = render_prompt('weekend_review', context=json.dumps(prompt_context, ensure_ascii=False, allow_nan=False),
                               correction=correction, task_id=task_id)
        result = runtime.execute(task, message=prompt)
        status = getattr(result.status, 'value', result.status)
        if status != 'SUCCESS' or not result.payload:
            raise RuntimeError('复盘 Agent 执行未成功')
        try:
            for key, expected in [('task_id', task_id), ('as_of', context['as_of']), ('snapshot_id', context['snapshot_id'])]:
                if result.payload.get(key) != expected:
                    raise ValueError('复盘 Agent 结果身份不匹配')
            return validate_review_lessons(result.payload, context)
        except ValueError as exc:
            if attempt == retries:
                raise
            correction = '前次业务校验失败，请在本次新会话纠正：'+str(exc)
    raise RuntimeError('复盘未生成有效总结')


def review_markdown(report):
    def cell(value):
        if isinstance(value, float):
            return f'{value:.3f}'
        return str(value if value is not None else '—').replace('|', '\\|').replace('\n', ' ')
    lines = [f"# 周末复盘 {report['as_of']}", '',
        f"状态：{report['status']}；真实数据；已到期有效样本：{report['metrics']['matured_count']}", '',
        report['summary'], '', NOTE, '',
        '| 股票/周期 | 发布时刻 | 原锚点→到期 | 状态 | 原预测/区间(%) | 到期收益(%) | 误差(百分点) | 区间/方向命中 |',
        '|---|---|---|---|---|---|---|---|']
    from src.research.review_scope import LEVEL_LABELS
    intro = []
    if report.get('review_window'):
        intro += ['本周范围：'+report['review_window']['start']+' 至 '+report['review_window']['end']+'；旧结算不计入本周统计。', '']
    if report.get('pool_retirement'):
        intro += ['淘汰股票：'+', '.join(report['pool_retirement']['retired_symbols'])+'；原记录归档，未到期预测继续结算。', '']
    for key, title, identity in (('stock_reviews','个股复盘','symbol'),('hotspot_reviews','热点复盘','hotspot')):
        intro += ['## '+title, ''] if report.get(key) else []
        for item in report.get(key,[]):
            intro += ['### '+item[identity], '', item['summary'], '证据：'+', '.join(item['evidence_ids']), '']
    lines[2:2] = intro
    cleanup = report.get('cleanup')
    if cleanup:
        lines[2:2] = [f"报告清理已完成：删除 {cleanup['deleted_count']} 个文件，保留起点 {cleanup['cutoff_date']}，本周起点 {cleanup['week_start']}。",
                      '清理清单：'+cleanup['manifest_path'], '']
    for row in report['evaluations']:
        values = [row['symbol']+'/'+row['horizon'], row.get('generated_at'),
            f"{row.get('anchor_date')} → {row.get('due_date')}", row['status']+' / '+row.get('review_role',''),
            f"{row.get('predicted_return_pct')} / {row.get('range_pct')}", row['actual_return_pct'],
            row['error_pp'], f"{row['interval_hit']} / {row['direction_hit']}"]
        lines.append('| '+' | '.join(cell(value) for value in values)+' |')
    lines += ['', '结算依据：', '']
    for row in report['evaluations']:
        lines.append(f"- {row['symbol']}/{row['horizon']}：{cell(row['source_report'])}；{cell(row['reason'])}")
    lines += ['', '各周期统计（仅有效到期样本）：', '']
    for horizon, metric in report['metrics'].get('by_horizon', {}).items():
        interval = metric['interval_hit_rate']
        direction = metric['direction_hit_rate']
        lines.append(f"- {horizon}：{metric['matured_count']}个到期样本；平均绝对误差 "
                     f"{cell(metric['mean_absolute_error_pp'])} 个百分点；区间命中率 "
                     f"{cell(interval*100 if interval is not None else None)}%；方向命中率 "
                     f"{cell(direction*100 if direction is not None else None)}%。")
    for symbol, stock in report.get('history', {}).items():
        history = stock['history']
        lines += [f'## {symbol} 原逻辑与变化', '']
        for cycle in history.get('cycles') or [history]:
            original = cycle.get('original_thesis') or {}
            lines += ['入池周期：'+str(cycle.get('entered_at') or cycle.get('tracked_since') or '未知'),
                '首次入池逻辑：'+str(original.get('hypothesis') or '未知，缺少原始档案。'),
                '来源：'+str(cycle.get('original_thesis_source_path') or '未保存'), '']
        for row in history.get('previous_reports', []):
            lines += [f"- {row['generated_at']}：{cell(row.get('final_conclusion'))}；入池对照：{cell(row.get('entry_review'))}"]
        lines += ['- '+value for value in history['limitations']]
    lines += ['', '## 经验与下轮验证', '']
    for lesson in report['lessons']:
        lines += [f"- [{LEVEL_LABELS.get(lesson.get('level'),'历史未分层')}] {lesson['topic']}：{lesson['observation']}",
                  f"  调整：{lesson['adjustment']}；验证：{lesson['verification']}；证据：{', '.join(lesson['evidence_ids'])}"]
    if not report['lessons']:
        lines += ['本轮没有新增经验；已有经验的验证与状态见下方，原记录保留。']
    from src.research.review_lessons import LABELS
    registry = report.get('lesson_registry', [])
    if registry:
        lines += ['', '## 累计经验与验证历史', '', '新经验待验证；默认 28 天复核，到期暂停使用，失效不删除。', '']
    for lesson in registry:
        lines += [f"### {lesson['id']} · {LEVEL_LABELS.get(lesson.get('level'),'历史未分层')} · {LABELS[lesson['status']]} · {lesson['topic']}", '',
                  '原始观察：'+lesson['observation'], '原始建议：'+lesson['adjustment'],
                  '适用条件：'+lesson['applicability'], '验证计划：'+lesson['verification'],
                  '复核到期：'+lesson['review_due_at'], '来源：'+lesson['source_report']]
        if lesson.get('replacement_id'):
            lines.append('替代经验：'+lesson['replacement_id'])
        for event in lesson['history']:
            lines.append(f"- {event['at']} · {LABELS[event['status']]}：{event['reason']}；证据：{', '.join(event['evidence_ids'])}；来源：{event.get('source_report') or '系统到期检查'}")
        lines.append('')
    lines += ['', '## 局限与错误', ''] + ['- '+str(value) for value in report['limitations']+report['errors']]
    return '\n'.join(lines)+'\n'


def _publish(report, root, work):
    from src.research.review_lessons import LOCK
    with LOCK:
        return _publish_locked(report, root, work)


def _publish_locked(report, root, work):
    # Publication, rather than task start, is when these lessons become available.
    report['generated_at'] = datetime.now(ZONE).isoformat()
    day = report['as_of'][:10]
    destination = root/'复盘'/f'{day}.json'
    report['source_report'] = str(destination)
    report['artifact_path'] = str(work/'outcome.json')
    from src.research.review_lessons import archived_reports, project_reports, archive_review
    from src.research.review_feedback import preserve_legacy_feedback
    can_learn = bool(report['ok'] and (report['lessons'] or report.get('lesson_updates')))
    try:
        if can_learn:
            preserve_legacy_feedback(root)
        previous = archived_reports(root)
        projected = previous + ([(report, str(work/'outcome.json'))] if can_learn else [])
        report['lesson_registry'] = project_reports(projected, report['generated_at'])
        if can_learn:
            archive_review(root, report)
    except (OSError,ValueError,TypeError,KeyError) as exc:
        report.update(ok=False, status='FAILED')
        report['errors'].append('经验保存前校验失败：'+str(exc))
        can_learn = False
    text = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    markdown = review_markdown(report)
    for path in [work/'outcome.json', destination, root/'复盘/latest.json', root/'full_analysis.json']:
        atomic_write_text(path, text)
    for path in [work/'outcome.md', destination.with_suffix('.md'), root/'复盘/latest.md', root/'full_analysis.md']:
        atomic_write_text(path, markdown)
    if can_learn:
        feedback = {key: report[key] for key in ('ok', 'data_identity', 'as_of', 'generated_at',
                    'task_id', 'summary', 'lessons', 'evaluations', 'metrics', 'limitations')}
        # The immutable outcome is authoritative even after the next same-day review.
        feedback['source_report'] = str(work/'outcome.json')
        feedback['source_sha256'] = hashlib.sha256(text.encode('utf-8')).hexdigest()
        atomic_write_text(root/'review_feedback.json', json.dumps(feedback, ensure_ascii=False, indent=2, allow_nan=False))
    return report


def run_weekend_review(args, *, price_port=None, runtime=None):
    started_at = datetime.now(ZONE).isoformat()
    root = Path(args.output_dir).expanduser().resolve()
    as_of = args.as_of
    task_id = 'review-'+uuid4().hex[:12]
    work = create_run_workspace(root, task_id, as_of=as_of, mode='review')
    report = {'ok': False, 'data_identity': 'real', 'report_kind': 'review', 'mode': 'review',
        'task_id': task_id, 'as_of': as_of, 'started_at': started_at,
        'stocks': [], 'summary': '复盘未完成。', 'lessons': [], 'evaluations': [], 'history': {},
        'metrics': review_metrics([]), 'limitations': [NOTE], 'errors': [], 'status': 'FAILED'}
    try:
        print('[周末复盘] 清理前归档预测证据和入池周期',flush=True)
        from src.research.review_history import capture_review_histories
        from src.research.pool_retirement import retire_inactive_stocks
        from src.research.weekly_baseline import capture_monday_baseline, read_monday_baseline
        baseline_path = capture_monday_baseline(root, as_of)
        monday_baseline = read_monday_baseline(baseline_path)
        report['weekly_baseline_path'] = str(baseline_path)
        report['weekly_baseline_sha256'] = hashlib.sha256(baseline_path.read_bytes()).hexdigest()
        histories = capture_review_histories(root, as_of)
        report['pool_retirement'] = retire_inactive_stocks(root, review_cutoff(as_of).isoformat())
        for symbol in report['pool_retirement']['retired_symbols']:
            if symbol in histories:
                histories[symbol]['pool_status'] = 'retired'
        print(f"[周末复盘] 淘汰 {len(report['pool_retirement']['retired_symbols'])} 只长期无操作股票；清理历史报告",flush=True)
        report['cleanup'] = cleanup_analysis_reports(root, now=review_cutoff(as_of))
        print(f"[周末复盘] 清理完成，删除 {report['cleanup']['deleted_count']} 个报告文件；开始复盘",flush=True)
        if report['cleanup']['skipped']:
            print(f"[周末复盘] {len(report['cleanup']['skipped'])} 个不可确认的报告文件未清理，详见 {report['cleanup']['manifest_path']}",flush=True)
        settings = resolve_agent_settings(args)
        port = price_port if price_port is not None else TusharePriceSeriesPort(client=_RecordingClient())
        context = build_review_input(root, as_of, price_port=port, work=work, histories=histories,
                                     monday_baseline=monday_baseline)
        context['weekly_baseline_path'] = report['weekly_baseline_path']
        context['weekly_baseline_sha256'] = report['weekly_baseline_sha256']
        with Path(context['raw_input_path']).open('rb') as stream:
            report['weekly_raw_sha256'] = hashlib.file_digest(stream, 'sha256').hexdigest()
        from src.research.review_feedback import load_review_feedback
        context['review_feedback'] = load_review_feedback(root, as_of)
        if context['review_feedback']['status'] == 'INVALID':
            context['errors'].append(context['review_feedback']['note'])
        context['cleanup'] = report['cleanup']
        context['pool_retirement'] = report['pool_retirement']
        context['limitations'].append('复盘样本来自清理前归档的原始预测证据及既有台账；更早已缺失记录无法补造，不代表全部历史预测。')
        context['snapshot_id'] = task_id
        save_base(work, 'review_context.json', context)
        report.update(evaluations=context['evaluations'], metrics=context['metrics'],
                      history=context['stocks'], limitations=context['limitations'], errors=context['errors'],
                      cutoff=context['cutoff'], latest_complete_session=context['latest_complete_session'], coverage=context['coverage'],
                      review_window=context['review_window'], focus_symbols=context['focus_symbols'],
                      focus_evidence_ids=context['focus_evidence_ids'], hotspot_groups=context['hotspot_groups'],
                      historical_metrics=context['historical_metrics'], scope_version=2)
        report.update(monday_baseline=context['monday_baseline'], monday_metrics=context['monday_metrics'])
        if (context['focus_evidence_ids'] or context['monday_baseline']['selection_rows']
                or context['monday_baseline']['holding_rows']):
            report.update(_research(context, work, settings['default_backend'], runtime or AgentRuntime()))
        else:
            report['summary'] = '本周没有新增历史判断或待结算到期样本；旧案例保留为背景，本次不重复调用 Agent 提炼经验。'
        incomplete = bool(context['errors'] or context['metrics']['unavailable_count']
                          or context['monday_metrics']['unavailable_count'])
        report.update(ok=not incomplete, status='PARTIAL' if incomplete else 'SUCCESS')
        if not context['metrics']['matured_count']:
            report['limitations'].append('没有已到期且可评分的样本；本次只能做描述性对照，不能声称预测更准确。')
        if incomplete:
            report['limitations'].append('存在缺失真实价格或日历，复盘不完整，保留已有有效学习记录。')
            if context['metrics']['unavailable_count']:
                report['errors'].append(f"{context['metrics']['unavailable_count']} 条预测缺少真实日历或锚点/到期行情，未完成核验。")
            if context['monday_metrics']['unavailable_count']:
                report['errors'].append(f"{context['monday_metrics']['unavailable_count']} 条周一原预测缺少可核验的日历或价格。")
    except Exception as exc:
        report['errors'].append(f'复盘失败：{type(exc).__name__}: {exc}')
        report.update(ok=False, status='FAILED')
    return _publish(report, root, work)
