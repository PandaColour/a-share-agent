"""Build dated price comparisons and validate evidence for monitor signal changes."""
from datetime import timedelta
import math
import re

from src.research.intraday_state import LABELS, local_time
from src.research.market_microstructure import vwap_metrics

SELL = '高点卖出'
BUY = '上升买入'
_SINGLE_MINUTE = re.compile(
    r'(?:前|上|近|过去|最近|较|该|本)\s*[一二三四1234]\s*(?:个)?分钟|'
    r'(?:一|1)分钟\s*(?:K\s*线|线|量能|成交[量额])',
    re.I,
)
_NUMBER = r'([+-]?\d+(?:\.\d+)?)'
_PRIOR_CLOSE = r'(?:前收(?:盘价|盘)?|昨收(?:盘价|盘)?|(?:昨日|上一交易日)收盘(?:价)?)'
_CLOSE_PRICE = re.compile(_PRIOR_CLOSE + r'\s*(?:为|是|[:：=（(])?\s*' + _NUMBER + r'(?!\s*[%％]|[\d.])')
_REFERENCES = (
    ('previous_session_close', re.compile(_PRIOR_CLOSE)),
    ('previous_5m_close', re.compile(r'(?:上一根|前一根|上根)(?:\s*(?:五|5)分钟)?(?:\s*K线)?(?:的)?(?:收盘(?:价)?|末价)?')),
    ('current_5m_open', re.compile(r'(?:本根|当前根|本\s*(?:五|5)分钟)(?:\s*K线)?')),
    ('session_vwap', re.compile(r'当日均价|日内均价')),
)
_RETURN = re.compile(
    r'(?:上涨|上升|涨幅|跌幅|涨跌幅|下跌|下降|回落|下挫|走低|走高|涨|跌|高于|低于|跑输|跑赢)'
    r'(?:约|为|达|至|了|超过|近|收窄至|扩大至)*\s*' + _NUMBER + r'\s*[%％](?!\s*(?:分位|区间|以内))',
)
_SIGNED_RETURN = re.compile(r'(?<![\d.])([+-]\d+(?:\.\d+)?)\s*[%％](?!\s*(?:分位|区间|以内))')
_CLOSE_SIGN = re.compile(r'^(?:下跌|下降|跌|回落|下挫|走低|低于|跑输)')
_NON_PRICE = re.compile(r'成交量|成交额|换手(?:率)?|量比|资金(?:流[入出])?|活跃度|成交笔数|盘口|挂单|沪指|大盘|指数|振幅|量能|营收|收入|利润|需求|订单|估值|风险|概率|置信度|产量|出货量')
_FORECAST = re.compile(r'未来|预期|预测|预计|预估|目标收益|预计收益')
_PRICE = re.compile(r'股票价格|股价|现价|末价|价格|收盘价|开盘价')
_RECLAIM_LEVELS = ('prior_sell_high', 'session_vwap', 'previous_session_close')


def _finite(value):
    try:
        result = float(value) if not isinstance(value, bool) else math.nan
    except (ValueError, TypeError):
        return None
    return result if math.isfinite(result) else None


def _time(row):
    try:
        return local_time(row['time']) if row.get('time') else None
    except (ValueError, TypeError):
        return None


def _comparison(close, baseline, evidence_id, *, time=None, source=None):
    level = _finite(baseline)
    return {
        'observed_price': close,
        'baseline': level,
        'change_pct': round((close / level - 1) * 100, 6)
        if close is not None and level is not None and level > 0 else None,
        'evidence_id': evidence_id,
        'time': time,
        'source': source,
    }


