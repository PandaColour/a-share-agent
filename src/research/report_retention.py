"""Calendar-month retention of published analysis reports before weekend review.

Only known final-report locations are touched. Raw evidence, Agent inputs, charts,
theses, holdings, prediction databases and review lessons are outside this scope.
"""
from calendar import monthrange
from datetime import datetime, timedelta
import hashlib
import json
import os
from pathlib import Path
import re
from uuid import uuid4
from zoneinfo import ZoneInfo

from src.research.desktop_report import validate_report
from src.utils.hold_stock_io import atomic_write_text

ZONE = ZoneInfo('Asia/Shanghai')
DAY = re.compile(r'\d{4}-\d{2}-\d{2}')
SYMBOL = re.compile(r'\d{6}\.(?:SH|SZ|BJ)')


def retention_dates(now):
    today = now.astimezone(ZONE).date() if now.tzinfo else now.date()
    year, month = (today.year, today.month-1) if today.month > 1 else (today.year-1,12)
    cutoff = today.replace(year=year,month=month,day=min(today.day,monthrange(year,month)[1]))
    return cutoff, today-timedelta(days=today.weekday())


def _safe(root, path):
    if not path.is_relative_to(root):
        return False
    return all(not p.is_symlink() for p in (path, *path.parents) if p.is_relative_to(root))


def _paths(root):
    yield root/'full_analysis.json'
    history = root/'history'
    if _safe(root,history):
        yield from history.glob('*/full_analysis.json')
    for folder in root.iterdir():
        if not folder.is_dir() or not _safe(root,folder):
            continue
        if folder.name=='大盘' or SYMBOL.fullmatch(folder.name):
            yield from folder.glob('????-??-??.json')
        runs = folder/'runs' if DAY.fullmatch(folder.name) else (folder if folder.name=='runs' else None)
        if runs is None or not runs.is_dir() or not _safe(root,runs):
            continue
        for current, directories, files in os.walk(runs,followlinks=False):
            directories[:] = sorted(d for d in directories if d not in {
                'base','agents','inputs','verification','validation','test','tests','mock','demo'}
                and _safe(root,Path(current)/d))
            if 'outcome.json' in files:
                yield Path(current)/'outcome.json'


def _digest(content):
    return hashlib.sha256(content).hexdigest()


def _discover(root, today, skipped):
    records = []
    for path in sorted(set(_paths(root))):
        if not _safe(root,path) or not path.is_file():
            continue
        try:
            raw = path.read_bytes()
            report = json.loads(raw)
            if report.get('report_kind') not in {'selection','prediction'}:
                continue
            validate_report(report)
            if any(not SYMBOL.fullmatch(row['symbol']) for row in report['stocks']):
                raise ValueError('报告包含无法确认的股票代码')
            if DAY.fullmatch(path.stem):
                if path.parent.name == '大盘':
                    if report['report_kind'] != 'selection':
                        raise ValueError('大盘日报类型不符')
                elif (report['report_kind'] != 'prediction' or len(report['stocks']) != 1
                      or report['stocks'][0]['symbol'] != path.parent.name):
                    raise ValueError('个股日报与目录股票身份不符')
            stamp = datetime.fromisoformat(report['generated_at'])
            stamp = stamp.replace(tzinfo=ZONE) if stamp.tzinfo is None else stamp.astimezone(ZONE)
            day = stamp.date()
            if day > today:
                continue
            if DAY.fullmatch(path.stem) and path.stem != day.isoformat():
                raise ValueError('日报文件日期与生成日期不符')
            records.append(dict(path=path,raw=raw,report=report,stamp=stamp,day=day))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            skipped.append({'path':str(path),'reason':str(exc)})
    return records


