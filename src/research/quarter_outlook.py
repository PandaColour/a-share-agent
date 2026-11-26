"""Three-calendar-month scenarios, separate from five-session forecasts and admission."""
from calendar import monthrange
from copy import deepcopy
from datetime import date
import math

from src.research.evidence_scope import evidence_available_at, evidence_matches_symbol


def _date(value):
    value = str(value)
    if len(value) == 8 and value.isdigit():
        value = f'{value[:4]}-{value[4:6]}-{value[6:]}'
    return date.fromisoformat(value[:10])


def quarter_end(as_of):
    start = _date(as_of)
    total = start.year * 12 + start.month - 1 + 3
    year, month = divmod(total, 12)
    month += 1
    return date(year, month, min(start.day, monthrange(year, month)[1]))


def _scenario_sources(cited, catalog, symbol, as_of):
    from src.research.selection_contracts import COMPANY_APIS
    prices, business = [], False
    for key in cited:
        record = catalog[key]
        if not evidence_available_at(record, as_of):
            raise ValueError('季度情景引用在研究时点不可得')
        if not evidence_matches_symbol(record, symbol):
            continue
        business |= record.get('api') in COMPANY_APIS
        if record.get('api') in {'daily', 'base_stock'}:
            for row in record.get('rows', []):
                quote = row.get('daily_quote', {}) if record['api'] == 'base_stock' else row
                if quote.get('trade_date') and quote.get('close') is not None:
                    prices.append((_date(quote['trade_date']), quote['close']))
    if not business or len({day for day, _ in prices}) < 2:
        raise ValueError('季度数值情景需要同公司业务证据和多期真实价格')
    return prices


def validate_quarter_outlook(row, universe_row, catalog, as_of):
    from src.research.selection_contracts import text, choice, refs, strings, quantitative
    value = row.get('quarter_outlook')
    if not isinstance(value, dict):
        raise ValueError('缺少 quarter_outlook 季度情景')
    choice(value.get('status'), {'SCENARIO', 'INSUFFICIENT_EVIDENCE'}, 'quarter_outlook.status')
    choice(value.get('direction'), {'UP', 'DOWN', 'RANGE', 'UNCERTAIN'}, 'quarter_outlook.direction')
    text(value.get('reason'), 'quarter_outlook.reason')
    cited = refs(value.get('evidence_ids'), catalog, required=False)
    for key in ('assumptions', 'catalysts', 'risks'):
        strings(value.get(key), 'quarter_outlook.' + key, required=value['status'] == 'SCENARIO')
    if value.get('horizon_months', 3) != 3:
        raise ValueError('选股价格情景仅允许未来三自然月')
    value.update(horizon_months=3, start_date=_date(as_of).isoformat(), end_date=quarter_end(as_of).isoformat())
    value['price_range'] = None
    if value['status'] == 'INSUFFICIENT_EVIDENCE':
        if any(value.get(key) is not None for key in ('reference_close', 'reference_date', 'return_range_pct')):
            raise ValueError('季度证据不足时不得夹带数值预测或基准')
        if value['direction'] != 'UNCERTAIN':
            raise ValueError('季度证据不足时 direction 必须 UNCERTAIN')
        _remove_unavailable_refs(value, catalog, as_of)
        return
    anchor = universe_row.get('daily_quote') or {}
    reference_date = _date(value.get('reference_date'))
    if reference_date != _date(anchor.get('trade_date')) or reference_date > _date(as_of):
        raise ValueError('季度基准日必须为本次快照该股最新完整日线')
    price = value.get('reference_close')
    quantitative(price, 'reference_close')
    if price is None or price <= 0 or not math.isclose(price, float(anchor.get('close', 0)), rel_tol=1e-9):
        raise ValueError('季度基准价与真实快照不符')
    band = value.get('return_range_pct')
    if not isinstance(band, list) or len(band) != 2:
        raise ValueError('季度涨跌幅区间必须是两个数值')
    for bound in band:
        quantitative(bound, 'return_range_pct')
        if bound is None or bound <= -100:
            raise ValueError('季度价格情景不能低于或等于-100%')
    if band[0] > band[1]:
        raise ValueError('季度区间上下界顺序错误')
    prices = _scenario_sources(cited, catalog, row['symbol'], as_of)
    if not any(day == reference_date and math.isclose(float(close), price, rel_tol=1e-9) for day, close in prices):
        raise ValueError('季度基准缺少相同日期价格引用')
    value['reference_date'] = reference_date.isoformat()
    value['price_range'] = [round(price * (1 + bound / 100), 2) for bound in band]


