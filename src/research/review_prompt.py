"""Index every review source while retaining exact complete records in local files."""
from copy import deepcopy
import hashlib
import json
from src.utils.hold_stock_io import atomic_write_text


def _index(value, task_dir, keys=()):
    content = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False)
    digest = hashlib.sha256(content.encode()).hexdigest()
    relative = f'inputs/review/{digest}.json'
    atomic_write_text(task_dir/relative, content)
    result = {k:deepcopy(value[k]) for k in keys if k in value}
    result.update(full_report_file=relative, sha256=digest,
        note='完整原文无损保留。必须分段读取原始理由、原假设与变化，不能只依据索引判断；大论据库按证据 ID 读取。')
    return result


def indexed_review_context(context, task_dir):
    result = deepcopy(context)
    baseline = result.get('monday_baseline')
    if baseline:
        baseline['selection_rows'] = [_index(row, task_dir, ('symbol', 'name', 'selection_status',
            'hotspot_ids', 'validation_status', 'quarter_progress')) for row in baseline['selection_rows']]
        original_holding = baseline['holding_rows']
        baseline['holding_rows'] = []
        for row in original_holding:
            item = _index(row, task_dir, ('symbol', 'name', 'anchor'))
            for horizon in ('week', 'month'):
                value = row[horizon]
                item[horizon] = dict(evaluation=value['evaluation'], progress=value['progress'])
            baseline['holding_rows'].append(item)
        baseline['hotspots'] = [_index(row, task_dir, ('id', 'name')) for row in baseline['hotspots']]
    for stock in result.get('stocks', {}).values():
        history = stock.get('history', {})
        for key in ('original_thesis', 'selection_record'):
            if isinstance(history.get(key),dict):
                history[key] = _index(history[key], task_dir)
        history['cycles'] = [_index(cycle,task_dir,('cycle_id','entered_at','closed_before','hotspots'))
                             for cycle in history.get('cycles',[])]
        reports = []
        for original in history.get('previous_reports', []):
            item = _index(original,task_dir,('id','source_path','task_id','generated_at','as_of','anchor','cycle_id','review_role','evidence_archive_path'))
            for horizon in ('week','month'):
                value = original.get(horizon)
                if isinstance(value,dict):
                    item[horizon] = {k:v for k,v in value.items() if k in
                        {'predicted_return_pct','range_pct','due_date','horizon_sessions'}}
            reports.append(item)
        history['previous_reports'] = reports
    result['evaluations'] = [_index(row,task_dir,(
        'id','symbol','horizon','horizon_sessions','anchor_date','due_date','generated_at','source_report',
        'history_id','predicted_return_pct','range_pct','status','actual_return_pct','error_pp',
        'absolute_error_pp','interval_hit','direction_hit','range_width_pp','reason','price_evidence_id','cycle_id','review_role','evidence_archive_path'))
        for row in context.get('evaluations', [])]
    return result