def _plan(root, now):
    cutoff, week = retention_dates(now)
    today = now.astimezone(ZONE).date() if now.tzinfo else now.date()
    skipped = []
    records = _discover(root,today,skipped)
    protected, winners, candidates = set(), {}, {}
    for item in records:
        path, report, day = item['path'], item['report'], item['day']
        # The current week's stock runs, including same-day reruns, stay intact.
        if report['report_kind']=='prediction' and day >= week:
            protected.update((path,path.with_suffix('.md')))
            continue
        for candidate in (path,path.with_suffix('.md')):
            if _safe(root,candidate) and candidate.is_file():
                candidates[candidate] = candidate.read_bytes()
        if day < cutoff or day.weekday()!=0:
            continue
        # A concurrent aggregate cannot supply a stock's original publication time.
        if report['report_kind']=='prediction' and ('stock_runs' in report or str(report.get('task_id','')).startswith('holding-')):
            continue
        symbols = [None] if report['report_kind']=='selection' else [r['symbol'] for r in report['stocks']]
        for symbol in symbols:
            if symbol is not None and not SYMBOL.fullmatch(symbol):
                continue
            destination = root/(symbol or '大盘')/f'{day}.json'
            key = (symbol,day)
            rank = (item['stamp'],path==destination,str(path))
            if key not in winners or rank > winners[key][0]:
                winners[key] = (rank,item,destination,symbol)
    # Dated Markdown exports may survive a formerly removed JSON marker.
    for folder in root.iterdir():
        if not _safe(root,folder) or not folder.is_dir() or not (folder.name=='大盘' or SYMBOL.fullmatch(folder.name)):
            continue
        for path in folder.glob('????-??-??.md'):
            if not _safe(root,path) or path.with_suffix('.json').exists() or not path.is_file():
                continue
            try:
                day = datetime.strptime(path.stem,'%Y-%m-%d').date()
            except ValueError:
                continue
            if day > today:
                continue
            keep = day>=cutoff and (day.weekday()==0 or (folder.name!='大盘' and day>=week))
            if keep:
                protected.add(path)
            else:
                candidates[path] = path.read_bytes()
    writes = {}
    for _, item, destination, symbol in winners.values():
        report = item['report']
        if symbol is not None and len(report['stocks'])!=1:
            report = dict(report,stocks=[r for r in report['stocks'] if r['symbol']==symbol],monitored_symbols=[symbol])
            raw = json.dumps(report,ensure_ascii=False,indent=2,allow_nan=False).encode()
        else:
            raw = item['raw']
        source_md = item['path'].with_suffix('.md')
        if report is item['report'] and _safe(root,source_md) and source_md.is_file():
            markdown = source_md.read_bytes()
        else:
            from src.research.daily_reports import _markdown_report
            markdown = _markdown_report(report,str(item['day']),symbol).encode()
        for path, content in ((destination,raw),(destination.with_suffix('.md'),markdown)):
            if not _safe(root,path):
                raise ValueError(f'报告目标包含符号链接，停止清理：{path}')
            # Never replace an unrecognized JSON file with a retained report.
            if path.suffix=='.json' and path.exists() and path not in {r['path'] for r in records}:
                raise ValueError(f'目标日报未通过校验，停止清理：{path}')
            protected.add(path)
            if not path.exists() or path.read_bytes()!=content:
                writes[path] = content
    deletions = {p:raw for p,raw in candidates.items() if p not in protected}
    return records, writes, deletions, dict(
        status='PLANNED',executed_at=now.isoformat(),cutoff_date=str(cutoff),week_start=str(week),
        rule='近一个自然月；选股只留周一最后一份；个股本周全部、往周只留周一最后一份；无周一不替代。',
        kept_reports=sorted(str(p) for p in protected if p.suffix=='.json'),
        planned_deletions=[{'path':str(p),'sha256':_digest(raw),'bytes':len(raw)} for p,raw in deletions.items()],
        consolidated_reports=[str(p) for p in writes if p.suffix=='.json'],
        deleted=[],deleted_count=0,skipped=skipped)


def cleanup_analysis_reports(output_dir, *, now=None, dry_run=False):
    root = Path(output_dir).expanduser().resolve()
    now = now or datetime.now(ZONE)
    if not root.is_dir():
        raise ValueError('报告输出目录不存在')
    records, writes, deletions, result = _plan(root,now)
    if dry_run:
        return result
    journal = root/'复盘'/'cleanup'/f'{now:%Y%m%dT%H%M%S}-{uuid4().hex[:8]}.json'
    if not _safe(root,journal):
        raise ValueError('清理清单路径包含符号链接')
    result['manifest_path'] = str(journal)
    def save():
        atomic_write_text(journal,json.dumps(result,ensure_ascii=False,indent=2))
    save()
    try:
        # Check the entire source set before touching any report. A failure aborts review.
        for item in records:
            if not _safe(root,item['path']) or item['path'].read_bytes()!=item['raw']:
                raise RuntimeError('报告在清理规划后发生变化，停止清理')
        # Preserve the tiny conclusion timeline before removing old full reports.
        from src.research.conclusion_changes import archive_conclusions
        for item in records:
            archive_conclusions(item['report'], root)
        for path,content in writes.items():
            if not _safe(root,path):
                raise RuntimeError('报告路径发生变化，停止清理')
            atomic_write_text(path,content.decode('utf-8'))
        for path,raw in deletions.items():
            if not _safe(root,path) or path.read_bytes()!=raw:
                raise RuntimeError('待删除报告已变化，停止清理')
            path.unlink()
            result['deleted'].append(str(path))
            result['deleted_count'] += 1
        result['status'] = 'COMPLETE'
    except Exception as exc:
        result.update(status='FAILED',error=str(exc))
        save()
        raise RuntimeError(f'报告清理失败：{exc}；清单：{journal}') from exc
    save()
    return result