def _price_bars(context, quote, cutoff):
    activity = context.get('activity') or {}
    sources = activity.get('sources') or {}
    rows = {stamp: (row, row.get('id')) for row in context.get('bars', [])
            if row.get('source') == quote.get('source') and (stamp := _time(row)) and stamp <= cutoff}
    activity_source = {}
    for source in sources.values():
        latest = source.get('latest_bar') or {}
        source_rows = [*source.get('bars', []), latest, source.get('previous_session_close') or {}]
        for row in source_rows:
            stamp = _time(row)
            if stamp and stamp <= cutoff and row.get('source') == quote.get('source'):
                rows.setdefault(stamp, (row, activity.get('id')))
                if stamp == cutoff:
                    activity_source = source
    rows[cutoff] = (quote, quote.get('id'))
    return rows, activity_source


def _same_session_monitor(monitor, cutoff):
    quote_time = _time(monitor.get('quote') or {})
    stamp = quote_time or _time({'time': monitor.get('as_of')})
    return bool(cutoff and stamp and stamp.date() == cutoff.date() and stamp < cutoff)


def _risk_origin(context, previous, cutoff):
    risk_monitor = previous if (previous.get('decision') or {}).get('label') == SELL else (
        context.get('previous_risk_monitor') or {}
    )
    decision = risk_monitor.get('decision') or {}
    if decision.get('label') == SELL and _same_session_monitor(risk_monitor, cutoff):
        quote = risk_monitor.get('quote') or {}
        return ({
            'origin': 'intraday_monitor',
            'as_of': risk_monitor.get('as_of') or quote.get('time'),
            'reason': decision.get('reason'),
            'close': quote.get('close'),
            'high': quote.get('high'),
            'evidence_ids': decision.get('evidence_ids', []),
        }, quote)
    daily = context.get('daily') or {}
    conclusion = daily.get('final_conclusion') or {}
    label = conclusion.get('label') if isinstance(conclusion, dict) else conclusion
    if not (previous.get('decision') or {}).get('label') and label == SELL:
        return ({
            'origin': 'daily_report',
            'as_of': daily.get('generated_at'),
            'reason': conclusion.get('reason') if isinstance(conclusion, dict) else None,
            'evidence_ids': [daily['id']] if daily.get('id') else [],
        }, {})
    return None, {}


