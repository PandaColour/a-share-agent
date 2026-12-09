"""MEDIA explains a frozen Monday baseline; prices and scores remain host-owned."""
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile
from uuid import uuid4

from src.agents.prompts import render_prompt
from src.agents.runtime import AgentRuntime
from src.research.agent_settings import resolve_agent_settings
from src.research.contracts.task import AgentTask
from src.research.run_workspace import create_run_workspace, save_base
from src.research.wechat_article import ZONE, article_path, today


def build_weekly_article_inputs(root, day):
    from src.research.weekly_baseline import build_weekly_article_inputs as build
    return build(root, day)


def _prose(value, label, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f'{label} 必须为 1—{limit} 字的短文')
    if re.search(r'\d\s*(?:%|％|个百分点|元|亿元)', value):
        raise ValueError(f'{label} 不得另写收益或价格数字，程序会原样展示核验值')


def validate_weekly_text(text, context):
    allowed = {'layout','title','deck','design','hotspots','selection_notes','holding_notes','lessons'}
    if not isinstance(text, dict) or set(text) != allowed or text.get('layout') != 'weekly-review':
        raise ValueError('复盘公众号必须使用 weekly-review 结构')
    _prose(text['title'], '标题', 40)
    _prose(text['deck'], '开篇', 180)
    design = text['design']
    if not isinstance(design, dict) or set(design) != {'background','ink','accent'} or any(
            not isinstance(c, str) or not re.fullmatch(r'#[0-9a-fA-F]{6}', c) for c in design.values()):
        raise ValueError('design 必须提供 background/ink/accent 三种 #RRGGBB 颜色')
    from src.research.wechat_cards import contrast
    if contrast(design['background'], design['ink']) < 4.5 or contrast(design['background'], design['accent']) < 3:
        raise ValueError('背景、正文与强调色对比不足')
    for key, source, keys in [('selection_notes','selection_rows',{'symbol','assessment','reason','evidence_ids','original_summary'}),
                              ('holding_notes','holding_rows',{'symbol','reason'})]:
        rows = text[key]
        if not isinstance(rows, list) or any(not isinstance(r,dict) or set(r)!=keys for r in rows):
            raise ValueError(f'{key} 字段不符，不允许返回或改写预测数字')
        if [r['symbol'] for r in rows] != [r['symbol'] for r in context[source]]:
            raise ValueError(f'{key} 必须按输入顺序完整覆盖周一样本，不增删、不重复')
        for row, original in zip(rows, context[source]):
            if key == "selection_notes":
                _prose(row["original_summary"], "周一理由摘要", 70)
                if not original.get("original_reason") and row["original_summary"] != "周一原报告未记录选股理由":
                    raise ValueError("原理由缺失时必须写：周一原报告未记录选股理由")
                refs = row["evidence_ids"]
                if not isinstance(refs,list) or any(not isinstance(ref,str) or ref not in original.get("evidence",[]) for ref in refs):
                    raise ValueError("选股复盘只能引用本次冻结复盘的业务证据")
                if row["assessment"] in {"获得支持","出现反证"} and (not refs or not set(refs) <= set(original.get("business_evidence_ids", []))):
                    raise ValueError("缺少本周业务证据，不能确认原逻辑获得支持或出现反证")
            _prose(row['reason'], key+'理由', 100)
            if key == 'selection_notes' and row['assessment'] not in {'获得支持','仍待验证','出现反证','资料不足'}:
                raise ValueError('选股逻辑验证状态无效')
    hotspots = text['hotspots']
    names = {r['name'] for r in context['hotspots']}
    if not isinstance(hotspots,list) or len(hotspots)>3 or (names and not hotspots):
        raise ValueError('有热点时须选择 1—3 个，无真实热点时不编造')
    seen = set()
    for row in hotspots:
        if not isinstance(row,dict) or set(row) != {'name','production','consumption','change','next_check'}:
            raise ValueError('热点须含名称、生产、消费、变化、下一步验证')
        if row['name'] not in names or row['name'] in seen:
            raise ValueError('热点重复或不是周一基线热点')
        seen.add(row['name'])
        for key in ('production','consumption','change','next_check'):
            _prose(row[key], key, 100)
    if not isinstance(text['lessons'],list) or not 1<=len(text['lessons'])<=3:
        raise ValueError('经验需提供 1—3 条，不将候选经验宣称为有效规律')
    for item in text['lessons']:
        _prose(item, '经验', 130)
    return text


