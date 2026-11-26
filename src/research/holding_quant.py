"""Independent holding baseline; consumes validated, actual adjusted daily bars only."""
from __future__ import annotations

from collections.abc import Mapping
from numbers import Real
from datetime import date
from pathlib import Path
import math

import numpy as np


LIMITATIONS = [
    '零对数漂移随机游走基线，不使用旧因子引擎，也不预测确定涨跌。',
    '区间为历史日对数收益样本标准差的±1倍平方根时间尺度，仅为示意范围，未经置信度校准。',
    '未来OHLC为模型情景可视化，不是真实行情；不包含涨跌停、停牌、交易成本或事件冲击。',
    '交易日期由调用方提供；本模块只验证日期格式、顺序及相对历史位置，不独立验证交易所日历。',
]


def _dates(values, label):
    try:
        parsed = [date.fromisoformat(str(v)) for v in values]
    except (ValueError, TypeError) as exc:
        raise ValueError(f'{label} must contain ISO dates') from exc
    if any(str(v) != p.isoformat() for v, p in zip(values, parsed)):
        raise ValueError(f'{label} must contain YYYY-MM-DD dates')
    if any(a >= b for a, b in zip(parsed, parsed[1:])):
        raise ValueError(f'{label} must be strictly increasing without duplicates')
    return parsed


def _validated_bars(bars):
    dates = _dates(bars.dates, 'historical dates')
    if not dates:
        raise ValueError('historical bars must not be empty')
    arrays = []
    for name in ('open', 'high', 'low', 'close', 'volume'):
        try:
            values = np.asarray(getattr(bars, name), dtype=float)
        except (TypeError, ValueError) as exc:
            raise ValueError(f'{name} must be numeric') from exc
        if values.ndim != 1 or len(values) != len(dates) or not np.isfinite(values).all():
            raise ValueError(f'{name} must be finite and match historical dates')
        if np.any(values < 0) or (name != 'volume' and np.any(values == 0)):
            raise ValueError(f'{name} contains invalid negative or zero prices')
        arrays.append(values)
    opening, high, low, closing, volume = arrays
    if np.any(low > np.minimum(opening, closing)) or np.any(high < np.maximum(opening, closing)) or np.any(low > high):
        raise ValueError('OHLC candle geometry is invalid')
    return dates, arrays


def _range(sigma, sessions):
    scale = sigma * math.sqrt(sessions)
    try:
        return [math.exp(-scale), math.exp(scale)]
    except OverflowError as exc:
        raise ValueError('historical volatility is too large to produce finite estimates') from exc


def _diagnostic(close):
    """Expanding-window forecast checks, using only closes before each target."""
    result = {}
    for label, horizon in (('week', 5), ('month', 20)):
        errors, covered = [], []
        for origin in range(59, len(close)-horizon):
            sigma = float(np.std(np.diff(np.log(close[:origin+1])), ddof=1))
            realized = float(close[origin+horizon]/close[origin])
            bounds = _range(sigma, horizon)
            errors.append(abs(realized-1)*100)
            covered.append(bounds[0] <= realized <= bounds[1])
        result[label] = {
            'sample_count': len(errors),
            'mean_absolute_return_error_pct': float(np.mean(errors)) if errors else None,
            'illustrative_range_hit_rate': float(np.mean(covered)) if covered else None,
            'note': '扩展窗口历史诊断；窗口重叠，命中率不是校准置信度。',
        }
    return result


