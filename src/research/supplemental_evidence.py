"""Scope evidence returned by the trusted runtime to the relevant research stock."""


def evidence_for_symbol(records, symbol):
    return [row for row in records if row.get('ok') is True and row.get('data_identity') == 'real' and (
        row.get('params', {}).get('ts_code') == symbol or row.get('api') in {'index_daily', 'trade_cal'} or
        (row.get('api') == 'stock_basic' and any(item.get('ts_code') == symbol for item in row.get('rows', []))))]