def validate_quarter_review(review, candidate, catalog, as_of):
    from src.research.selection_contracts import text, choice, refs
    value = review.get('quarter_review')
    if not isinstance(value, dict):
        raise ValueError('缺少 quarter_review 独立季度审核')
    choice(value.get('status'), {'PASS', 'INSUFFICIENT_EVIDENCE'}, 'quarter_review.status')
    text(value.get('reason'), 'quarter_review.reason')
    cited = refs(value.get('evidence_ids'), catalog, required=value['status'] == 'PASS')
    if value['status'] == 'PASS':
        _scenario_sources(cited, catalog, candidate['symbol'], as_of)
    else:
        _remove_unavailable_refs(value, catalog, as_of)


def _remove_unavailable_refs(value, catalog, as_of):
    unavailable = [key for key in value['evidence_ids'] if not evidence_available_at(catalog[key], as_of)]
    if unavailable:
        value['unavailable_evidence_ids'] = unavailable
        value['evidence_ids'] = [key for key in value['evidence_ids'] if key not in unavailable]
        value['reason'] += '；部分季度资料在研究截止时点不可得，已排除其作为预测依据。'


def reviewed_quarter(proposal, review):
    value = deepcopy(proposal)
    if review['status'] != 'PASS':
        value.update(status='INSUFFICIENT_EVIDENCE', direction='UNCERTAIN',
                     reference_date=None, reference_close=None, return_range_pct=None, price_range=None,
                     reason=review['reason'])
    value['review'] = deepcopy(review)
    return value


def validate_quarter_display(value):
    from src.research.selection_contracts import text, choice, quantitative, strings
    if not isinstance(value, dict):
        raise ValueError('v4报告缺少季度情景')
    status = choice(value.get('status'), {'SCENARIO','INSUFFICIENT_EVIDENCE'}, 'quarter_outlook.status')
    text(value.get('reason'), 'quarter_outlook.reason')
    choice(value.get('direction'), {'UP','DOWN','RANGE','UNCERTAIN'}, 'quarter_outlook.direction')
    for key in ('assumptions', 'catalysts', 'risks'):
        strings(value.get(key), key, required=status == 'SCENARIO')
    strings(value.get('evidence_ids'), 'quarter_outlook.evidence_ids', required=status == 'SCENARIO')
    review = value.get('review')
    if not isinstance(review, dict):
        raise ValueError('季度报告缺少独立审核')
    choice(review.get('status'), {'PASS','INSUFFICIENT_EVIDENCE'}, 'quarter_review.status')
    text(review.get('reason'), 'quarter_review.reason')
    strings(review.get('evidence_ids'), 'quarter_review.evidence_ids', required=review['status'] == 'PASS')
    if status == 'SCENARIO' and review['status'] != 'PASS':
        raise ValueError('季度数值未经独立审核通过')
    if value.get('horizon_months') != 3 or _date(value.get('end_date')) != quarter_end(value.get('start_date')):
        raise ValueError('季度窗口必须为三自然月')
    if status == 'INSUFFICIENT_EVIDENCE':
        if any(value.get(key) is not None for key in ('price_range','return_range_pct','reference_date','reference_close')) or value['direction'] != 'UNCERTAIN':
            raise ValueError('证据不足季度报告不能含数值区间')
        return
    price = value.get('reference_close')
    quantitative(price, 'reference_close')
    if price is None or price <= 0 or _date(value.get('reference_date')) > _date(value['start_date']):
        raise ValueError('季度报告价格基准无效')
    band = value.get('return_range_pct')
    prices = value.get('price_range')
    for pair in (band, prices):
        if not isinstance(pair, list) or len(pair) != 2:
            raise ValueError('季度报告区间无效')
        for item in pair:
            quantitative(item, 'quarter_range')
            if item is None:
                raise ValueError('季度报告区间缺失')
        if pair[0] > pair[1]:
            raise ValueError('季度报告区间倒置')
    if band[0] <= -100 or prices != [round(price*(1+x/100),2) for x in band]:
        raise ValueError('季度价格区间与基准/涨跌幅不一致')
