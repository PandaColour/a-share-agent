"""On-demand latest prices and arithmetic; no Agent calls."""
from datetime import date
import math

from src.utils.hold_stock_io import _shanghai_datetime, normalize_buy_flag, validate_stock_symbol


def fetch_tracking_quote(symbol, *, as_of=None, client=None):
    from src.research.tracking_quotes import fetch_tracking_quotes
    quote = fetch_tracking_quotes([symbol], as_of=as_of, client=client)[symbol]
    if isinstance(quote, Exception):
        raise quote
    return quote


def calculate_tracking_metrics(stock, quote=None, *, as_of=None):
    status = normalize_buy_flag(stock.get('buy_flag'))
    result = dict(stock, current_price=None, quote_date='', quote_source='', quote_time='', quote_kind='', quote_note='', baseline_price=None,
                  start_date='', holding_days=None, profit=None, profit_percent=None,
                  return_label='持仓盈亏' if status=='buy' else '观察涨跌', note='行情缺失')
    start = stock.get('purchase_date') if status=='buy' else stock.get('watch_started_at')
    try:
        start_day = _shanghai_datetime(start).date() if start else None
    except (TypeError,ValueError):
        start_day = None
    if start_day is not None:
        result['start_date'] = start_day.isoformat()
        result['holding_days'] = max(0, (_shanghai_datetime(as_of).date()-start_day).days)
    baseline = stock.get('cost') if status=='buy' else stock.get('watch_price')
    baseline_valid = not isinstance(baseline,bool) and isinstance(baseline,(int,float)) and math.isfinite(baseline) and baseline>0
    if baseline_valid:
        result['baseline_price'] = baseline
    if quote is None:
        if status=='watch' and (start_day is None or not baseline_valid):
            result['note']='旧观察记录缺少日期或基准价，请更新观察点；行情尚未获取'
        elif status=='buy' and (start_day is None or not baseline_valid):
            result['note']='买入记录缺少有效日期或实际成本，请修改；行情尚未获取'
        return result
    price = quote['price']
    if isinstance(price,bool) or not isinstance(price,(int,float)) or not math.isfinite(price) or price<=0:
        raise ValueError('行情价格必须为大于零的有限数值')
    quote_day = date.fromisoformat(quote['date'])
    result.update(current_price=price,quote_date=quote['date'],quote_source=quote['source'],
                  quote_time=quote.get('time',''),quote_kind=quote.get('kind',''),quote_note=quote.get('note',''))
    if not start:
        result['note'] = '缺少买入日期，请修改' if status=='buy' else '缺少观察起点，请更新观察点；未计算涨跌'
        return result
    if start_day is None:
        result['note']='起点日期无效'
        return result
    if status=='buy' and start_day > quote_day:
        result['note']='起点之后尚无可用行情'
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
    result.update(baseline_price=baseline,
                  profit=price-baseline,profit_percent=(price/baseline-1)*100,
                  note='未复权价格变化；不含分红、费用及股数')
    if status=='watch':
        result['note']=f"观察点 {stock['watch_started_at']}，基准行情 {stock['watch_quote_date']}；"+result['note']
    return result


def cached_tracking_metrics(stock, cached=None, *, as_of=None):
    """Reuse verified quote snapshots while recomputing the current saved baseline."""
    candidates=[]
    if cached and cached.get('current_price') is not None:
        candidates.append({'price':cached['current_price'],'date':cached.get('quote_date'),
                           'source':cached.get('quote_source'),'time':cached.get('quote_time',''),
                           'kind':cached.get('quote_kind',''),'note':cached.get('quote_note','')})
    if stock.get('watch_price') is not None:
        candidates.append({'price':stock['watch_price'],'date':stock.get('watch_quote_date'),
                           'source':stock.get('watch_quote_source')})
    valid=[]
    for quote in candidates:
        try:
            day=date.fromisoformat(quote['date'])
            if day>_shanghai_datetime(as_of).date() or not quote['source']:
                continue
            metrics=calculate_tracking_metrics(stock,quote,as_of=as_of)
            valid.append((day,metrics))
        except (ValueError,TypeError,KeyError):
            continue
    if not valid:
        return calculate_tracking_metrics(stock,as_of=as_of)
    result=max(valid,key=lambda item:item[0])[1]
    result['note']='已保存行情缓存（非本次刷新），价格日期见前列；'+result['note']
    return result


def collect_tracking_metrics(rows, *, as_of=None, quote_loader=None):
    rows = [s for s in rows if normalize_buy_flag(s.get('buy_flag')) in {'watch','buy'}]
    quotes = {}
    if quote_loader is None:
        from src.research.tracking_quotes import fetch_tracking_quotes
        try:
            quotes = fetch_tracking_quotes([s['symbol'] for s in rows], as_of=as_of)
        except Exception as exc:
            quotes = {s['symbol']:exc for s in rows}
    result=[]
    for stock in rows:
        try:
            quote = quote_loader(stock['symbol'],as_of=as_of) if quote_loader else quotes[stock['symbol']]
            if isinstance(quote,Exception):
                raise quote
            row=calculate_tracking_metrics(stock,quote,as_of=as_of)
        except Exception as exc:
            row=calculate_tracking_metrics(stock,as_of=as_of)
            row['note']=f'最新价格获取/计算失败：{exc}；'+row['note']
        result.append(row)
    return result


def tracking_quote(metrics):
    """Expose a displayed snapshot in the same format as the quote loader."""
    return {'price':metrics.get('current_price'), 'date':metrics.get('quote_date'),
            'time':metrics.get('quote_time'), 'source':metrics.get('quote_source'),
            'kind':metrics.get('quote_kind'), 'note':metrics.get('quote_note','')}


def merge_tracking_quote(stock, quote, *, as_of=None):
    """Recalculate saved-cost returns only when a valid newer quote arrives."""
    def stamp(value):
        if value.get('time'):
            return _shanghai_datetime(value['time'])
        day=date.fromisoformat(value['date']).isoformat()
        # A dated daily close belongs to 15:00; an undated intraday snapshot
        # has no proven ordering within its day.
        clock='15:00:00' if value.get('kind')=='close' or value.get('source')=='tushare.daily' else '00:00:00'
        return _shanghai_datetime(day+'T'+clock+'+08:00')
    try:
        if not quote.get('source'):
            return stock
        incoming=stamp(quote)
        if incoming>_shanghai_datetime(as_of) or incoming.date().isoformat()!=quote['date']:
            return stock
        if stock.get('current_price') is not None and incoming<=stamp(tracking_quote(stock)):
            return stock
        updated=calculate_tracking_metrics(stock,quote,as_of=as_of)
    except (ValueError,TypeError,KeyError,OverflowError):
        return stock
    if stock.get('current_price') is None and '失败' in stock.get('note',''):
        updated['note']=stock['note']+'；保留已有行情；'+updated['note']
    return updated