def _validate_finite_output(value):
    """Reject overflow in derived prices, percentages, or diagnostic metrics."""
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError('quantitative estimates must remain finite; numeric overflow in historical scale')
    if isinstance(value, dict):
        for item in value.values():
            _validate_finite_output(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _validate_finite_output(item)


def build_quantitative_outlook(bars, *, future_dates):
    """Build a zero-log-drift baseline for 5 / 20 supplied exchange sessions."""
    dates, arrays = _validated_bars(bars)
    supplied = list(future_dates)
    future = _dates(supplied, 'future_dates')
    if len(future) != 20 or future[0] <= dates[-1]:
        raise ValueError('future_dates must contain exactly 20 sessions after the last historical bar')
    close = arrays[3]
    result = {
        'status': 'INSUFFICIENT' if len(close) < 60 else 'OK',
        'anchor': {'date': dates[-1].isoformat(), 'price': float(close[-1])},
        'method': 'zero_log_drift_random_walk_empirical_volatility',
        'method_description': '零对数漂移随机游走；中位情景价格保持最新前复权收盘价，历史对数收益样本标准差按交易日平方根缩放。',
        'sample_count': len(close), 'return_sample_count': len(close)-1,
        'horizons': {}, 'projections': [], 'limitations': list(LIMITATIONS),
    }
    if len(close) < 60:
        result['reason'] = '至少需要60根有效历史日K线。'
        return result
    sigma = float(np.std(np.diff(np.log(close)), ddof=1))
    anchor = float(close[-1])
    result['daily_log_return_volatility'] = sigma
    for name, sessions in (('week', 5), ('month', 20)):
        bounds = _range(sigma, sessions)
        result['horizons'][name] = {
            'status': 'OK', 'point_return_pct': 0.0,
            'range_pct': [(v-1)*100 for v in bounds],
            'target_price': anchor, 'target_range': [anchor*v for v in bounds],
            'due_date': supplied[sessions-1], 'horizon_sessions': sessions,
            'interval_kind': 'illustrative_one_sigma_not_calibrated',
        }
    for index, day in enumerate(supplied, 1):
        bounds = _range(sigma, index)
        result['projections'].append({
            'date': day, 'open': anchor, 'high': anchor*bounds[1],
            'low': anchor*bounds[0], 'close': anchor,
            'kind': 'scenario', 'horizon_sessions': index,
        })
    result['historical_diagnostic'] = _diagnostic(close)
    _validate_finite_output(result)
    return result


def _agent_endpoints(agent_outlooks, anchor):
    """Ignore incomplete/unsafe optional annotations rather than invent estimates."""
    if not isinstance(agent_outlooks, Mapping):
        return []
    endpoints = []
    for name, sessions in (('week', 5), ('month', 20)):
        value = agent_outlooks.get(name)
        if not isinstance(value, Mapping):
            continue
        interval = value.get('range_pct')
        if not isinstance(interval, (list, tuple)) or len(interval) != 2:
            continue
        returns = [value.get('predicted_return_pct'), *interval]
        if any(isinstance(v, bool) or not isinstance(v, Real) or not math.isfinite(v) for v in returns):
            continue
        point, lower, upper = returns
        if not -100 < lower <= point <= upper:
            continue
        prices = [anchor * (1 + float(v)/100) for v in returns]
        # Leave arithmetic headroom for Matplotlib autoscaling/tick generation.
        if any(v <= 0 or not math.isfinite(v*100) for v in prices):
            continue
        endpoints.append((name, sessions, *prices))
    return endpoints


def render_holding_chart(bars, quantitative, path, *, agent_outlooks=None):
    """Render real historical candles and expressly synthetic future scenarios."""
    _validated_bars(bars)
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle, Patch

    fig, ax = plt.subplots(figsize=(12, 5))
    history_count = min(len(bars.close), 90)
    start = len(bars.close)-history_count
    for i in range(history_count):
        o, h, l, c = (float(getattr(bars, key)[start+i]) for key in ('open', 'high', 'low', 'close'))
        color = '#ef232a' if c > o else '#14b143' if c < o else '#808080'
        ax.vlines(i, l, h, color=color, linewidth=.9)
        ax.add_patch(Rectangle((i-.3, min(o,c)), .6, max(abs(c-o), c*.0005), facecolor=color, edgecolor=color))
    projections = quantitative.get('projections', [])
    xs = list(range(history_count, history_count+len(projections)))
    if projections:
        ax.axvspan(history_count-.5, xs[-1]+.7, color='#edf1fa', alpha=.8)
        ax.fill_between(xs, [p['low'] for p in projections], [p['high'] for p in projections], color='#92a8d1', alpha=.2, label='Illustrative +/-1 sigma (not calibrated)')
        for x, p in zip(xs, projections):
            ax.vlines(x, p['low'], p['high'], color='#596fa2', linestyle='dotted', linewidth=.8)
            ax.add_patch(Rectangle((x-.3, p['close']*.9995), .6, p['close']*.001, facecolor='none', edgecolor='#596fa2', linestyle='dashed'))
        ax.plot(xs, [p['close'] for p in projections], '--', color='#596fa2', label='Future scenario; synthetic OHLC')
    endpoints = _agent_endpoints(agent_outlooks, float(bars.close[-1])) if projections else []
    for name, sessions, point, lower, upper in endpoints:
        x = history_count + sessions - 1
        color = '#a65c00' if name == 'week' else '#863b99'
        ax.vlines(x, lower, upper, color=color, linewidth=2, alpha=.9)
        ax.plot([x], [point], marker='D', markersize=7, linestyle='none', color=color,
                label=f'Agent {name} target / range (uncalibrated)')
        ax.annotate(f'Agent {name}', (x, point), xytext=(5, 8),
                    textcoords='offset points', fontsize=8, color=color)
    ax.axvline(history_count-.5, color='#525866', linestyle='--')
    all_dates = list(bars.dates[start:]) + [p['date'] for p in projections]
    ticks = list(range(0, len(all_dates), max(1, len(all_dates)//7)))
    ax.set_xticks(ticks, [all_dates[i] for i in ticks], rotation=25)
    ax.set_title(f'{bars.symbol}: historical adjusted OHLC | future model scenario')
    ax.set_ylabel('Adjusted price')
    ax.grid(alpha=.15)
    handles, labels = ax.get_legend_handles_labels()
    candle_legend = [Patch(color='#ef232a', label='Up: close > open'),
                     Patch(color='#14b143', label='Down: close < open'),
                     Patch(color='#808080', label='Flat: close = open')]
    ax.legend(handles=[*candle_legend, *handles], fontsize=8)
    if not projections:
        ax.text(.99, .97, 'INSUFFICIENT HISTORY: no scenario', transform=ax.transAxes, ha='right', va='top')
    fig.tight_layout()
    destination = Path(path).expanduser().resolve()
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        fig.savefig(destination, dpi=150, format='png')
    finally:
        plt.close(fig)
    return str(destination)
