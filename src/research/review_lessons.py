"""Append-only review evidence; replay lesson states without deleting original claims."""
from copy import deepcopy
from datetime import timedelta
import hashlib
import json
from pathlib import Path
import re
import threading

from src.research.industrial_evidence import cutoff_datetime

REVIEW_DAYS = 28
LABELS = {'PENDING':'待验证', 'ACTIVE':'有效', 'EXPIRED':'到期待复核',
          'INVALID':'已失效', 'SUPERSEDED':'已被替代'}
LOCK = threading.RLock()


def _encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode('utf-8')


def lesson_id(task_id, index):
    return 'lesson-'+hashlib.sha256(f'{task_id}:{index}'.encode()).hexdigest()[:20]


def _expire(records, at):
    for row in records.values():
        if row['status'] in {'ACTIVE','PENDING'} and cutoff_datetime(row['review_due_at']) <= at:
            row['status'] = 'EXPIRED'
            row['history'].append({'status':'EXPIRED', 'at':row['review_due_at'],
                'reason':'超过复核期限，暂停作为有效依据；尚未被证伪', 'evidence_ids':[], 'source_report':None})


def validate_updates(updates, records, new_lessons, *, allowed=None):
    if not isinstance(updates,list):
        raise ValueError('lesson_updates 必须为列表')
    by_id = {row['id']:row for row in records}
    seen = set()
    proposed = {u.get('lesson_id'):u.get('status') for u in updates if isinstance(u,dict) and isinstance(u.get('lesson_id'),str)}
    for update in updates:
        required = {'lesson_id','status','reason','evidence_ids'}
        if not isinstance(update,dict) or not required <= set(update) or set(update)-required-{'replacement_id'}:
            raise ValueError('经验状态变更字段无效')
        identifier, status = update['lesson_id'], update['status']
        if not isinstance(identifier,str) or identifier not in by_id or identifier in seen:
            raise ValueError('经验编号未知或重复更新')
        seen.add(identifier)
        if not isinstance(status,str) or status not in LABELS or status == 'EXPIRED':
            raise ValueError('状态无效；到期由系统计算，不允许删除')
        old = by_id[identifier]['status']
        if old == 'SUPERSEDED' or (old == 'INVALID' and status != 'SUPERSEDED'):
            raise ValueError('失效经验不能直接恢复；请新建经验并关联替代关系')
        if not isinstance(update['reason'],str) or not update['reason'].strip():
            raise ValueError('经验状态变更必须说明原因')
        refs = update['evidence_ids']
        if not isinstance(refs,list) or not refs or any(not isinstance(r,str) or not r or (allowed is not None and r not in allowed) for r in refs):
            raise ValueError('经验状态变更缺少本次可验证证据')
        if status in {'ACTIVE','PENDING'}:
            prior_refs = {ref for event in by_id[identifier].get('history', []) for ref in event['evidence_ids']}
            if not set(refs)-prior_refs:
                raise ValueError('延期或确认经验需要新证据，不能机械重复确认')
        replacement = update.get('replacement_id')
        if status != 'SUPERSEDED':
            if replacement is not None:
                raise ValueError('非替代变更不能关联替代经验')
            continue
        if not isinstance(replacement,str):
            raise ValueError('被替代经验必须关联替代编号')
        match = re.fullmatch(r'new:([1-9]\d*)',replacement)
        if match and int(match[1]) <= len(new_lessons):
            continue
        if (replacement not in by_id or replacement == identifier
                or by_id[replacement]['status'] in {'INVALID','SUPERSEDED'}
                or proposed.get(replacement) in {'INVALID','SUPERSEDED'}):
            raise ValueError('替代经验不存在、已失效或形成循环')
    return deepcopy(updates)


