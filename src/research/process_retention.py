"""Remove reproducible process artifacts, never final research or lesson history."""
from datetime import date, datetime
import json
import os
from pathlib import Path
import re
from uuid import uuid4
from zoneinfo import ZoneInfo

from src.utils.hold_stock_io import atomic_write_text

DAY = re.compile(r'\d{4}-\d{2}-\d{2}')
SYMBOL = re.compile(r'\d{6}\.(SH|SZ|BJ)')
PROCESS_DIRS = {'inputs', 'base', 'agents', 'skills', 'prompts', '.agents', '.claude', '.data_requests',
                'financial_verification', 'operating_verification', 'turns'}
PROCESS_SUFFIXES = {'.json','.jsonl','.ndjson','.md','.txt','.log','.yaml','.yml','.toml','.py','.sh','.js'}
PROCESS_FILES = {'prompt.md', 'system_prompt.md', 'raw_stdout.txt', 'raw_stderr.txt', 'execution.log',
                 'session.json', 'skills_manifest.json', 'role_reports.json', 'evidence_catalog.json'}


def compact_monitor_report(report, symbol):
    """Keep every narrative/forecast; omit other companies and repeated raw evidence.

    Canonical reports and evidence remain available via daily_original. This is a
    task input projection, never a destructive rewrite of published research.
    """
    def compact(value):
        if isinstance(value, list):
            return [compact(item) for item in value]
        if not isinstance(value, dict):
            return value
        result = {}
        for key, item in value.items():
            if key in {'evidence_catalog', 'thesis_evidence_catalog', 'supplemental_evidence'}:
                rows = item.values() if isinstance(item, dict) else item if isinstance(item, list) else []
                result[key] = [{k:r[k] for k in ('id','api','kind','title','source','source_url','url',
                    'symbol','published_at','available_at','observed_at','data_identity') if k in r}
                    for r in rows if isinstance(r,dict)]
            else:
                result[key] = compact(item)
        return result
    selected = {k:v for k,v in (report or {}).items() if k in {
        'ok','task_id','as_of','generated_at','data_identity','report_kind','errors','limitations'}}
    selected['stocks'] = [r for r in (report or {}).get('stocks',[]) if r.get('symbol')==symbol]
    return compact(selected)


def _safe(root, path):
    return path.is_relative_to(root) and all(not p.is_symlink() for p in (path,*path.parents)
                                           if p.is_relative_to(root))


def _files(root, tree):
    if not _safe(root,tree) or not tree.is_dir():
        return
    for current, dirs, files in os.walk(tree,followlinks=False):
        dirs[:] = [d for d in dirs if _safe(root,Path(current)/d)]
        for name in files:
            path = Path(current)/name
            if (_safe(root,path) and path.is_file()
                    and (path.suffix.lower() in PROCESS_SUFFIXES or path.name in PROCESS_FILES)):
                yield path


def _finished(root, run):
    for name in ('outcome.json','meta.json'):
        path=run/name
        if not _safe(root,path) or not path.is_file(): continue
        try:
            value=json.loads(path.read_text())
            if name=='outcome.json' and isinstance(value.get('ok'),bool) and value.get('generated_at'):
                return True
            if name=='meta.json' and value.get('finished_at') and value.get('status') in {'SUCCESS','FAILED','CANCELLED','TIMEOUT'}:
                return True
        except (OSError,ValueError,AttributeError): pass
    return False


def _candidates(root, day):
    # Do not remove whole runs: outcome.json and charts are durable inputs to review.
    trees = []
    for parent in (root,root/'盯盘'):
        if not _safe(root,parent) or not parent.is_dir():
            continue
        for folder in parent.iterdir():
            if not DAY.fullmatch(folder.name) or folder.name>=day or not _safe(root,folder):
                continue
            try: date.fromisoformat(folder.name)
            except ValueError: continue
            if parent == root:
                trees.append(folder/'runs')
            else:
                for stock in folder.iterdir():
                    if SYMBOL.fullmatch(stock.name): trees.append(stock/'runs')
                runs=[]
                for stock in folder.iterdir():
                    jobs=stock/'runs'
                    if SYMBOL.fullmatch(stock.name) and _safe(root,jobs) and jobs.is_dir():
                        runs.extend(jobs.iterdir())
                if runs and all(_finished(root,run) for run in runs):
                    for name in ('quotes','raw','feeds'):
                        yield from _files(root,folder/name)
    terminal={}
    for tree in trees:
        for path in _files(root,tree):
            relative = path.relative_to(tree)
            run=tree/relative.parts[0]
            if run not in terminal: terminal[run]=_finished(root,run)
            if not terminal[run]: continue
            if any(part in PROCESS_DIRS for part in relative.parts[:-1]) or path.name in PROCESS_FILES:
                # Policy HTML/PDF artifacts may still be cited by attention history.
                if (path.suffix.lower() not in {'.html','.htm','.pdf'}
                        and 'public_context' not in relative.parts
                        and not (path.name=='snapshot.json' and path.parent.name=='base')
                        and not (path.name == 'evidence_catalog.json' and len(relative.parts) == 2)):
                    yield path


