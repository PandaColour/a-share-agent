"""Durable prediction evidence, captured before report retention or pool retirement."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

from src.research.holding_history import collect_holding_history
from src.research.industrial_evidence import cutoff_datetime
from src.research.review_scope import hotspot_names
from src.utils.hold_stock_io import atomic_write_text, validate_stock_symbol, normalize_buy_flag


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode()


def _identity(report):
    return (report.get('task_id') or report['source_path'], report['generated_at'])


def _entered(row):
    return (row.get('entry_origin') or {}).get('entered_at') or row.get('first_selected_at')


def capture_review_histories(root, as_of, *, persist=True):
    root = Path(root).resolve()
    cutoff = cutoff_datetime(as_of)
    pool_path = root/'hold_stock.json'
    pool = json.loads(pool_path.read_text()) if pool_path.exists() else {'hold_stocks':[]}
    current = {r['symbol']:r for r in pool['hold_stocks']}
    all_rows = list(current.values())
    for path in sorted((root/'复盘/股票淘汰').glob('*.json')):
        manifest = json.loads(path.read_text())
        if cutoff_datetime(manifest['retired_at']) <= cutoff:
            all_rows.extend(item['row'] for item in manifest['retired'])
    cycles = {}
    for row in all_rows:
        for entry in [*row.get('tracking_history',[]), row]:
            symbol = validate_stock_symbol(entry.get('symbol') or row['symbol'])
            entered = _entered(entry)
            if entered and cutoff_datetime(entered) > cutoff:
                continue
            key = hashlib.sha256(_encoded([symbol, entered])).hexdigest()[:24]
            cycles.setdefault(key, dict(entry, symbol=symbol))
    directory = root/'复盘/预测台账'
    stored = {}
    for path in sorted(directory.glob('*.json')):
        envelope = json.loads(path.read_text())
        value = envelope['record']
        if hashlib.sha256(_encoded(value)).hexdigest() != envelope['sha256']:
            raise ValueError('复盘预测台账校验失败：'+path.name)
        if value.get('entered_at') and cutoff_datetime(value['entered_at']) > cutoff:
            continue
        stored[path.stem] = value
    for key, row in cycles.items():
        symbol, entered = row['symbol'], _entered(row)
        following = [cutoff_datetime(_entered(r)) for r in cycles.values()
                     if r['symbol']==symbol and _entered(r) and entered and cutoff_datetime(_entered(r))>cutoff_datetime(entered)]
        until = min(following).isoformat() if following else None
        fresh = collect_holding_history(root, symbol, as_of, row)
        if until:
            fresh['previous_reports'] = [r for r in fresh['previous_reports'] if cutoff_datetime(r['generated_at']) < cutoff_datetime(until)]
        value = deepcopy(stored.get(key) or dict(symbol=symbol, name=row.get('name',symbol), cycle_id=key,
            entered_at=entered, history={k:v for k,v in fresh.items() if k!='previous_reports'}))
        value['closed_before'] = until
        existing = {_identity(r):r for r in value.get('reports',[])}
        for report in fresh['previous_reports']:
            # Same forecast retains its original source and publication after cleanup moves a daily copy.
            existing.setdefault(_identity(report),report)
        value['reports'] = sorted(existing.values(),key=lambda r:r['generated_at'])
        value['hotspots'] = hotspot_names(row, fresh.get('original_thesis'))
        destination = directory/(key+'.json')
        if persist and value != stored.get(key):
            atomic_write_text(destination, json.dumps({'record':value,'sha256':hashlib.sha256(_encoded(value)).hexdigest()},ensure_ascii=False,indent=2,allow_nan=False))
        stored[key] = value
    result = {}
    for key, cycle in sorted(stored.items(),key=lambda pair:pair[1].get('entered_at') or ''):
        symbol = cycle['symbol']
        reports = [dict(r,cycle_id=key,evidence_archive_path=str(directory/(key+'.json')))
                   for r in cycle.get('reports',[]) if cutoff_datetime(r['generated_at']) <= cutoff
                   and (not cycle.get('closed_before') or cutoff_datetime(r['generated_at']) < cutoff_datetime(cycle['closed_before']))]
        stock = result.setdefault(symbol,dict(name=cycle['name'],pool_status=normalize_buy_flag(current[symbol].get('buy_flag')) if symbol in current else 'retired',
            hotspots=[], history=dict(cycle['history'],previous_reports=[],cycles=[])))
        stock['hotspots'] = sorted(set(stock['hotspots'])|set(cycle.get('hotspots',[])))
        stock['history']['cycles'].append(dict(cycle['history'],cycle_id=key,entered_at=cycle.get('entered_at'),closed_before=cycle.get('closed_before'),
            hotspots=cycle.get('hotspots',[])))
        stock['history']['previous_reports'].extend(reports)
        # The top-level original is the newest cycle, never a replacement for older cycle records.
        stock['history'].update({k:v for k,v in cycle['history'].items() if k!='previous_reports'})
    for stock in result.values():
        stock['history']['previous_reports'].sort(key=lambda r:r['generated_at'])
    return result


def previous_evaluations(root, as_of):
    """Host-calculated states survive even a review with no new lessons or agent failure."""
    cutoff = cutoff_datetime(as_of)
    latest = {}
    entries = []
    for path in (Path(root)/'复盘/结算台账').glob('*.json'):
        envelope = json.loads(path.read_text())
        record = envelope['record']
        if hashlib.sha256(_encoded(record)).hexdigest() != envelope['sha256']:
            raise ValueError('结算台账校验失败：'+path.name)
        if cutoff_datetime(record['cutoff']) <= cutoff:
            entries.append((record,path))
    if not entries:
        from src.research.review_lessons import archived_reports
        for report,path in archived_reports(root):
            if cutoff_datetime(report['generated_at']) <= cutoff:
                entries.append((dict(cutoff=report['generated_at'],evaluations=report.get('evaluations',[])),Path(path)))
    for record, path in sorted(entries,key=lambda item:(item[0]['cutoff'],str(item[1]))):
        for row in record['evaluations']:
            latest[row['id']] = dict(row,settlement_source=str(path))
    return list(latest.values())


def save_evaluations(root, work, context):
    fields = {'id','history_id','symbol','horizon','horizon_sessions','generated_at','anchor_date','due_date',
        'status','predicted_return_pct','range_pct','actual_return_pct','error_pp','absolute_error_pp',
        'interval_hit','direction_hit','range_width_pp','reason','derived_due_date','due_date_source','price_evidence_id'}
    record = dict(cutoff=context['cutoff'],source=str(Path(work)/'base/review_context.json'),
                  evaluations=[{k:v for k,v in row.items() if k in fields} for row in context['evaluations']])
    destination = Path(root)/'复盘/结算台账'/(Path(work).name+'.json')
    atomic_write_text(destination,json.dumps({'record':record,'sha256':hashlib.sha256(_encoded(record)).hexdigest()},ensure_ascii=False,indent=2,allow_nan=False))
