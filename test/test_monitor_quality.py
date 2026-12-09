import pytest


def bar(time, close, *, high=None, volume=100, source='sina'):
    return {'id': f'q:{time}', 'time': time, 'close': close, 'open': close,
            'high': high or close, 'vol': volume, 'amount': None, 'source': source}


def context_for(previous, current, *, prior_close, label='高点卖出'):
    reference = bar('2026-12-03T15:00:00+08:00', prior_close)
    return {'quote': current, 'bars': [reference, previous, current],
            'evidence_ids': [r['id'] for r in (reference, previous, current)],
            'previous_monitor': {'as_of': previous['time'], 'quote': previous,
                                 'decision': {'label': label, 'reason': '高位转弱', 'evidence_ids': [previous['id']]}}}


def decision(context, label='下跌等待', **extra):
    return {'label': label, 'reason': '盘中判断', 'change': '回落后整理',
            'evidence_ids': context['evidence_ids'], **extra}


def test_prior_session_and_previous_bar_have_distinct_baselines():
    from src.research.monitor_quality import build_monitor_quality_context
    previous = bar('2026-12-04T11:25:00+08:00', 25.90)
    current = bar('2026-12-04T11:30:00+08:00', 26.31)
    quality = build_monitor_quality_context(context_for(previous, current, prior_close=26.36))
    comparisons = quality['price_comparisons']
    assert comparisons['previous_5m_close']['baseline'] == 25.90
    assert comparisons['previous_5m_close']['change_pct'] == pytest.approx(1.583, abs=0.001)
    assert comparisons['previous_session_close']['baseline'] == 26.36
    assert comparisons['previous_session_close']['change_pct'] == pytest.approx(-0.190, abs=0.001)


def test_weak_consolidation_cannot_clear_prior_sell_and_recovery_can():
    from src.research.monitor_quality import validate_monitor_quality
    previous = bar('2026-12-04T11:20:00+08:00', 145.65, high=147.2)
    weak = bar('2026-12-04T11:25:00+08:00', 145.62, volume=40)
    strong = bar(weak['time'], 148.31, volume=150)
    for current in (weak, strong):
        context = context_for(previous, current, prior_close=158.45)
        transition = {'from_label': '高点卖出', 'to_label': '下跌等待',
                      'reason': '收复前次卖出K线高点，原回落条件解除',
                      'evidence_ids': context['evidence_ids'], 'risk_resolution': 'prior_sell_high'}
        result = decision(context, transition=transition)
        if current is weak:
            with pytest.raises(ValueError, match='风险解除'):
                validate_monitor_quality(result, context)
            with pytest.raises(ValueError, match='transition'):
                validate_monitor_quality(decision(context), context)
        else:
            assert validate_monitor_quality(result, context) == result


def test_buy_entry_requires_confirmation_even_on_baseline():
    from src.research.monitor_quality import validate_monitor_quality
    context = context_for(bar('2026-12-04T11:25:00+08:00', 25.9),
                          bar('2026-12-04T11:30:00+08:00', 26.31, volume=150),
                          prior_close=26.36, label=None)
    with pytest.raises(ValueError, match='transition'):
        validate_monitor_quality(decision(context, '上升买入'), context)
    transition = {'from_label': None, 'to_label': '上升买入', 'reason': '本根较上一根放量回升',
                  'evidence_ids': context['evidence_ids'], 'buy_confirmation': 'price_and_volume'}
    result = decision(context, '上升买入', transition=transition)
    assert validate_monitor_quality(result, context) == result


@pytest.mark.parametrize('extra,error', [
    ({'reason': '现价26.31元，前收25.90元'}, '前收'),
    ({'reason': '成交量较前一分钟和前三分钟放大'}, '五分钟'),
    ({'reason': '成交量较前1分钟放大'}, '五分钟'),
    ({'reason': '前收盘价26.36元，现价26.31元，较前收上涨1.58%'}, '前收'),
    ({'price_claims': [{'reference': 'previous_session_close', 'baseline': 25.90, 'change_pct': 1.58}]}, '基准'),
])
def test_market_wording_rejects_mixed_baselines(extra, error):
    from src.research.monitor_quality import validate_monitor_quality
    context = context_for(bar('2026-12-04T11:25:00+08:00', 25.90),
                          bar('2026-12-04T11:30:00+08:00', 26.31),
                          prior_close=26.36, label='下跌等待')
    with pytest.raises(ValueError, match=error):
        validate_monitor_quality(decision(context, **extra), context)


