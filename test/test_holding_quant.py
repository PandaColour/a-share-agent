from dataclasses import replace
from datetime import date, timedelta
import math

import numpy as np
import pytest

from src.research.tracking.snapshot_view import SymbolBarsView
from src.research.holding_quant import build_quantitative_outlook, render_holding_chart


def fixture_bars(n=100):
    dates = [(date(2025, 1, 1) + timedelta(days=i)).isoformat() for i in range(n)]
    close = (100 * np.exp(np.cumsum(np.sin(np.arange(n)) * .01))).tolist()
    return SymbolBarsView('TEST', dates, close, [v*1.01 for v in close],
                          [v*.99 for v in close], close, [1000]*n)


def future(bars):
    return [(date.fromisoformat(bars.dates[-1])+timedelta(days=i)).isoformat() for i in range(1,21)]


def test_baseline_math_and_scenario_geometry():
    bars = fixture_bars()
    result = build_quantitative_outlook(bars, future_dates=future(bars))
    sigma = float(np.std(np.diff(np.log(bars.close)), ddof=1))
    assert result['status'] == 'OK'
    assert result['sample_count'] == 100
    for name, n in [('week', 5), ('month', 20)]:
        h = result['horizons'][name]
        assert h['horizon_sessions'] == n
        assert h['due_date'] == future(bars)[n-1]
        assert h['point_return_pct'] == 0
        assert h['target_price'] == bars.close[-1]
        assert h['range_pct'] == pytest.approx([(math.exp(-sigma*math.sqrt(n))-1)*100, (math.exp(sigma*math.sqrt(n))-1)*100])
    assert len(result['projections']) == 20
    for p in result['projections']:
        assert p['low'] <= min(p['open'], p['close']) <= max(p['open'], p['close']) <= p['high']
        assert p['kind'] == 'scenario'


@pytest.mark.parametrize('field,value', [('high', float('nan')), ('close', float('inf')), ('open', -1), ('low', 10000)])
def test_rejects_invalid_ohlc(field, value):
    bars = fixture_bars()
    values = list(getattr(bars, field)); values[5] = value
    with pytest.raises(ValueError):
        build_quantitative_outlook(replace(bars, **{field:values}), future_dates=future(bars))


@pytest.mark.parametrize('mode', ['duplicate', 'earlier', 'short', 'malformed'])
def test_rejects_invalid_future_dates(mode):
    bars = fixture_bars(); dates = future(bars)
    if mode == 'duplicate': dates[1] = dates[0]
    if mode == 'earlier': dates[0] = bars.dates[-1]
    if mode == 'short': dates.pop()
    if mode == 'malformed': dates[1] = 'tomorrow'
    with pytest.raises(ValueError):
        build_quantitative_outlook(bars, future_dates=dates)


def test_insufficient_history_has_no_estimates():
    bars = fixture_bars(59)
    result = build_quantitative_outlook(bars, future_dates=future(bars))
    assert result['status'] == 'INSUFFICIENT'
    assert result['horizons'] == {}
    assert result['projections'] == []


def test_chart_writes_png(tmp_path):
    bars = fixture_bars()
    outlook = build_quantitative_outlook(bars, future_dates=future(bars))
    path = render_holding_chart(bars, outlook, tmp_path/'holding.png')
    assert path == str((tmp_path/'holding.png').resolve())
    assert (tmp_path/'holding.png').read_bytes().startswith(b'\x89PNG')


def test_walk_forward_diagnostic_uses_only_prior_returns():
    bars = fixture_bars(65)
    result = build_quantitative_outlook(bars, future_dates=future(bars))
    diagnostic = result['historical_diagnostic']
    assert diagnostic['week']['sample_count'] == 1
    assert diagnostic['month']['sample_count'] == 0
    expected = abs(bars.close[64]/bars.close[59]-1)*100
    assert diagnostic['week']['mean_absolute_return_error_pct'] == pytest.approx(expected)
    changed_future = [(date.fromisoformat(d)+timedelta(days=500)).isoformat() for d in future(bars)]
    other = build_quantitative_outlook(bars, future_dates=changed_future)
    assert other['daily_log_return_volatility'] == result['daily_log_return_volatility']
    assert other['historical_diagnostic'] == diagnostic