def build_monitor_quality_context(context):
    """Use only time-aligned inputs, giving previous-bar and prior-session prices distinct names."""
    quote = context.get('quote') or {}
    cutoff = _time(quote)
    previous = context.get('previous_monitor') or {}
    if not _same_session_monitor(previous, cutoff):
        previous = {}
    previous_decision = previous.get('decision') or {}
    prior_label = previous_decision.get('label')
    prior_sell, prior_quote = _risk_origin(context, previous, cutoff)
    quality = {
        'period_minutes': 5,
        'previous_label': prior_label,
        'prior_sell': prior_sell,
        'price_comparisons': {},
        'volume_vs_previous_5m_bar': None,
    }
    if cutoff is None:
        return quality

    rows, activity_source = _price_bars(context, quote, cutoff)
    prev_slot = cutoff - timedelta(minutes=5)
    if (cutoff.hour, cutoff.minute) == (13, 5):
        prev_slot = cutoff.replace(hour=11, minute=30)
    previous_bar, previous_id = rows.get(prev_slot, ({}, None))
    last_session = max((stamp.date() for stamp in rows if stamp.date() < cutoff.date()), default=None)
    prior_close_slot = cutoff.replace(hour=15, minute=0).replace(
        year=last_session.year, month=last_session.month, day=last_session.day,
    ) if last_session else None
    yesterday_bar, yesterday_id = rows.get(prior_close_slot, ({}, None))
    close = _finite(quote.get('close'))
    comparisons = quality['price_comparisons']
    comparisons['current_5m_open'] = _comparison(
        close, quote.get('open'), quote.get('id'), time=quote.get('time'), source=quote.get('source'),
    )
    comparisons['previous_5m_close'] = _comparison(
        close, previous_bar.get('close'), previous_id, time=previous_bar.get('time'), source=previous_bar.get('source'),
    )
    comparisons['previous_5m_high'] = _comparison(
        close, previous_bar.get('high'), previous_id, time=previous_bar.get('time'), source=previous_bar.get('source'),
    )
    comparisons['previous_session_close'] = _comparison(
        close, yesterday_bar.get('close'), yesterday_id, time=yesterday_bar.get('time'), source=yesterday_bar.get('source'),
    )
    daily = context.get('daily') or {}
    # A daily report can use adjusted prices or be stale. Display it under its actual date.
    daily_date = str(daily.get('last_bar_date') or '')
    if daily_date and daily_date < cutoff.date().isoformat():
        comparisons['daily_report_close'] = _comparison(
            close, daily.get('reference_close'), daily.get('id'), time=daily_date, source='日级报告参考价',
        )
    prior_stamp = _time(prior_quote)
    if prior_stamp and prior_stamp < cutoff:
        comparisons['prior_sell_high'] = _comparison(
            close, prior_quote.get('high'), prior_quote.get('id'), time=prior_quote.get('time'),
            source=prior_quote.get('source'),
        )
    activity = context.get('activity') or {}
    vwap = (activity_source.get('metrics') or {}).get('vwap') or {}
    vwap_id = activity.get('id')
    if _time({'time': vwap.get('end')}) != cutoff:
        session_rows = [row for stamp, (row, _) in rows.items() if stamp.date() == cutoff.date()
                        and 'vol' in row and row.get('amount') is not None]
        vwap = vwap_metrics(session_rows) if len(session_rows) == sum(
            stamp.date() == cutoff.date() for stamp in rows
        ) else {}
        vwap_id = quote.get('id')
    if vwap.get('vwap') is not None:
        key = 'session_vwap' if vwap['scope'] == 'session' else 'available_window_vwap'
        comparisons[key] = _comparison(
            close, vwap['vwap'], vwap_id, time=vwap.get('end'), source=quote.get('source'),
        ) | {'start': vwap.get('start'), 'bar_count': vwap.get('bars')}
    as_of = _time({'time': context.get('as_of')}) or cutoff
    for name, source in (activity.get('sources') or {}).items():
        snapshot = source.get('snapshot') or {}
        snapshot_time = _time(snapshot)
        if (snapshot.get('status') == 'current' and snapshot_time and snapshot_time.date() == cutoff.date()
                and timedelta(0) <= as_of - snapshot_time <= timedelta(minutes=5)
                and _finite(snapshot.get('session_vwap'))):
            comparisons[f'snapshot_session_vwap:{name}'] = _comparison(
                _finite(snapshot.get('price')), snapshot['session_vwap'], activity.get('id'),
                time=snapshot['time'], source=snapshot.get('source'),
            )

    prior_volume = _finite(previous_bar.get('vol'))
    volume = _finite(quote.get('vol'))
    if prior_volume and volume is not None:
        quality['volume_vs_previous_5m_bar'] = round(volume / prior_volume, 6)
    elif (activity_source.get('metrics') or {}).get('bar_time') == quote.get('time'):
        quality['volume_vs_previous_5m_bar'] = (activity_source.get('metrics') or {}).get('volume_vs_previous')
        if comparisons['previous_5m_close']['baseline'] is None:
            # A volume ratio alone cannot establish a price comparison.
            quality['volume_vs_previous_5m_bar'] = None
    return quality


def _assert_value(actual, expected, message, *, tolerance=0.015):
    actual = _finite(actual)
    if actual is None or expected is None or abs(actual - expected) > tolerance:
        raise ValueError(f'{message}，预期 {expected}')


