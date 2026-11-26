"""Real closing quotes and arithmetic only; no research/Agent dependencies."""
from datetime import date, timedelta
import math

from src.utils.hold_stock_io import _shanghai_datetime, normalize_buy_flag, validate_stock_symbol


def fetch_tracking_quote(symbol, *, as_of=None, client=None):
    validate_stock_symbol(symbol)
    stamp = _shanghai_datetime(as_of)
    end = stamp.date() - timedelta(days=1 if stamp.hour < 16 else 0)
    if client is None:
        from src.research.tushare_data import TushareResearchClient
        client = TushareResearchClient()
    rows = client.query('daily', {'ts_code':symbol, 'start_date':(end-timedelta(days=370)).strftime('%Y%m%d'),
                                 'end_date':end.strftime('%Y%m%d')}, 'ts_code,trade_date,close')
    valid = []
    for row in rows:
        if row.get('ts_code') != symbol:
            continue
        day = date.fromisoformat(str(row['trade_date']))
        price = float(row['close'])
        if day <= end and math.isfinite(price) and price > 0:
            valid.append({'price':price,'date':day.isoformat(),'source':'tushare.daily'})
    if not valid:
        raise ValueError(f'{symbol} 在截止日 {end} 前无可用真实收盘行情')
    return max(valid,key=lambda quote:quote['date'])


def calculate_tracking_metrics(stock, quote=None):
    status = normalize_buy_flag(stock.get('buy_flag'))
    result = dict(stock, current_price=None, quote_date='', quote_source='', baseline_price=None,
                  start_date='', holding_days=None, profit=None, profit_percent=None,
                  return_label='持仓盈亏' if status=='buy' else '观察涨跌', note='行情缺失')
    start = stock.get('purchase_date') if status=='buy' else stock.get('watch_started_at')
    try:
        start_day = _shanghai_datetime(start).date() if start else None
    except (TypeError,ValueError):
        start_day = None
    if start_day is not None:
        result['start_date'] = start_day.isoformat()
    baseline = stock.get('cost') if status=='buy' else stock.get('watch_price')
    baseline_valid = not isinstance(baseline,bool) and isinstance(baseline,(int,float)) and math.isfinite(baseline) and baseline>0
    if baseline_valid:
        result['baseline_price'] = baseline
    if quote is None:
        return result
    price = quote['price']
    if isinstance(price,bool) or not isinstance(price,(int,float)) or not math.isfinite(price) or price<=0:
        raise ValueError('行情价格必须为大于零的有限数值')
    quote_day = date.fromisoformat(quote['date'])
    result.update(current_price=price,quote_date=quote['date'],quote_source=quote['source'])
    if not start:
        result['note'] = '缺少买入日期' if status=='buy' else '缺少观察起点，未计算涨跌'
        return result
    if start_day is None:
        result['note']='起点日期无效'
        return result
    if status=='buy' and start_day > quote_day:
        result['note']='起点之后尚无完整收盘行情'
        return result
    if not baseline_valid:
        result['note']='缺少有效实际成本' if status=='buy' else '未记录观察价，请点击更新观察点'
        return result
    if status=='watch':
        try:
            baseline_day=date.fromisoformat(stock['watch_quote_date'])
            if baseline_day > start_day or quote_day < baseline_day:
                raise ValueError('行情日期不匹配')
        except (KeyError,TypeError,ValueError):
            result['note']='观察基准行情日期缺失或晚于当前行情，请更新观察点'
            return result
    result.update(baseline_price=baseline, holding_days=max(0,(quote_day-start_day).days),
                  profit=price-baseline,profit_percent=(price/baseline-1)*100,
                  note='未复权价格变化；不含分红、费用及股数')
    if status=='watch':
        result['note']=f"观察点 {stock['watch_started_at']}，基准行情 {stock['watch_quote_date']}；"+result['note']
    return result


def collect_tracking_metrics(rows, *, as_of=None, quote_loader=None):
    quote_loader = quote_loader or fetch_tracking_quote
    result=[]
    for stock in rows:
        if normalize_buy_flag(stock.get('buy_flag')) not in {'watch','buy'}:
            continue
        quote=None
        try:
            quote=quote_loader(stock['symbol'],as_of=as_of)
            row=calculate_tracking_metrics(stock,quote)
        except Exception as exc:
            row=calculate_tracking_metrics(stock)
            row['note']=f'行情/计算失败：{exc}'
        result.append(row)
    return result