def test_basic_validation_preserves_quality_payload():
    from src.research.intraday_state import validate_decision
    result = {'label': '下跌等待', 'reason': '风险解除后观察', 'change': '已恢复',
              'evidence_ids': ['quote'], 'transition': {'risk_resolution': 'prior_sell_high'},
              'price_claims': []}
    assert validate_decision(result, {'quote'}) == result


def test_first_monitor_carries_daily_sell_risk_until_recovery():
    from src.research.monitor_quality import build_monitor_quality_context, validate_monitor_quality
    context = context_for(bar('2026-12-04T11:25:00+08:00', 25.90),
                          bar('2026-12-04T11:30:00+08:00', 26.40),
                          prior_close=26.36, label=None)
    context['daily'] = {'id': 'daily', 'final_conclusion': {'label': '高点卖出', 'reason': '高位回落'}}
    context['evidence_ids'].append('daily')
    quality = build_monitor_quality_context(context)
    assert quality['previous_label'] is None
    assert quality['prior_sell']['origin'] == 'daily_report'
    with pytest.raises(ValueError, match='transition'):
        validate_monitor_quality(decision(context), context)
    transition = {'from_label': None, 'to_label': '下跌等待',
                  'reason': '收复上一交易日收盘位置，日级高位回落风险缓和',
                  'evidence_ids': context['evidence_ids'], 'risk_resolution': 'previous_session_close'}
    result = decision(context, transition=transition)
    assert validate_monitor_quality(result, context) == result


def test_new_event_with_confirmed_market_reaction_can_clear_sell_before_prior_high():
    from src.research.monitor_quality import validate_monitor_quality
    previous = bar('2026-12-04T11:20:00+08:00', 145.65, high=147.20)
    current = bar('2026-12-04T11:30:00+08:00', 146.30, volume=150)
    context = context_for(previous, current, prior_close=158.45)
    last = bar('2026-12-04T11:25:00+08:00', 145.71, high=145.90, volume=100)
    context['bars'].append(last)
    context['evidence_ids'].extend([last['id'], 'news:resolution'])
    context['events'] = {'news': [{'id': 'news:resolution', 'new_since_previous_monitor': True,
                                  'title': '监管部门宣布取消新增限制',
                                  'published_at': '2026-12-04T11:21:00+08:00',
                                  'observed_at': '2026-12-04T11:29:00+08:00'}]}
    transition = {'from_label': '高点卖出', 'to_label': '下跌等待',
                  'reason': '新增限制已正式取消，且股价放量突破上一根高点',
                  'evidence_ids': context['evidence_ids'],
                  'risk_resolution': 'new_evidence_with_recovery'}
    result = decision(context, transition=transition)
    assert validate_monitor_quality(result, context) == result
    context['events']['news'][0]['new_since_previous_monitor'] = False
    with pytest.raises(ValueError, match='风险解除'):
        validate_monitor_quality(result, context)


def test_activity_comparisons_align_sources_and_keep_snapshot_vwap_separate():
    from src.research.monitor_quality import build_monitor_quality_context
    current = bar('2026-12-04T11:30:00+08:00', 26.31)
    previous = bar('2026-12-04T11:25:00+08:00', 25.90)
    yesterday = bar('2026-12-03T15:00:00+08:00', 26.36)
    context = {
        'quote': current, 'as_of': '2026-12-04T11:30:15+08:00',
        'activity': {
            'id': 'activity',
            'sources': {
                'sina': {'bars': [yesterday, previous, current]},
                'tencent': {'snapshot': {'time': '2026-12-04T11:30:10+08:00',
                                           'source': '腾讯盘口', 'price': 26.32, 'session_vwap': 26.11,
                                           'status': 'current'}},
            },
        },
    }
    quality = build_monitor_quality_context(context)
    assert quality['price_comparisons']['previous_session_close']['evidence_id'] == 'activity'
    assert 'session_vwap' not in quality['price_comparisons']
    comparison = quality['price_comparisons']['snapshot_session_vwap:tencent']
    assert comparison['baseline'] == 26.11
    assert comparison['change_pct'] == pytest.approx(0.80429, abs=0.00001)
    assert comparison['time'] == '2026-12-04T11:30:10+08:00'


