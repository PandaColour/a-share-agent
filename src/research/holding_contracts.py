"""Additional holding-research contracts, separate from legacy five-day archives."""
import math
from src.research.forecast_policy import validate_interval_width
from src.research.holding_history import validate_entry_review

ASSESSMENT = {'status':'UNKNOWN', 'reason':'事实、时间、推导与缺口', 'evidence_ids':[]}
FINAL_CONCLUSION_SHAPE = {
    'label':'下探等待/上升买入/高点卖出（三选一）',
    'reason':'结合价格位置、趋势、产业、资金、情绪及风险说明最终结论',
    'price_position':'LOW/HIGH/OTHER/UNKNOWN',
    'position_reason':'注明相对价格或估值的比较窗口、基准与依据，不用绝对股价判断高低',
    'trend_signal':'RISING/NO_UPTREND/PEAK_REVERSAL/UNKNOWN',
    'trend_reason':'上升确认、尚无上升趋势或见顶回落的可核验信号',
    'risk_reason':'高位风险、兑现风险、下行风险及缺口',
    'evidence_ids':[], 'change_conditions':['哪些新信号会改变此结论'],
}
ROLE_SHAPES = {
    'EVENT': {'production_state':'产能、供应、成本、交付现状及证据/缺口',
              'consumption_state':'客户需求、订单、采用、回款现状及证据/缺口',
              'hotspot_activation':dict(ASSESSMENT, status='NOT_STARTED/STARTING/ACTIVE/COOLING/UNKNOWN',
                  attention_state='关注是否升温及证据', industry_state='生产消费兑现状态', price_state='量价是否响应及时间')},
    'FLOW': {'financial_events_analysis':'逐项说明入池后大单、大宗交易、公告及其量价关系；区分主动成交与主体身份',
             'sentiment_price':dict(ASSESSMENT, status='DESCRIPTIVE/INSUFFICIENT',
                 optimism='乐观论据及对应帖子ID', pessimism='悲观论据及对应帖子ID',
                 relationship='按时间对照帖子与行情，区分同向、背离、滞后与不足；不得声称因果')},
    'PRICE': {'final_conclusion':FINAL_CONCLUSION_SHAPE,
              'forecast_month':{'predicted_return_pct':None, 'range_pct':None,
                              'reason':'未来20交易日综合证据、量化基线、与基线差异、条件及风险', 'evidence_ids':[]}},
}


def _text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'持股研究缺少 {label}')


def _refs(value, allowed):
    if not isinstance(value, list) or any(not isinstance(v, str) or v not in allowed for v in value):
        invalid = [str(v)[:100] for v in value if not isinstance(v, str) or v not in allowed][:5] if isinstance(value, list) else ['非列表']
        raise ValueError('持股研究证据引用无效：' + ', '.join(invalid))


def validate_holding_role(row, role, allowed, stock):
    for key in ROLE_SHAPES.get(role, {}):
        value = row.get(key)
        if isinstance(ROLE_SHAPES[role][key], str):
            _text(value, key)
        elif not isinstance(value, dict):
            raise ValueError(f'持股研究缺少 {key}')
    if role == 'PRICE':
        validate_final_conclusion(row['final_conclusion'], allowed.intersection(row.get('evidence_ids', [])))
        validate_interval_width(row.get('predicted_return_5d_pct'), row.get('forecast_range_5d_pct'), 'week')
        value = row['forecast_month']
        _text(value.get('reason'), '月预测理由')
        _refs(value.get('evidence_ids'), allowed)
        point, band = value.get('predicted_return_pct'), value.get('range_pct')
        if point is None:
            if band is not None:
                raise ValueError('月预测不足时区间必须为 null')
        else:
            if not isinstance(band, list) or len(band) != 2:
                raise ValueError('月预测区间无效')
            if any(type(n) not in (int, float) or not math.isfinite(n) or not -100 < n <= 1000
                   for n in [point, *band]) or not band[0] <= point <= band[1]:
                raise ValueError('月预测数值无效')
            if not any(ref.startswith('bars:') for ref in value['evidence_ids']):
                raise ValueError('月预测缺少行情依据')
        validate_interval_width(point, band, 'month')
    if role == 'EVENT':
        if 'longitudinal' in stock:
            validate_entry_review(row.get('entry_review'), allowed.intersection(row.get('evidence_ids', [])), stock)
        value = row['hotspot_activation']
        if value.get('status') not in {'NOT_STARTED','STARTING','ACTIVE','COOLING','UNKNOWN'}:
            raise ValueError('热点启动状态无效')
        for key in ('reason','attention_state','industry_state','price_state'):
            _text(value.get(key), key)
        _refs(value.get('evidence_ids'), allowed)
        if value['status'] in {'ACTIVE','STARTING'} and not value['evidence_ids']:
            raise ValueError('热点启动必须有可追溯证据')
    if role == 'FLOW':
        value = row['sentiment_price']
        if value.get('status') not in {'DESCRIPTIVE','INSUFFICIENT'}:
            raise ValueError('情绪关系状态无效')
        for key in ('reason','optimism','pessimism','relationship'):
            _text(value.get(key), key)
        _refs(value.get('evidence_ids'), allowed)
        social_ids = {r['id'] for r in stock.get('holding_evidence', {}).get('records', []) if r.get('kind') == 'social'}
        if value['status'] == 'DESCRIPTIVE' and not social_ids.intersection(value['evidence_ids']):
            raise ValueError('情绪关系缺少真实帖子依据')
        days = {r.get('published_at', '')[:10] for r in stock.get('holding_evidence', {}).get('records', [])
                if r.get('id') in social_ids.intersection(value['evidence_ids'])}
        dates = set(stock.get('historical_bars', {}).get('dates', []))
        if value['status'] == 'DESCRIPTIVE' and len(days.intersection(dates)) < 5:
            raise ValueError('情绪历史样本不足五个可对齐交易日，必须 INSUFFICIENT')


