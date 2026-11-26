"""Resolve manual input against the real listed A-share directory."""
from src.research.tushare_data import TushareResearchClient
from src.utils.hold_stock_io import validate_stock_symbol


def resolve_stock(query, *, client=None):
    query = query.strip()
    if not query:
        raise ValueError('请输入股票代码或完整股票名称')
    rows = (client or TushareResearchClient()).query(
        'stock_basic', {'list_status': 'L'}, 'ts_code,name,list_status')
    matches = {}
    for row in rows:
        symbol = row.get('ts_code', '')
        if row.get('list_status') != 'L':
            continue
        if query.upper() in {symbol, symbol.split('.')[0]} or query == row.get('name'):
            validate_stock_symbol(symbol)
            name = row.get('name')
            if not isinstance(name, str) or not name.strip():
                raise ValueError('股票目录缺少名称，请稍后重试')
            matches[symbol] = {'symbol': symbol, 'name': name,
                               'identity_source': 'tushare.stock_basic'}
    if not matches:
        raise ValueError('未找到在市股票，请输入六位代码、完整代码或完整股票名称')
    if len(matches) > 1:
        raise ValueError('匹配到多个股票，请输入完整代码：' + '、'.join(matches))
    return next(iter(matches.values()))
