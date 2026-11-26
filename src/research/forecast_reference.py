"""Separate an end-price forecast from return remaining at analysis/publication time."""
from copy import deepcopy
import math

REFERENCE_NOTE = ('相对基准收盘价的期末目标涨跌，不是从当前时点起的剩余涨幅。'
                  '缺少同口径、带时间戳的当前行情，剩余涨跌幅不计算；新闻或股吧报价不能替代。')


def forecast_reference(day, price, analysis_at, source):
    if type(price) not in (int,float) or not math.isfinite(price) or price<=0:
        raise ValueError('预测基准价格无效')
    return {'kind':'COMPLETED_DAILY_CLOSE','date':day,'price':price,
            'price_at':day+'T15:00:00+08:00','analysis_at':analysis_at,'source':source,
            'status':'CURRENT_QUOTE_UNAVAILABLE', 'current_price':None,
            'return_since_reference_pct':None,'note':REFERENCE_NOTE}


def bind_forecast(item, reference):
    result=deepcopy(item)
    point,band=item.get('predicted_return_pct'),item.get('range_pct')
    anchor=reference['price']
    result.update(reference=deepcopy(reference), return_from_analysis_pct=None,
                  range_from_analysis_pct=None,
                  target_price=anchor*(1+point/100) if point is not None else None,
                  target_price_range=[anchor*(1+x/100) for x in band] if band is not None else None)
    return result


def validate_reference(value, expected):
    if value != expected:
        raise ValueError('预测基准与宿主冻结行情不一致')


def reference_for_row(row):
    holding=row.get('holding_analysis') or {}
    reference=holding.get('forecast_reference')
    if isinstance(reference,dict):
        return reference
    # Legacy reports keep their original values, with an explicit caveat.
    return {'date':row.get('last_bar_date'),'price':row.get('reference_close'),
            'analysis_at':None,'source':row.get('source'),'note':REFERENCE_NOTE}


def reference_description(row):
    ref=reference_for_row(row)
    return (f"预测基准：{ref.get('date') or '未知日期'} 收盘价 {ref.get('price') if ref.get('price') is not None else '未知'} 元；"
            f"数据截止：{ref.get('analysis_at') or '旧报告未记录准确截止时间'}；来源：{ref.get('source') or '见行情证据'}。"
            + REFERENCE_NOTE)