def validate_final_conclusion(value, allowed):
    if not isinstance(value, dict):
        raise ValueError('持股报告缺少 final_conclusion')
    position, trend = value.get('price_position'), value.get('trend_signal')
    if position not in {'LOW','HIGH','OTHER','UNKNOWN'} or trend not in {'RISING','NO_UPTREND','PEAK_REVERSAL','UNKNOWN'}:
        raise ValueError('价格位置或趋势信号无效')
    expected = ('高点卖出' if position == 'HIGH' or trend == 'PEAK_REVERSAL' else
                '上升买入' if position == 'LOW' and trend == 'RISING' else '下探等待')
    if value.get('label') != expected:
        raise ValueError('持股结论与价格位置/趋势不符；高位或见顶回落为高点卖出，低位且确认上升为上升买入，其余下探等待')
    for key in ('reason','position_reason','trend_reason','risk_reason'):
        _text(value.get(key), key)
    refs = value.get('evidence_ids')
    _refs(refs, allowed)
    if not any(ref.startswith('bars:') for ref in refs):
        raise ValueError('持股最终结论缺少真实行情证据')
    conditions = value.get('change_conditions')
    if not isinstance(conditions, list) or not conditions:
        raise ValueError('持股最终结论缺少改变结论的条件')
    for condition in conditions:
        _text(condition, 'change_conditions')


def validate_holding_result(row):
    value = row.get('holding_analysis')
    if value is None:
        return
    if not isinstance(value, dict) or value.get('version') not in {2,3,4,5}:
        raise ValueError('持股报告版本无效')
    for key in ('provenance','past_performance','quantitative','research','week','month','coverage'):
        if not isinstance(value.get(key), dict):
            raise ValueError(f'持股报告缺少 {key}')
    if value['provenance'].get('category') not in {'BOUGHT','NEW_TODAY','WATCHING'}:
        raise ValueError('持股报告股票类别无效')
    if set(value['research']) != {'EVENT','FLOW','PRICE','RISK'}:
        raise ValueError('持股报告研究角色不完整')
    if value['version'] >= 3 or 'final_conclusion' in value:
        price = value['research']['PRICE']
        validate_final_conclusion(value.get('final_conclusion'), set(price.get('evidence_ids', [])))
        if value['final_conclusion'] != price.get('final_conclusion'):
            raise ValueError('持股展示结论与PRICE综合结论不一致')
    if 'longitudinal' in value:
        event = value['research']['EVENT']
        validate_entry_review(value.get('entry_review'), set(event.get('evidence_ids', [])),
                              {'longitudinal':value['longitudinal']})
        if value['entry_review'] != event.get('entry_review'):
            raise ValueError('入池对照与 EVENT 研究不一致')
    for key, sessions in (('week',5), ('month',20)):
        forecast = value[key]
        if value['version'] >= 5:
            from src.research.forecast_reference import validate_reference, bind_forecast
            reference = value.get('forecast_reference', {})
            if reference.get('date') != row.get('last_bar_date') or reference.get('price') != row.get('reference_close'):
                raise ValueError('预测基准与实际行情不一致')
            validate_reference(forecast.get('reference'), reference)
            expected = bind_forecast(forecast, reference)
            for field in ('target_price', 'target_price_range', 'return_from_analysis_pct', 'range_from_analysis_pct'):
                if forecast.get(field) != expected[field]:
                    raise ValueError('期末目标或从分析时点剩余涨幅计算无效')
        if value['version'] >= 4:
            validate_interval_width(forecast.get('predicted_return_pct'), forecast.get('range_pct'), key)
        if forecast.get('horizon_sessions') != sessions:
            raise ValueError('持股预测窗口无效')
        _text(forecast.get('reason'), key+' reason')
        point, band = forecast.get('predicted_return_pct'), forecast.get('range_pct')
        if point is None:
            if band is not None:
                raise ValueError('持股预测缺失时区间须为空')
        elif (type(point) not in (float,int) or not math.isfinite(point)
              or not isinstance(band,list) or len(band)!=2
              or any(type(v) not in (int,float) or not math.isfinite(v) for v in band)
              or not -100 <= band[0] <= point <= band[1] <= 1000):
            raise ValueError('持股预测点或区间无效')
    if value['week']['predicted_return_pct'] != row.get('predicted_return_5d_pct'):
        raise ValueError('周预测与五日归档不一致')
    if value['quantitative'].get('anchor') != {'date':row.get('last_bar_date'), 'price':row.get('reference_close')}:
        raise ValueError('量化锚点与实际行情不一致')
    # Prevent JSON NaN/Infinity anywhere in new research payloads.
    import json
    json.dumps(value, allow_nan=False)
