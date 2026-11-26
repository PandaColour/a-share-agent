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
                'final_conclusion': previous.get('final_conclusion'), 'entry_review': previous.get('entry_review')})
    return forecasts


def build_review_input(root, as_of, *, price_port, work):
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
    for selected in pool['hold_stocks']:
        if not isinstance(selected, dict) or not holding_analysis_eligible(selected, cutoff.isoformat()):
            continue
        symbol = validate_stock_symbol(selected.get('symbol'))
        if symbol in context['stocks']:
            raise ValueError('股票池包含重复股票')
        history = collect_holding_history(root, symbol, cutoff.isoformat(), selected)
        items = _forecasts(symbol, history)
        history['id'] = f'history:{symbol}:admission'
        if not history.get('tracked_since'):
            history['limitations'].append('开始跟踪日期未知；现有报告仅是可见历史，不能视为完整入池以来样本。')
        context['stocks'][symbol] = {'name': selected.get('name', symbol), 'history': history}
        context['evidence_ids'].extend([history['id'], *(row['id'] for row in history['previous_reports'])])
        raw['histories'][symbol] = history
        forecasts.extend(items)
    sessions = []
    anchors = [row['anchor_date'] for row in forecasts if isinstance(row['anchor_date'], str)]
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
    for symbol in context['stocks']:
        stock_forecasts = [row for row in forecasts if row['symbol'] == symbol]
        stock_anchors = [row['anchor_date'] for row in stock_forecasts if row.get('anchor_date') in sessions]
        fetched = []
        if stock_anchors and last_complete and min(stock_anchors) <= last_complete:
            try:
                fetched = [_bar_dict(bar) for bar in price_port.get_bars(symbol, min(stock_anchors), last_complete)]
            except Exception as exc:
                context['errors'].append(f'{symbol} 真实行情不可用：{type(exc).__name__}')
        raw['bars'][symbol] = fetched
        for forecast in stock_forecasts:
            evaluation = evaluate_forecast(forecast, fetched, sessions, cutoff.isoformat())
            evaluation['price_evidence_id'] = f'bars:{symbol}'
            context['evaluations'].append(evaluation)
            context['evidence_ids'].append(evaluation['id'])
    recorder = getattr(price_port, 'client', None)
    if isinstance(recorder, _RecordingClient):
        raw['market_requests'] = recorder.records
    context['metrics'] = review_metrics(context['evaluations'])
    context['coverage'] = {'eligible_stock_count': len(context['stocks']),
        'usable_history_report_count': sum(len(row['history']['previous_reports']) for row in context['stocks'].values()),
        'forecast_count': len(context['evaluations']),
        'note': '仅统计身份、发布时点与报告结构通过校验的同根目录历史；缺档或被排除不代表过去从未做过预测。'}
    context['metrics']['by_horizon'] = {horizon: review_metrics([row for row in context['evaluations'] if row['horizon'] == horizon])
                                        for horizon in FORECAST_HORIZONS}
    context['raw_input_path'] = str(save_base(work, 'review_raw.json', raw))
    save_base(work, 'review_context.json', context)
    return context


def _max_retries():
    from src.utils.app_config import load_app_config
    return load_app_config()['agent_max_retries']


