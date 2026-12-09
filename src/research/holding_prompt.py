"""Index long evidence in prompts; retain exact full evidence in workspace files."""
from copy import deepcopy
from pathlib import Path
import hashlib
import json
from src.utils.hold_stock_io import atomic_write_text


def _report_index(report, task_dir):
    content = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    digest = hashlib.sha256(content.encode()).hexdigest()
    relative = f'inputs/history/{digest}.json'
    atomic_write_text(task_dir/relative, content)
    summary = {key:report[key] for key in ('task_id','source_path','as_of','generated_at','anchor') if key in report}
    for horizon in ('week', 'month'):
        forecast = report.get(horizon)
        if isinstance(forecast, dict):
            summary[horizon] = {k:v for k,v in forecast.items() if k in
                ('predicted_return_pct','range_pct','due_date','horizon_sessions','reference_date','reference_price')}
    summary['conclusion'] = (report.get('final_conclusion') or {}).get('label')
    summary.update(full_report_file=relative, sha256=digest,
        note='必须逐份读取历史报告的理由、原假设、核验与变化，不能只凭索引下结论。全文无损保留；历史意见不是当前事实。')
    return summary


def indexed_context(context, task_dir):
    value = deepcopy(context)
    for symbol, stock in value.get('stocks', {}).items():
        activity = stock.get('activity')
        if activity and activity.get('full_input_ref'):
            full = Path(activity['full_input_ref']).read_text(encoding='utf-8')
            relative = f'inputs/activity/{symbol}.json'
            atomic_write_text(task_dir/relative, full)
            activity['full_input_ref'] = relative
            if stock.get('holding_evidence', {}).get('activity'):
                stock['holding_evidence']['activity'] = activity
        allowed = set(stock.get('evidence_ids', []))
        if allowed:
            stock['thesis_evidence_catalog'] = [r for r in stock.get('thesis_evidence_catalog', []) if r.get('id') in allowed]
        if isinstance(stock.get('thesis'), dict) and 'evidence_catalog' in stock['thesis']:
            stock['thesis']['evidence_catalog'] = []
            stock['thesis']['evidence_catalog_note'] = '原始论据见本股 thesis_evidence_catalog；完整未过滤原文保存在 inputs/context.json。只可引用本股 evidence_ids。'
        longitudinal = stock.get('longitudinal')
        if isinstance(longitudinal, dict) and isinstance(longitudinal.get('previous_reports'), list):
            longitudinal['previous_reports'] = [_report_index(r, task_dir) for r in longitudinal['previous_reports']]
    def visit(node, path=()):
        if isinstance(node, list):
            return [visit(item, path) for item in node]
        if not isinstance(node, dict):
            return node
        result = {}
        for key, item in node.items():
            is_holding_records = (key == 'records' and len(path) == 3
                                  and path[0] == 'stocks' and path[2] == 'holding_evidence')
            if (key not in {'evidence_catalog', 'thesis_evidence_catalog'}
                    and not is_holding_records) or not isinstance(item, list):
                result[key] = visit(item, (*path, key))
                continue
            result[key] = []
            for record in item:
                content = json.dumps(record, ensure_ascii=False, indent=2, allow_nan=False)
                if len(content.encode()) < 600:
                    result[key].append(record)
                    continue
                digest = hashlib.sha256(content.encode()).hexdigest()
                relative = f'inputs/evidence/{digest}.json'
                atomic_write_text(task_dir/relative, content)
                summary = {k:record[k] for k in ('id','symbol','api','kind','source','available_at','published_at','observed_at','data_identity','url','scope') if k in record}
                summary.update(full_evidence_file=relative, row_count=len(record.get('rows', [])),
                               note='此处仅索引；使用该证据前须读取 full_evidence_file，不可从索引推断事实。')
                result[key].append(summary)
        return result
    return visit(value)