def _price_returns(text):
    for clause in re.split(r'[，。；！？;!?\n]|(?<!\d),(?!\d)', text):
        refs = [(match.start(), key) for key, pattern in _REFERENCES for match in pattern.finditer(clause)]
        returns = list(_RETURN.finditer(clause))
        returns.extend(match for match in _SIGNED_RETURN.finditer(clause)
                       if not any(other.start() <= match.start() < other.end() for other in returns))
        for match in returns:
            if clause[match.end():].lstrip().startswith(('分位', '位于', '百分点')):
                continue
            prefix = clause[:match.start()]
            if _FORECAST.search(prefix):
                continue
            subjects = [(item.start(), is_price) for pattern, is_price in ((_PRICE, True), (_NON_PRICE, False))
                        for item in pattern.finditer(prefix)]
            if subjects and not max(subjects)[1]:
                continue
            if not refs and not subjects and not _RETURN.match(match[0]):
                continue
            if not refs:
                raise ValueError('正文价格涨跌幅缺少可核验的比较基准，请明确使用宿主已提供的前收、五分钟收盘或均价等对照')
            reference = min(refs, key=lambda ref: abs(ref[0] - match.start()))[1]
            if reference == 'session_vwap':
                for source_name, source in (('腾讯', 'tencent'), ('同花顺', 'ths'), ('新浪', 'sina')):
                    if source_name + '盘口' in clause:
                        reference = f'snapshot_session_vwap:{source}'
                        break
            value = float(match[1])
            yield reference, -abs(value) if _CLOSE_SIGN.match(match[0]) else value


def _validate_price_claims(decision, quality, texts):
    comparisons = quality['price_comparisons']
    previous_close = comparisons.get('previous_session_close', {})
    price_returns = []
    for text in texts:
        if _SINGLE_MINUTE.search(text):
            raise ValueError('五分钟 K 线不能描述为一/三分钟等周期，请改用上一根或前三根五分钟 K 线')
        for match in _CLOSE_PRICE.finditer(text):
            _assert_value(match[1], previous_close.get('baseline'), '前收只能引用上一交易日收盘价', tolerance=0.005001)
        for reference, value in _price_returns(text):
            name = '相对前收' if reference == 'previous_session_close' else reference
            _assert_value(value, comparisons.get(reference, {}).get('change_pct'), f'{name} 涨跌幅与宿主计算不符')
            price_returns.append((reference, value))
    claims = decision.get('price_claims', [])
    if not isinstance(claims, list):
        raise ValueError('price_claims 必须是价格比较列表')
    for claim in claims:
        if not isinstance(claim, dict) or not isinstance(claim.get('reference'), str):
            raise ValueError('price_claims 缺少有效 reference')
        reference = comparisons.get(claim['reference'], {})
        _assert_value(claim.get('baseline'), reference.get('baseline'), f'{claim["reference"]} 价格基准不符', tolerance=0.005001)
        _assert_value(claim.get('change_pct'), reference.get('change_pct'), f'{claim["reference"]} 涨跌幅不符')
    for reference, value in price_returns:
        if not any(claim['reference'] == reference and abs(float(claim['change_pct']) - value) <= 0.015 for claim in claims):
            raise ValueError(f'正文价格涨跌幅须附对应 price_claims：{reference}')


def _fresh_risk_news(context, refs, prior_sell):
    risk_time = _time({'time': prior_sell.get('as_of')})
    cutoff = _time({'time': context.get('as_of')}) or _time(context.get('quote') or {})
    if not (risk_time and cutoff):
        return False
    seen = set(context.get('seen_event_ids') or [])
    news = (context.get('events') or {}).get('news', [])
    tracked_fields = ('event_cluster_id', 'content_hash', 'url')
    old_keys = {(field, item[field]) for item in news
                if item.get('id') in seen or item.get('new_since_previous_monitor') is False
                for field in tracked_fields if isinstance(item.get(field), str) and item[field]}
    for event in news:
        identifier = event.get('id')
        if (identifier not in refs or identifier in seen or event.get('new_since_previous_monitor') is not True
                or event.get('duplicate_of') or event.get('is_duplicate') or event.get('is_repost')
                or any(isinstance(event.get(field), str) and (field, event[field]) in old_keys
                       for field in tracked_fields)
                or any(source.get('id') in seen for source in event.get('duplicate_sources', []) if isinstance(source, dict))):
            continue
        published = _time({'time': event.get('published_at')})
        clocks = [event[key] for key in ('available_at', 'observed_at', 'collected_at') if event.get(key)]
        available = [_time({'time': value}) for value in clocks]
        original = _time({'time': event.get('original_published_at')}) if event.get('original_published_at') else published
        if (published and original and available and all(available)
                and risk_time < original <= published <= min(available) <= max(available) <= cutoff):
            return True
    return False