def _verify_sources(context):
    for source in context['sources']:
        if source.get('provenance_only'):
            continue
        with Path(source['path']).open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if digest != source['sha256']:
            raise ValueError('复盘冻结证据在写作期间发生变化，请重新核验：'+Path(source['path']).name)


def publish_weekly_article(root, context, text, *, backend):
    from src.research.weekly_docx import build_weekly_docx
    from src.research.wechat_docx import _embed_report
    validate_weekly_text(text, context)
    _verify_sources(context)
    if today() != context['as_of']:
        raise ValueError('写作已跨日，请重新选择今天的复盘结果')
    report = dict(ok=True, report_kind='article', mode='weekly_article', data_identity='real',
                  task_id=context['snapshot_id'], as_of=context['as_of'], generated_at=datetime.now(ZONE).isoformat(),
                  stocks=[], errors=[], text=text, inputs=context, backend=backend)
    data = _embed_report(build_weekly_docx(report), report)
    target = article_path(root, context['as_of'])
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, pending = tempfile.mkstemp(prefix='.weekly-', suffix='.docx', dir=target.parent)
    try:
        with os.fdopen(fd,'wb') as stream:
            stream.write(data); stream.flush(); os.fsync(stream.fileno())
        os.replace(pending, target)
    finally:
        Path(pending).unlink(missing_ok=True)
    print(f'[复盘公众号] DOCX 已保存：{target}', flush=True)
    return report


def run_weekly_article(args, *, runtime=None):
    day = today()
    if getattr(args,'as_of',None) and str(args.as_of)[:10] != day:
        raise ValueError('复盘公众号只允许生成今天的复盘文章')
    root = Path(args.output_dir).resolve()
    print('[复盘公众号] 核验成功复盘与本周周一原始报告', flush=True)
    context = build_weekly_article_inputs(root, day)
    task_id = 'weekly-article-'+uuid4().hex[:12]
    context = dict(context, snapshot_id=task_id)
    work = create_run_workspace(root, task_id, as_of=day, mode='weekly_article')
    settings = resolve_agent_settings(args)
    backend = settings['role_backends'].get('MEDIA', settings['default_backend'])
    runtime = runtime or AgentRuntime()
    try:
        source = save_base(work, 'weekly_article_inputs.json', context)
        correction = ''
        for attempt in range(2):
            task = AgentTask(task_id=f'{task_id}-MEDIA-{attempt+1}', role='MEDIA', as_of=day,
                snapshot_id=task_id, output_dir=str(work/'agents/media'/f'attempt-{attempt+1}'),
                agent_type=backend, snapshot_ref=str(source), timeout_seconds=None)
            prompt = render_prompt('weekly_article', context=json.dumps(context, ensure_ascii=False, allow_nan=False), correction=correction)
            print(f'[复盘公众号] {backend} MEDIA 开始写作，第 {attempt+1} 次尝试', flush=True)
            result = runtime.execute(task, message=prompt)
            if getattr(result.status,'value',result.status) != 'SUCCESS' or not result.payload:
                raise RuntimeError('复盘公众号 Agent 未完成：'+str(result.error_message or '无有效返回'))
            try:
                text = validate_weekly_text(result.payload.get('text'), context)
                break
            except ValueError as exc:
                if attempt: raise
                correction = '校验失败，请修正：'+str(exc)
                print('[复盘公众号] '+correction, flush=True)
        return publish_weekly_article(root, context, text, backend=backend)
    finally:
        from src.research.wechat_cleanup import cleanup_article_work
        cleanup_article_work(work)
