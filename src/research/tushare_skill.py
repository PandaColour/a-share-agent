"""Bounded read-only operations available to workspace research skills."""
from datetime import datetime, timedelta
import re

API_FIELDS = {
    'moneyflow':'ts_code,trade_date,buy_lg_amount,sell_lg_amount,buy_elg_amount,sell_elg_amount,net_mf_amount',
    'block_trade':'ts_code,trade_date,price,vol,amount,buyer,seller',
    'trade_cal': 'exchange,cal_date,is_open,pretrade_date',
    'stock_basic': 'ts_code,name,industry,list_date,market,list_status',
    'index_daily': 'ts_code,trade_date,close,pct_chg,vol,amount',
    'daily': 'ts_code,trade_date,open,high,low,close,pct_chg,vol,amount',
    'adj_factor': 'ts_code,trade_date,adj_factor',
    'stock_company': 'ts_code,main_business,business_scope,introduction',
    'daily_basic': 'ts_code,trade_date,turnover_rate,volume_ratio,pe_ttm,pb,ps_ttm,total_mv',
    'fina_indicator': 'ts_code,ann_date,end_date,roe,netprofit_yoy,or_yoy,debt_to_assets,ocfps',
    'fina_mainbz': 'ts_code,end_date,bz_item,bz_code,bz_sales,bz_profit,bz_cost,curr_type',
    'base_stock': 'ts_code,name,industry,list_date,market,list_status,daily_quote',
    'announcement_search': 'ts_code,announcement_id,title,published_at,available_at,source_url',
    'announcement_text': 'ts_code,announcement_id,title,published_at,available_at,source_url,text,pages,page_count,truncated,sha256,raw_artifact_path,search_evidence_id',
}
API_PARAMS = {
    'trade_cal': {'exchange', 'start_date', 'end_date', 'is_open'},
    'stock_basic': {'ts_code', 'exchange', 'list_status', 'limit', 'offset'},
    'stock_company': {'ts_code'},
    'base_stock': {'ts_code'},
    **{api: {'ts_code', 'trade_date', 'start_date', 'end_date'}
       for api in ('index_daily', 'daily', 'adj_factor', 'daily_basic', 'moneyflow', 'block_trade')},
    'fina_indicator': {'ts_code', 'start_date', 'end_date'},
    'fina_mainbz': {'ts_code', 'period', 'type', 'start_date', 'end_date'},
    'announcement_search': {'ts_code', 'keyword', 'start_date', 'end_date', 'page'},
    'announcement_text': {'ts_code', 'announcement_id', 'page_start', 'page_count'},
}
LOCAL_APIS = {'base_stock', 'announcement_search', 'announcement_text'}


def validate_query(api, params, fields, *, as_of, symbols=None):
    if api not in API_FIELDS:
        raise ValueError('unsupported data API')
    if not isinstance(params, dict) or set(params) - API_PARAMS[api]:
        raise ValueError('unsupported data parameters')
    params = dict(params)
    cutoff = datetime.fromisoformat(as_of[:10]).date()
    for key, value in params.items():
        if key in {'trade_date', 'start_date', 'end_date', 'period'}:
            if not isinstance(value, str) or not re.fullmatch(r'\d{8}', value):
                raise ValueError('dates must be YYYYMMDD')
            if datetime.strptime(value, '%Y%m%d').date() > cutoff:
                raise ValueError('query date exceeds research cutoff')
        elif key in {'limit', 'offset', 'page', 'page_start', 'page_count'}:
            bounds = {'limit':(1,2000), 'offset':(0,20000), 'page':(1,20),
                      'page_start':(1,2000), 'page_count':(1,20)}
            low, high = bounds[key]
            if type(value) is not int or not low <= value <= high:
                raise ValueError('invalid pagination')
        elif not isinstance(value, str) or len(value) > (80 if key == 'keyword' else 32):
            raise ValueError('invalid parameter value')
    symbol = params.get('ts_code')
    if symbol and not re.fullmatch(r'\d{6}\.(?:SH|SZ|BJ)', symbol):
        raise ValueError('invalid ts_code')
    if api not in {'trade_cal', 'stock_basic'} and not symbol:
        raise ValueError('ts_code required')
    if symbols is not None and api != 'index_daily' and symbol and symbol not in symbols:
        raise ValueError('symbol outside research scope')
    if api in LOCAL_APIS | {'fina_mainbz'} and (symbols is None or symbol not in symbols):
        raise ValueError('explicit symbol whitelist required')
    if api == 'fina_mainbz' and params.get('type', 'P') not in {'P', 'D', 'I', 'S'}:
        raise ValueError('invalid business segmentation type')
    if api == 'announcement_text' and not re.fullmatch(r'\d{6,20}', params.get('announcement_id', '')):
        raise ValueError('invalid announcement identifier')
    if api == 'stock_basic':
        params.setdefault('list_status', 'L')
        params.setdefault('limit', 100)
    elif api not in {'stock_company', 'base_stock', 'announcement_text'} and 'trade_date' not in params and 'period' not in params:
        params.setdefault('end_date', cutoff.strftime('%Y%m%d'))
        params.setdefault('start_date', (cutoff-timedelta(days=730 if api in {'fina_mainbz','announcement_search'} else 180)).strftime('%Y%m%d'))
    if params.get('start_date', '') > params.get('end_date', '99999999'):
        raise ValueError('start_date exceeds end_date')
    if api == 'announcement_search':
        start = datetime.strptime(params['start_date'], '%Y%m%d')
        end = datetime.strptime(params['end_date'], '%Y%m%d')
        if (end-start).days > 1096:
            raise ValueError('announcement search range exceeds three years')
    if not isinstance(fields, str):
        raise ValueError('fields must be comma-separated text')
    requested = fields or API_FIELDS[api]
    if set(requested.split(',')) - set(API_FIELDS[api].split(',')):
        raise ValueError('unsupported fields')
    if api == 'fina_mainbz':
        requested = ','.join(dict.fromkeys(['ts_code','end_date',*requested.split(',')]))
    if api in {'moneyflow', 'block_trade'}:
        requested = ','.join(dict.fromkeys(['ts_code','trade_date',*requested.split(',')]))
    return params, requested


def validate_rows(api, rows, params, as_of):
    if not isinstance(rows, list) or not rows or len(rows) > 2000:
        raise ValueError('empty or oversized data response')
    cutoff = as_of[:10].replace('-', '')
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('invalid data rows')
        if params.get('ts_code') and row.get('ts_code', params['ts_code']) != params['ts_code']:
            raise ValueError('data symbol mismatch')
        for key in ('trade_date', 'cal_date', 'ann_date', 'list_date', 'end_date'):
            if row.get(key):
                stamp = str(row[key])
                if not re.fullmatch(r'\d{8}',stamp):
                    raise ValueError('invalid response date')
                datetime.strptime(stamp,'%Y%m%d')
                if stamp > cutoff:
                    raise ValueError('data response exceeds research cutoff')
    return rows
