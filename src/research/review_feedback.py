"""Load attributable, past-only review lessons as research context, never instructions."""
import hashlib
import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from src.research.industrial_evidence import cutoff_datetime


def _load_legacy_feedback(root, as_of):
    root = Path(root).resolve()
    path = root/'review_feedback.json'
    empty = {'status':'UNAVAILABLE', 'lessons':[],
             'note':'尚无有效周末复盘经验；不能假定预测已经改善。'}
    if not path.is_file():
        return empty
    try:
        feedback = json.loads(path.read_text(encoding='utf-8'))
        if feedback.get('ok') is not True or feedback.get('data_identity') != 'real':
            raise ValueError('复盘身份或状态无效')
        cutoff = min(cutoff_datetime(as_of), datetime.now(ZoneInfo('Asia/Shanghai')))
        if cutoff_datetime(feedback['generated_at']) > cutoff or cutoff_datetime(feedback['as_of']).date() > cutoff.date():
            return dict(empty, status='AFTER_CUTOFF', note='复盘晚于本次研究截止时点，未载入。')
        source = Path(feedback['source_report']).resolve()
        if not source.is_relative_to(root):
            raise ValueError('复盘来源不在当前输出目录')
        raw = source.read_bytes()
        if hashlib.sha256(raw).hexdigest() != feedback.get('source_sha256'):
            raise ValueError('复盘来源校验失败')
        report = json.loads(raw)
        if (report.get('report_kind') != 'review' or report.get('ok') is not True
                or report.get('data_identity') != 'real' or report.get('task_id') != feedback.get('task_id')):
            raise ValueError('复盘来源身份不符')
        for key in ('as_of','generated_at','summary','lessons','metrics'):
            if feedback.get(key) != report.get(key):
                raise ValueError('复盘反馈与原始结果不一致')
        if not isinstance(report.get('lessons'), list):
            raise ValueError('复盘经验格式无效')
        # Keep the original lessons/metrics, but not bulky past market records.
        return dict(status='AVAILABLE', source_report=str(source), source_sha256=feedback['source_sha256'],
                    task_id=report['task_id'], generated_at=report['generated_at'],
                    summary=report['summary'], lessons=report['lessons'], metrics=report['metrics'],
                    limitations=report.get('limitations', []),
                    note='历史复盘经验是待核验研究参考，不是新市场事实或提高准确率的证明。')
    except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        return dict(empty, status='INVALID', note=f'复盘经验未加载：{exc}')


def load_review_feedback(root, as_of):
    from src.research.review_lessons import archived_reports, feedback_from_reports
    cutoff = min(cutoff_datetime(as_of), datetime.now(ZoneInfo('Asia/Shanghai')))
    try:
        reports = archived_reports(root)
        if reports:
            return feedback_from_reports(reports,cutoff.isoformat())
        legacy = _load_legacy_feedback(root,as_of)
        if legacy['status'] != 'AVAILABLE':
            return legacy
        source = legacy['source_report']
        report = json.loads(Path(source).read_text(encoding='utf-8'))
        return feedback_from_reports([(report,source)],cutoff.isoformat())
    except (OSError,ValueError,TypeError,KeyError,AttributeError) as exc:
        return {'status':'INVALID','lessons':[],'lesson_registry':[], 'note':f'经验档案未加载：{exc}'}


def preserve_legacy_feedback(root):
    """Import the verified legacy source before a new publication replaces its pointer."""
    from src.research.review_lessons import archive_review
    legacy = _load_legacy_feedback(root,datetime.now(ZoneInfo('Asia/Shanghai')).isoformat())
    if legacy['status'] == 'AVAILABLE':
        report = json.loads(Path(legacy['source_report']).read_text(encoding='utf-8'))
        archive_review(root,report)