@pytest.mark.parametrize('label', ['高点卖出', '上升买入'])
def test_previous_intraday_label_does_not_cross_sessions(label):
    from src.research.monitor_quality import build_monitor_quality_context, validate_monitor_quality
    context = context_for(bar('2026-12-03T14:55:00+08:00', 26.0),
                          bar('2026-12-04T09:35:00+08:00', 25.90),
                          prior_close=26.36, label=label)
    context['previous_risk_monitor'] = context['previous_monitor']
    assert build_monitor_quality_context(context)['previous_label'] is None
    assert validate_monitor_quality(decision(context), context) == decision(context)
    with pytest.raises(ValueError, match='transition'):
        validate_monitor_quality(decision(context, '上升买入'), context)


@pytest.mark.parametrize('extra', [
    {'published_at': '2026-12-04T11:19:00+08:00'},
    {'observed_at': '2026-12-04T11:31:00+08:00'},
    {'duplicate_of': 'old:story'},
    {'original_published_at': '2026-12-04T11:18:00+08:00'},
    {'published_at': None},
])
def test_stale_or_unobservable_news_cannot_release_sell(extra):
    from src.research.monitor_quality import validate_monitor_quality
    previous = bar('2026-12-04T11:20:00+08:00', 145.65, high=147.20)
    current = bar('2026-12-04T11:30:00+08:00', 146.30, volume=150)
    context = context_for(previous, current, prior_close=158.45)
    last = bar('2026-12-04T11:25:00+08:00', 145.71, high=145.90)
    context['bars'].append(last)
    context['evidence_ids'].extend([last['id'], 'news:story'])
    context['events'] = {'news': [{
        'id': 'news:story', 'new_since_previous_monitor': True,
        'published_at': '2026-12-04T11:21:00+08:00',
        'observed_at': '2026-12-04T11:29:00+08:00',
    } | extra]}
    transition = {'from_label': '高点卖出', 'to_label': '下跌等待',
                  'reason': '新增限制取消且放量突破上一根高点',
                  'evidence_ids': context['evidence_ids'],
                  'risk_resolution': 'new_evidence_with_recovery'}
    with pytest.raises(ValueError, match='风险解除'):
        validate_monitor_quality(decision(context, transition=transition), context)


@pytest.mark.parametrize('reason,claims,error', [
    ('较上一根五分钟收盘上涨99%', [], '涨跌幅'),
    ('跌幅99%（相对前收）', [], '涨跌幅'),
    ('较上一根五分钟收盘上涨1.58%', [], 'price_claims'),
    ('较上一根五分钟收盘上涨1.58%', [
        {'reference': 'previous_5m_close', 'baseline': 25.9, 'change_pct': 1.58}], None),
    ('股价下跌0.19%（相对前收）', [
        {'reference': 'previous_session_close', 'baseline': 26.36, 'change_pct': -0.19}], None),
    ('成交量较上一根五分钟收盘区间上涨99%，价位处于90%分位', [], None),
])
def test_price_return_prose_needs_canonical_claim(reason, claims, error):
    from src.research.monitor_quality import validate_monitor_quality
    context = context_for(bar('2026-12-04T11:25:00+08:00', 25.90),
                          bar('2026-12-04T11:30:00+08:00', 26.31),
                          prior_close=26.36, label='下跌等待')
    result = decision(context, reason=reason, price_claims=claims)
    if error:
        with pytest.raises(ValueError, match=error):
            validate_monitor_quality(result, context)
    else:
        assert validate_monitor_quality(result, context) == result


@pytest.mark.parametrize('reason,error', [
    ('较163.58高点回落11.0%', '比较基准'),
    ('较大盘弱1.2个百分点，未来一周预期上涨5%', None),
    ('成交量较前一根下跌99%，相对大盘跑输1.2个百分点', None),
])
def test_other_percentage_references_are_not_treated_as_previous_close(reason, error):
    from src.research.monitor_quality import validate_monitor_quality
    context = context_for(bar('2026-12-04T11:25:00+08:00', 25.90),
                          bar('2026-12-04T11:30:00+08:00', 26.31),
                          prior_close=26.36, label='下跌等待')
    result = decision(context, reason=reason, price_claims=[])
    if error:
        with pytest.raises(ValueError, match=error):
            validate_monitor_quality(result, context)
    else:
        assert validate_monitor_quality(result, context) == result
