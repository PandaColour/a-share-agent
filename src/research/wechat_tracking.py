"""Auditable tracking returns from one frozen price series, never agent prose."""
from datetime import datetime
import math
from zoneinfo import ZoneInfo

ZONE = ZoneInfo('Asia/Shanghai')


def _stamp(value):
    stamp = datetime.fromisoformat(value)
    return stamp.replace(tzinfo=ZONE) if stamp.tzinfo is None else stamp.astimezone(ZONE)


def _price(value):
    return type(value) in (int, float) and math.isfinite(value) and value > 0


def tracking_summary(pool_row, report, snapshot=None):
    result = dict(status='UNAVAILABLE', start_date=None, baseline_date=None, baseline_price=None,
                  quote_date=None, quote_price=None, return_pct=None,
                  note='跟踪起点或同口径行情缺失，暂不可计算')
    try:
        origin = pool_row.get('entry_origin') or {}
        admission = pool_row.get('first_selected_at') or origin.get('entered_at')
        start = pool_row.get('analysis_tracking_started_at') or admission
        if not start:
            return result
        started = _stamp(start)
        # A re-admission after sell begins a new cycle, even for legacy stale metadata.
        if admission:
            started = max(started, _stamp(admission))
        result['start_date'] = started.date().isoformat()
        generated = _stamp(report['generated_at'])
        if started > generated or not isinstance(snapshot, dict) or snapshot.get('data_identity') != 'real':
            return result
        if not report.get('snapshot_id') or snapshot.get('snapshot_id') != report['snapshot_id']:
            return result
        symbol = pool_row['symbol']
        stock = next(row for row in report['stocks'] if row['symbol'] == symbol)
        reference = (stock.get('holding_analysis') or {}).get('forecast_reference') or {}
        bars = snapshot['bars'][symbol]
        if bars.get('symbol') != symbol or len(bars['dates']) != len(bars['close']):
            return result
        points = list(zip(bars['dates'], bars['close']))
        dates = [day for day, _ in points]
        if dates != sorted(set(dates)) or not all(_price(price) for _, price in points):
            return result
        closes = [(_stamp(day+'T15:00:00+08:00'), price) for day, price in points]
        before = [(stamp, price) for stamp, price in closes if stamp <= started]
        available = [(stamp, price) for stamp, price in closes if stamp <= generated]
        if not before or not available:
            return result
        baseline_at, baseline = before[-1]
        quote_at, quote = available[-1]
        if (quote_at.date().isoformat() != reference.get('date') or not _price(reference.get('price'))
                or not math.isclose(quote, reference['price'], rel_tol=1e-8)):
            return result
        result.update(status='AVAILABLE', baseline_date=baseline_at.date().isoformat(),
                      baseline_price=baseline, quote_date=quote_at.date().isoformat(), quote_price=quote,
                      return_pct=(quote/baseline-1)*100,
                      note='按跟踪起点前最近完整收盘至报告最新收盘、同份复权行情计算；不是实际成交收益')
    except (KeyError, TypeError, ValueError, AttributeError, StopIteration):
        pass
    return result


def tracking_labels(source):
    metrics = source.get('tracking_performance') or {}
    start = metrics.get('start_date')
    value = metrics.get('return_pct')
    valid = metrics.get('status') == 'AVAILABLE' and type(value) in (int, float) and math.isfinite(value)
    return (f'开始跟踪\n{start}' if start else '跟踪日期未记录',
            f'跟踪涨跌 {value:+.2f}%' if valid else '跟踪涨跌 暂不可计算',
            '#C62828' if valid and value > 0 else '#008060' if valid and value < 0 else '#697582')