def test_rejects_misaligned_history_and_duplicate_dates():
    bars = fixture_bars()
    with pytest.raises(ValueError):
        build_quantitative_outlook(replace(bars, volume=[1]), future_dates=future(bars))
    dates = list(bars.dates); dates[1] = dates[0]
    with pytest.raises(ValueError):
        build_quantitative_outlook(replace(bars, dates=dates), future_dates=future(bars))


def test_rejects_finite_prices_whose_projected_range_overflows():
    bars = fixture_bars(60)
    prices = [1e307, 1e308] * 30
    bars = replace(bars, open=prices, high=prices, low=prices, close=prices)
    with pytest.raises(ValueError, match='finite'):
        build_quantitative_outlook(bars, future_dates=future(bars))


def test_chart_agent_endpoints_use_real_anchor_and_session_positions(tmp_path, monkeypatch):
    from matplotlib.figure import Figure
    captured = {}
    original = Figure.savefig

    def capture(fig, *args, **kwargs):
        captured['lines'] = [(line.get_label(), list(line.get_xdata()), list(line.get_ydata())) for line in fig.axes[0].lines]
        captured['labels'] = fig.axes[0].get_legend_handles_labels()[1]
        captured['segments'] = [segment for collection in fig.axes[0].collections if hasattr(collection, 'get_segments') for segment in collection.get_segments()]
        return original(fig, *args, **kwargs)

    monkeypatch.setattr(Figure, 'savefig', capture)
    bars = fixture_bars()
    outlook = build_quantitative_outlook(bars, future_dates=future(bars))
    original_projections = [dict(p) for p in outlook['projections']]
    path = render_holding_chart(bars, outlook, tmp_path/'agent.png', agent_outlooks={
        'week': {'predicted_return_pct': 5, 'range_pct': [1, 9]},
        'month': {'predicted_return_pct': -2, 'range_pct': [-8, 4]},
    })
    endpoints = [line for line in captured['lines'] if line[0].startswith('Agent ')]
    assert len(endpoints) == 2
    assert endpoints[0][1] == [94]
    assert endpoints[0][2] == pytest.approx([bars.close[-1]*1.05])
    assert endpoints[1][1] == [109]
    assert endpoints[1][2] == pytest.approx([bars.close[-1]*.98])
    intervals = [segment for segment in captured['segments'] if len(segment) == 2 and segment[0][0] == 94]
    assert any(np.allclose(segment[:, 1], [bars.close[-1]*1.01, bars.close[-1]*1.09]) for segment in intervals)
    assert all('uncalibrated' in line[0] for line in endpoints)
    assert outlook['projections'] == original_projections
    assert (tmp_path/'agent.png').read_bytes().startswith(b'\x89PNG')


@pytest.mark.parametrize('agent', [None, {}, [], {'week': None},
    {'week': {'predicted_return_pct': float('nan'), 'range_pct': [0, 5]}},
    {'week': {'predicted_return_pct': 1, 'range_pct': [5, 0]}},
    {'month': {'predicted_return_pct': -101, 'range_pct': [-110, 5]}},
    {'month': {'predicted_return_pct': 1e308, 'range_pct': [0, 1e308]}},
    {'week': {'predicted_return_pct': 1, 'range_pct': ['bad', 5]}}])
def test_chart_ignores_invalid_optional_agent_values(tmp_path, agent, monkeypatch):
    from matplotlib.figure import Figure
    original = Figure.savefig

    def ensure_no_agent(fig, *args, **kwargs):
        assert not any(label.startswith('Agent ') for label in fig.axes[0].get_legend_handles_labels()[1])
        return original(fig, *args, **kwargs)

    monkeypatch.setattr(Figure, 'savefig', ensure_no_agent)
    bars = fixture_bars()
    outlook = build_quantitative_outlook(bars, future_dates=future(bars))
    render_holding_chart(bars, outlook, tmp_path/'optional.png', agent_outlooks=agent)
    assert (tmp_path/'optional.png').read_bytes().startswith(b'\x89PNG')