def project_reports(reports, as_of):
    """Time-aware replay, including derived expiry events even between reviews."""
    at = cutoff_datetime(as_of)
    records = {}
    for report, source in sorted(reports,key=lambda r:(cutoff_datetime(r[0]['generated_at']),r[0]['task_id'])):
        created = cutoff_datetime(report['generated_at'])
        if created > at or cutoff_datetime(report['as_of']).date() > at.date():
            continue
        _expire(records,created)
        lessons = report.get('lessons',[])
        updates = validate_updates(report.get('lesson_updates',[]),list(records.values()),lessons)
        for index, original in enumerate(lessons,1):
            identifier = lesson_id(report['task_id'],index)
            records[identifier] = dict(deepcopy(original), id=identifier, original=deepcopy(original),
                level=original.get('level','UNSCOPED'), symbols=original.get('symbols',[]), hotspots=original.get('hotspots',[]),
                applicability=original.get('applicability') or '未明确适用条件，使用前必须复核',
                status='PENDING', created_at=created.isoformat(), source_report=source,
                review_due_at=(created+timedelta(days=REVIEW_DAYS)).isoformat(),
                history=[{'status':'PENDING','at':created.isoformat(),'reason':'首次记录，等待后续证据验证',
                          'evidence_ids':original['evidence_ids'],'source_report':source}])
        for update in updates:
            row = records[update['lesson_id']]
            row['status'] = update['status']
            event = dict(deepcopy(update),at=created.isoformat(),source_report=source)
            replacement = update.get('replacement_id')
            if replacement:
                if replacement.startswith('new:'):
                    replacement = lesson_id(report['task_id'],int(replacement[4:]))
                row['replacement_id'] = event['replacement_id'] = replacement
            row['history'].append(event)
            if row['status'] in {'ACTIVE','PENDING'}:
                row['review_due_at'] = (created+timedelta(days=REVIEW_DAYS)).isoformat()
    _expire(records,at)
    return list(records.values())


def archived_reports(root):
    result = []
    for path in sorted((Path(root)/'复盘/经验档案').glob('*.json')):
        envelope = json.loads(path.read_text(encoding='utf-8'))
        report = envelope['report']
        if (hashlib.sha256(_encoded(report)).hexdigest() != envelope['sha256']
                or report.get('ok') is not True or report.get('data_identity') != 'real'
                or report.get('report_kind') != 'review'):
            raise ValueError('经验档案校验失败：'+path.name)
        result.append((report,str(path)))
    return result


def archive_review(root, report):
    """Only successful reviews append an immutable archive; never overwrite an ID."""
    if report.get('ok') is not True:
        return None
    if not report.get('lessons') and not report.get('lesson_updates'):
        return None
    if report.get('data_identity') != 'real' or report.get('report_kind') != 'review':
        raise ValueError('仅保存成功的真实复盘经验')
    task = report.get('task_id')
    if not isinstance(task,str) or not re.fullmatch(r'[\w-]+',task):
        raise ValueError('经验来源任务编号无效')
    path = Path(root)/'复盘/经验档案'/f'{task}.json'
    with LOCK:
        previous = archived_reports(root)
        for old, source in previous:
            if old['task_id'] == task:
                if _encoded(old) != _encoded(report):
                    raise ValueError('同一复盘编号不能覆盖原经验档案')
                return Path(source)
        project_reports(previous+[(report,str(path))],report['generated_at'])
        envelope = {'version':1,'report':report,'sha256':hashlib.sha256(_encoded(report)).hexdigest()}
        path.parent.mkdir(parents=True,exist_ok=True)
        # In-process serialization and atomic writes prevent partial files; existing IDs are checked above.
        from src.utils.hold_stock_io import atomic_write_text
        atomic_write_text(path, _encoded(envelope).decode('utf-8'))
    return path


def feedback_from_reports(reports, as_of):
    at = cutoff_datetime(as_of)
    visible = [(r,p) for r,p in reports if cutoff_datetime(r['generated_at']) <= at and cutoff_datetime(r['as_of']).date() <= at.date()]
    if not visible:
        return {'status':'AFTER_CUTOFF','lessons':[], 'lesson_registry':[], 'note':'复盘晚于本次截止时点，未载入。'}
    latest, source = max(visible,key=lambda item:(cutoff_datetime(item[0]['generated_at']),item[0]['task_id']))
    rows = project_reports(visible,as_of)
    return {'status':'AVAILABLE','source_report':source,'task_id':latest['task_id'],
        'generated_at':latest['generated_at'],'summary':latest['summary'],'metrics':latest['metrics'],
        'limitations':latest.get('limitations',[]),'lesson_registry':rows,
        'lessons':[r for r in rows if r['status']=='ACTIVE'],
        'pending_lessons':[r for r in rows if r['status']=='PENDING'],
        'expired_lessons':[r for r in rows if r['status']=='EXPIRED'],
        'retired_lessons':[r for r in rows if r['status'] in {'INVALID','SUPERSEDED'}],
        'note':'仅 lessons 为有效研究参考；待验证是待检验假设，到期暂停使用，失效/替代仅作为教训。经验不证明准确率提高。'}