def validate_review_lessons(payload, context):
    """Agents explain evidence; they cannot supply or replace host-calculated scores."""
    if not isinstance(payload, dict):
        raise ValueError('复盘 Agent 结果必须为对象')
    if set(payload) - {'task_id', 'snapshot_id', 'as_of', 'summary', 'lessons'}:
        raise ValueError('Agent 仅可返回 summary/lessons；量化指标只能由 Python 计算')
    summary, lessons = payload.get('summary'), payload.get('lessons')
    if not isinstance(summary, str) or not summary.strip() or not isinstance(lessons, list):
        raise ValueError('复盘缺少 summary 或 lessons')
    allowed = set(context['evidence_ids'])
    text = [summary]
    validated = []
    keys = {'topic', 'observation', 'evidence_ids', 'adjustment', 'verification'}
    for lesson in lessons:
        if not isinstance(lesson, dict) or set(lesson) != keys:
            raise ValueError('经验条目字段无效')
        for key in keys - {'evidence_ids'}:
            if not isinstance(lesson[key], str) or not lesson[key].strip():
                raise ValueError('经验说明、调整和验证条件不能为空')
            text.append(lesson[key])
        refs = lesson['evidence_ids']
        if not isinstance(refs, list) or not refs or any(not isinstance(ref, str) or ref not in allowed for ref in refs):
            raise ValueError('经验引用了不存在的历史或评估证据')
        validated.append(dict(lesson))
    if any(re.search(r'\d+(?:\.\d+)?\s*(?:%|％|个百分点|分(?:数)?)', value) for value in text):
        raise ValueError('Agent 总结只允许定性解释；数值统计由 Python 单独展示')
    return {'summary': summary.strip(), 'lessons': validated}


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
        prompt = render_prompt('weekend_review', context=json.dumps(context, ensure_ascii=False, allow_nan=False),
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
    cleanup = report.get('cleanup')
    if cleanup:
        lines[2:2] = [f"报告清理已完成：删除 {cleanup['deleted_count']} 个文件，保留起点 {cleanup['cutoff_date']}，本周起点 {cleanup['week_start']}。",
                      '清理清单：'+cleanup['manifest_path'], '']
    for row in report['evaluations']:
        values = [row['symbol']+'/'+row['horizon'], row.get('generated_at'),
            f"{row.get('anchor_date')} → {row.get('due_date')}", row['status'],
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
        original = history.get('original_thesis') or {}
        lines += [f'## {symbol} 原逻辑与变化', '',
            '首次入池逻辑：'+str(original.get('hypothesis') or '未知，缺少原始档案。'),
            '来源：'+str(history.get('original_thesis_source_path') or '未保存'),
            '开始跟踪：'+str(history.get('tracked_since') or '未知'), '']
        for row in history.get('previous_reports', []):
            lines += [f"- {row['generated_at']}：{cell(row.get('final_conclusion'))}；入池对照：{cell(row.get('entry_review'))}"]
        lines += ['- '+value for value in history['limitations']]
    lines += ['', '## 经验与下轮验证', '']
    for lesson in report['lessons']:
        lines += [f"- {lesson['topic']}：{lesson['observation']}",
                  f"  调整：{lesson['adjustment']}；验证：{lesson['verification']}；证据：{', '.join(lesson['evidence_ids'])}"]
    if not report['lessons']:
        lines += ['暂无可沉淀经验；不以空结论覆盖已有学习记录。']
    lines += ['', '## 局限与错误', ''] + ['- '+str(value) for value in report['limitations']+report['errors']]
    return '\n'.join(lines)+'\n'


def _publish(report, root, work):
    # Publication, rather than task start, is when these lessons become available.
    report['generated_at'] = datetime.now(ZONE).isoformat()
    day = report['as_of'][:10]
    destination = root/'复盘'/f'{day}.json'
    report['source_report'] = str(destination)
    report['artifact_path'] = str(work/'outcome.json')
    text = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    markdown = review_markdown(report)
    for path in [work/'outcome.json', destination, root/'复盘/latest.json', root/'full_analysis.json']:
        atomic_write_text(path, text)
    for path in [work/'outcome.md', destination.with_suffix('.md'), root/'复盘/latest.md', root/'full_analysis.md']:
        atomic_write_text(path, markdown)
    if report['ok'] and report['lessons']:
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
        print('[周末复盘] 先清理选股与个股历史报告',flush=True)
        report['cleanup'] = cleanup_analysis_reports(root)
        print(f"[周末复盘] 清理完成，删除 {report['cleanup']['deleted_count']} 个报告文件；开始复盘",flush=True)
        if report['cleanup']['skipped']:
            print(f"[周末复盘] {len(report['cleanup']['skipped'])} 个不可确认的报告文件未清理，详见 {report['cleanup']['manifest_path']}",flush=True)
        settings = resolve_agent_settings(args)
        port = price_port if price_port is not None else TusharePriceSeriesPort(client=_RecordingClient())
        context = build_review_input(root, as_of, price_port=port, work=work)
        context['cleanup'] = report['cleanup']
        context['limitations'].append('复盘样本来自清理后保留的报告：近一月的周一报告及本周个股报告，不代表全部历史预测。')
        context['snapshot_id'] = task_id
        save_base(work, 'review_context.json', context)
        report.update(evaluations=context['evaluations'], metrics=context['metrics'],
                      history=context['stocks'], limitations=context['limitations'], errors=context['errors'],
                      cutoff=context['cutoff'], latest_complete_session=context['latest_complete_session'], coverage=context['coverage'])
        if context['evaluations']:
            report.update(_research(context, work, settings['default_backend'], runtime or AgentRuntime()))
        else:
            report['summary'] = '尚无通过身份、结构和时点校验的历史预测，可能缺档或记录被排除；样本不足，本次未调用 Agent，不推断准确率或产业逻辑兑现。'
        incomplete = bool(context['errors'] or context['metrics']['unavailable_count'])
        report.update(ok=not incomplete, status='PARTIAL' if incomplete else 'SUCCESS')
        if not context['metrics']['matured_count']:
            report['limitations'].append('没有已到期且可评分的样本；本次只能做描述性对照，不能声称预测更准确。')
        if incomplete:
            report['limitations'].append('存在缺失真实价格或日历，复盘不完整，保留已有有效学习记录。')
            if context['metrics']['unavailable_count']:
                report['errors'].append(f"{context['metrics']['unavailable_count']} 条预测缺少真实日历或锚点/到期行情，未完成核验。")
    except Exception as exc:
        report['errors'].append(f'复盘失败：{type(exc).__name__}: {exc}')
        report.update(ok=False, status='FAILED')
    return _publish(report, root, work)