def cleanup_process_files(output_dir, *, day=None, dry_run=False):
    root = Path(output_dir).expanduser().resolve()
    day = day or datetime.now(ZoneInfo('Asia/Shanghai')).date().isoformat()
    date.fromisoformat(day)
    if not root.is_dir(): raise ValueError('输出目录不存在')
    rows = []
    for path in sorted(set(_candidates(root,day))):
        info=path.stat()
        rows.append({'path':str(path.relative_to(root)),'bytes':info.st_size,'mtime_ns':info.st_mtime_ns})
    result = {'status':'PLANNED','before_date':day,'planned_bytes':sum(r['bytes'] for r in rows),
              'planned_files':len(rows),'files':rows,'deleted_bytes':0,'deleted_count':0,'skipped':[]}
    if dry_run: return result
    manifest = root/'cleanup'/f'{day}-{uuid4().hex[:10]}.json'
    if not _safe(root,manifest): raise ValueError('清理记录路径不安全')
    def save(): atomic_write_text(manifest,json.dumps(result,ensure_ascii=False,indent=2))
    save()  # Write the exact allowlisted plan before deletion.
    for row in rows:
        path=root/row['path']
        try:
            if not _safe(root,path): raise ValueError('路径变为符号链接')
            info=path.stat()
            if (info.st_size,info.st_mtime_ns)!=(row['bytes'],row['mtime_ns']):
                raise ValueError('文件已变化')
            path.unlink()
            result['deleted_bytes']+=row['bytes'];result['deleted_count']+=1
        except (OSError,ValueError) as exc:
            result['skipped'].append({'path':row['path'],'reason':str(exc)})
    result.update(status='COMPLETE' if not result['skipped'] else 'PARTIAL',manifest_path=str(manifest))
    save()
    return result


def compact_completed_monitor_inputs(output_dir):
    """One-time migration of old duplicate copies, including completed runs today.

    Only two known inputs are projected. Canonical final reports are never changed.
    A missing terminal marker leaves the entire run untouched.
    """
    root=Path(output_dir).expanduser().resolve()
    result={'compacted_count':0,'saved_bytes':0,'files':[],'skipped':[]}
    canonical={}
    for run in (root/'盯盘').glob('????-??-??/*/runs/*'):
        symbol=run.parent.parent.name
        if not SYMBOL.fullmatch(symbol) or not _finished(root,run):continue
        try:
            context_path=run/'inputs/context.json'
            if not _safe(root,context_path):continue
            context=json.loads(context_path.read_text())
            original=Path(context['references']['daily_original'])
            original=original if original.is_absolute() else root/original
            if not _safe(root,original) or not original.is_file():continue
            if original not in canonical:
                source=json.loads(original.read_text())
                canonical[original]=(source.get('task_id'),source.get('generated_at'),
                    {r['symbol'] for r in source.get('stocks',[]) if isinstance(r,dict) and isinstance(r.get('symbol'),str)})
            identity=canonical[original]
            if not all(identity[:2]) or symbol not in identity[2]:continue
        except (OSError,ValueError,KeyError,TypeError,AttributeError):continue
        for name in ('daily_report.json','pool_entry.json'):
            path=run/'inputs'/name
            if not _safe(root,path) or not path.is_file():continue
            try:
                before=path.stat();raw=path.read_bytes();value=json.loads(raw)
                if not isinstance(value,dict):continue
                if name=='daily_report.json':
                    stocks=value.get('stocks')
                    if (not isinstance(stocks,list) or not all(isinstance(r,dict) for r in stocks)
                            or sum(r.get('symbol')==symbol for r in stocks)!=1
                            or (value.get('task_id'),value.get('generated_at'))!=identity[:2]):continue
                elif value.get('symbol')!=symbol:continue
                projected=compact_monitor_report(value if name=='daily_report.json' else {'stocks':[value]},symbol)
                if name=='pool_entry.json':projected=projected['stocks'][0]
                content=json.dumps(projected,ensure_ascii=False,indent=2,allow_nan=False)
                saved=len(raw)-len(content.encode())
                if saved<=0:continue
                after=path.stat()
                if not _safe(root,path) or (before.st_size,before.st_mtime_ns)!=(after.st_size,after.st_mtime_ns):
                    raise ValueError('输入在整理期间变化，跳过')
                atomic_write_text(path,content)
                result['compacted_count']+=1;result['saved_bytes']+=saved
                result['files'].append(str(path.relative_to(root)))
            except (OSError,ValueError,TypeError,KeyError,IndexError) as exc:
                result['skipped'].append({'path':str(path),'reason':str(exc)})
    manifest=root/'cleanup'/f'monitor-compaction-{uuid4().hex[:10]}.json'
    if not _safe(root,manifest):raise ValueError('整理记录路径不安全')
    result['manifest_path']=str(manifest)
    atomic_write_text(manifest,json.dumps(result,ensure_ascii=False,indent=2))
    return result