def _validate_transition(decision, context, quality):
    label = decision['label']
    previous_label = quality['previous_label']
    prior_sell = quality.get('prior_sell') or {}
    exiting_sell = bool(prior_sell) and label != SELL
    entering_buy = previous_label != BUY and label == BUY
    transition = decision.get('transition')
    if transition is None and not (exiting_sell or entering_buy):
        return ''
    if not isinstance(transition, dict) or not {'from_label', 'to_label'} <= transition.keys():
        raise ValueError('变更关键状态时须提供 transition，包括上轮/本轮标签、变化理由和证据')
    if transition['from_label'] != previous_label or transition['to_label'] != label or label not in LABELS:
        raise ValueError('transition 的起止标签必须对应上轮有效结论和本轮结论')
    reason = transition.get('reason')
    if not isinstance(reason, str) or not reason.strip() or len(reason) > 500:
        raise ValueError('transition.reason 须说明原有风险何以解除或出现何种具体转强，限500字')

    quote = context.get('quote') or {}
    refs = transition.get('evidence_ids')
    if (not isinstance(refs, list) or quote.get('id') not in refs
            or any(not isinstance(ref, str) or ref not in decision['evidence_ids'] for ref in refs)):
        raise ValueError('transition.evidence_ids 必须引用本轮 K 线及用于说明变化的已引用证据')
    comparisons = quality['price_comparisons']

    def above(key):
        item = comparisons.get(key, {})
        return bool((item.get('change_pct') or 0) > 0 and item.get('evidence_id') in refs)

    def reclaim(key):
        if key not in _RECLAIM_LEVELS or not above(key):
            return False
        prior_close = _finite(prior_sell.get('close'))
        if prior_close is None:
            previous_bar = comparisons.get('previous_5m_close', {})
            prior_close = previous_bar.get('baseline') if previous_bar.get('evidence_id') in refs else None
        baseline = comparisons[key]['baseline']
        return prior_close is not None and prior_close <= baseline

    ratio = quality['volume_vs_previous_5m_bar']
    prior_close = _finite(prior_sell.get('close'))
    current_close = _finite(quote.get('close'))
    if exiting_sell:
        if prior_sell['origin'] == 'daily_report' and not set(prior_sell['evidence_ids']).intersection(refs):
            raise ValueError('日级高点卖出的风险解除须同时引用日级报告与本轮证据')
        choice = transition.get('risk_resolution')
        event_recovery = (
            choice == 'new_evidence_with_recovery'
            and (ratio or 0) > 1
            and above('previous_5m_high')
            and (prior_close is None or current_close > prior_close)
            and _fresh_risk_news(context, refs, prior_sell)
        )
        if not (reclaim(choice) or event_recovery):
            raise ValueError('退出高点卖出须核验风险解除：收复有效价位，或有新事实且股价放量突破上一根高点；缩量弱反抽不足')
    if entering_buy:
        choice = transition.get('buy_confirmation')
        if choice == 'price_and_volume':
            confirmed = above('previous_5m_close') and (ratio or 0) > 1
        else:
            confirmed = choice in _RECLAIM_LEVELS and above(choice) and above('previous_5m_close')
        if not confirmed:
            raise ValueError('进入上升买入须有可核验转强：本根较上根放量回升，或站上有效基准且本根继续走强')
    return reason


def validate_monitor_quality(decision, context):
    """Reject unsupported transitions or misstated market comparisons before publishing."""
    quality = context.get('monitor_quality') or build_monitor_quality_context(context)
    transition_reason = _validate_transition(decision, context, quality)
    _validate_price_claims(decision, quality, [decision['reason'], decision['change'], transition_reason])
    return decision
