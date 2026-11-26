"""Decision-interval width constraints; never clip evidence or model uncertainty."""
import math

MAX_INTERVAL_WIDTH_PP = {'week':5.0, 'month':12.0}


def validate_interval_width(point, band, horizon):
    if point is None and band is None:
        return
    if (type(point) not in (int,float) or not math.isfinite(point)
            or not isinstance(band,list) or len(band) != 2
            or any(type(x) not in (int,float) or not math.isfinite(x) for x in band)
            or not band[0] <= point <= band[1]):
        raise ValueError(f'{horizon} 预测点/区间无效；证据不足时点与区间均为 null')
    maximum = MAX_INTERVAL_WIDTH_PP[horizon]
    if band[1] - band[0] > maximum + 1e-9:
        raise ValueError(f'{horizon} 区间总宽度不得超过 {maximum:g} 个百分点。'
                         '请重新评估证据，不能裁剪区间；无法支持时点与区间均为 null 并说明缺口。')
