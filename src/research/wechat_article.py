"""Write a local WeChat draft from frozen, same-day successful research only."""
from datetime import datetime
import hashlib
import json
import os
import tempfile
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from src.agents.prompts import render_prompt
from src.agents.runtime import AgentRuntime
from src.research.agent_settings import resolve_agent_settings
from src.research.contracts.task import AgentTask
from src.research.desktop_report import validate_report
from src.research.report_attention_context import attention_evidence_catalog, attention_topics_by_id, cited_evidence_ids
from src.research.run_workspace import create_run_workspace, save_base
from src.utils.hold_stock_io import atomic_write_text, holding_analysis_eligible, validate_stock_symbol

ZONE = ZoneInfo('Asia/Shanghai')
SIGNALS = {'上升买入', '高点卖出'}


def today():
    return datetime.now(ZONE).date().isoformat()


def default_article_mode(day=None):
    return 'weekly_article' if datetime.fromisoformat(day or today()).weekday() == 5 else 'article'


def article_path(root, day=None):
    return Path(root)/'自媒体'/f'{day or today()}.docx'


def _stamp(value):
    stamp = datetime.fromisoformat(value)
    return stamp.replace(tzinfo=ZONE) if stamp.tzinfo is None else stamp.astimezone(ZONE)


def _day(value):
    return _stamp(value).date().isoformat() if value else None



def discovery_label(row, day):
    """Classify the current pool admission, never a later watch/buy edit."""
    entered = row.get('first_selected_at') or (row.get('entry_origin') or {}).get('entered_at')
    try:
        if entered:
            date = _day(entered)
            return '今天发现' if date == day else ('历史跟踪' if date < day else '入池日期待补')
        # Old rows may lack admission metadata but already have dated tracking evidence.
        for key in ('analysis_tracking_started_at','watch_started_at','purchase_date'):
            if row.get(key) and _day(row[key]) < day:
                return '历史跟踪'
    except (TypeError, ValueError):
        pass
    return '入池日期待补'


def _article_market_context(context, selection):
    if not context['hotspots']:
        raise ValueError('本轮没有可用于公众号的已核验热点，市场线索仍待核验或采集不足')
    catalog = attention_evidence_catalog(selection)
    topics = attention_topics_by_id(selection)

    def evidence(value):
        records = []
        for key in dict.fromkeys(cited_evidence_ids(value)):
            if key not in catalog:
                continue
            row = catalog[key]
            excerpt = {field: row[field] for field in (
                'id', 'kind', 'title', 'name', 'source', 'api', 'symbol', 'url', 'source_url', 'issuer',
                'stage', 'policy_stage', 'published_at', 'time_precision', 'available_at',
                'session_date', 'reference_session_date', 'asset_type', 'currency', 'close', 'change_pct',
                'artifact_path') if field in row}
            body = row.get('content') or row.get('summary')
            if isinstance(body, str) and body:
                excerpt['source_excerpt'] = body[:1600]
            records.append(excerpt)
        return records

    for hotspot in context['hotspots']:
        topic = topics.get(hotspot.get('topic_id'))
        if topic is not None:
            hotspot['attention_topic'] = topic
        hotspot['evidence'] = evidence(hotspot)
    market = selection.get('market_context', {})
    return dict(context, market_context=market, market_context_evidence=evidence(market),
                context_sources=selection.get('context_sources', []),
                us_market_context=selection.get('us_market_context', {}))


def collect_article_inputs(root, day=None):
    root, day = Path(root).resolve(), day or today()
    sources = []

    def read_source(path, label):
        try:
            raw = path.read_bytes()
            data = json.loads(raw)
        except (OSError, ValueError) as exc:
            raise ValueError(f'{label}不可用：{path}') from exc
        sources.append({'path':str(path), 'sha256':hashlib.sha256(raw).hexdigest()})
        return data

    def current_report(path, kind, label):
        report = read_source(path, label)
        validate_report(report)
        if report.get('report_kind') != kind or report.get('errors') or report.get('partial'):
            raise ValueError(f'{label}未成功完成')
        if _day(report.get('generated_at')) != day or _day(report.get('as_of')) != day:
            raise ValueError(f'{label}不是当天新结果，请先完成今天的分析')
        return report

    selection = current_report(root/'大盘'/f'{day}.json', 'selection', '选股报告')
    pool = read_source(root/'hold_stock.json', '股票池')
    rows = pool.get('hold_stocks') if isinstance(pool, dict) else None
    if not isinstance(rows, list):
        raise ValueError('股票池 hold_stocks 格式无效')
    eligible = {validate_stock_symbol(r['symbol']):r for r in rows if holding_analysis_eligible(r, day)}
    selected = {r['symbol']:r for r in selection['stocks']}
    # A newer failed/running attempt must not silently fall back to an older success today.
    attempts = []
    for filename in ('full_analysis.json', 'holding_progress.json'):
        path = root/filename
        if not path.exists():
            sources.append({'path':str(path), 'sha256':None})
            continue
        latest = read_source(path, '运行状态')
        stamp = latest.get('started_at') or latest.get('generated_at') or latest.get('as_of')
        if _day(stamp) == day and (latest.get('ok') is not True or latest.get('status') in {'RUNNING','CANCELLED'}):
            attempts.append(latest)
    holdings = {}
    for symbol, pool_row in eligible.items():
        report = current_report(root/symbol/f'{day}.json', 'prediction', f'{symbol} 持股报告')
        if [r['symbol'] for r in report['stocks']] != [symbol]:
            raise ValueError(f'{symbol} 持股报告股票不匹配')
        if _stamp(report['generated_at']) < _stamp(selection['generated_at']):
            raise ValueError(f'{symbol} 持股报告早于最新选股，请重新分析')
        for field in ('first_selected_at', 'tracking_status_updated_at', 'watch_started_at'):
            changed = pool_row.get(field)
            if changed and _stamp(report['generated_at']) < _stamp(changed):
                raise ValueError(f'{symbol} 持股报告早于入池或跟踪状态变更，请重新分析')
        row = report['stocks'][0]
        conclusion = row.get('holding_analysis', {}).get('final_conclusion', {})
        if conclusion.get('label') not in SIGNALS | {'下探等待'}:
            raise ValueError(f'{symbol} 缺少有效持股结论')
        holdings[symbol] = {'symbol':symbol, 'name':row.get('name', pool_row.get('name',symbol)),
                            'conclusion':conclusion, 'discovery_label':discovery_label(pool_row, day), 'tracking_status':('buy' if pool_row.get('buy_flag') is True else pool_row.get('buy_flag')),
                            'generated_at':report['generated_at']}
        from src.research.wechat_tracking import tracking_summary
        snapshot = None
        artifacts = report.get('research_artifacts')
        if artifacts:
            path = (Path(artifacts)/'base'/'snapshot.json').resolve()
            if path.is_relative_to(root):
                if path.is_file():
                    try:
                        snapshot = read_source(path, '持股行情快照')
                    except ValueError:
                        pass
                else:
                    sources.append({'path':str(path), 'sha256':None})
        holdings[symbol]['tracking_performance'] = tracking_summary(pool_row, report, snapshot)
    for attempt in attempts:
        stamp = _stamp(attempt.get('generated_at') or attempt.get('started_at') or attempt['as_of'])
        kind = attempt.get('report_kind')
        if kind == 'selection' and stamp >= _stamp(selection['generated_at']):
            raise ValueError('今天最新选股未成功，请先完成选股')
        affected = set(attempt.get('requested_symbols', eligible)) & eligible.keys()
        if kind == 'prediction' and any(_stamp(holdings[s]['generated_at']) <= stamp for s in affected):
            raise ValueError('今天最新持股尝试未全部成功，请完成持股分析后再写公众号')
    new = []
    for symbol, pool_row in eligible.items():
        origin = pool_row.get('entry_origin') or {}
        row = selected.get(symbol, pool_row)
        is_selection = symbol in selected or (pool_row.get('selection_reason') and origin.get('hotspot_context'))
        if is_selection and origin.get('selection_source') != 'manual' and _day(pool_row.get('first_selected_at')) == day:
            new.append({key:row.get(key) for key in ('symbol','name','selection_reason','hotspot_roles','business_model','next_stage_catalyst','selection_status','review','missing_information')}
                       | {'holding_conclusion':holdings[symbol]['conclusion'], 'discovery_label':holdings[symbol]['discovery_label']})
    hotspots = [dict(h, supply_chains=[g for g in selection.get('supply_chains', []) if g.get('hotspot_id') == h.get('id')])
                for h in selection.get('hotspots', [])]
    # Earlier same-day admissions remain today's new stocks even after a later selection run.
    seen_hotspots = {(h['name'], h.get('heat_reason')) for h in hotspots}
    for row in new:
        if row['symbol'] in selected:
            continue
        for hotspot in eligible[row['symbol']].get('entry_origin', {}).get('hotspot_context', []):
            key = (hotspot.get('name'), hotspot.get('heat_reason'))
            if key not in seen_hotspots:
                hotspots.append(dict(hotspot, selected_symbols=[row['symbol']]))
                seen_hotspots.add(key)
    from src.research.wechat_cards import prepare_hotspots
    context = prepare_hotspots({'as_of':day, 'selection_task_id':selection['task_id'], 'hotspots':hotspots,
            'new_stocks':new, 'holding_count':len(holdings),
            'tracking_count':sum(r.get('buy_flag') in {'buy','watch',True} for r in eligible.values()),
            'sources':sources}, selected, holdings)
    from src.research.wechat_topics import select_article_topics
    context = select_article_topics(context, holdings)
    if selection.get('report_version', 1) >= 5:
        return _article_market_context(context, selection)
    return context


def validate_article_text(text, context):
    if not isinstance(text, dict):
        raise ValueError('公众号 text 必须为结构对象')
    if text.get('layout') == 'hotspot-cards':
        from src.research.wechat_cards import validate_cards
        return validate_cards(text, context)
    compact = text.get('layout') == 'relationship-table'
    keys = ('title','hotspots','production','consumption') if compact else ('title','hotspots','logic')
    for key in keys:
        if not isinstance(text.get(key),str) or not text[key].strip():
            raise ValueError(f'公众号缺少 {key}')
    for section in ('new_stocks','tracking_signals'):
        entries = text.get(section)
        if not isinstance(entries,list) or any(not isinstance(r,dict) for r in entries):
            raise ValueError('公众号股票段落格式错误')
        symbols = [r.get('symbol') for r in entries]
        if symbols != [r['symbol'] for r in context[section]]:
            raise ValueError('公众号股票集合/顺序与核验名单不一致，不能重复、漏写或新增股票')
        if any(not isinstance(r.get('reason'),str) or not r['reason'].strip() for r in entries):
            raise ValueError('股票介绍缺少理由')
    if compact:
        for key, limit in (('title',24),('hotspots',50),('production',40),('consumption',40)):
            if len(text[key]) > limit:
                raise ValueError(f'图解 {key} 请压缩至 {limit} 字以内')
        for section in ('new_stocks','tracking_signals'):
            for row in text[section]:
                if len(row['reason']) > 36 or '\n' in row['reason']:
                    raise ValueError('每股只保留一句理由，最多36字，不换行')
        for row, source in zip(text['new_stocks'], context['new_stocks']):
            if row.get('side') not in {'PRODUCTION','CONSUMPTION'}:
                raise ValueError('新增股票必须指定生产端或消费端')
            roles = {r.get('side') for r in source.get('hotspot_roles') or []}
            if roles and row['side'] not in roles:
                raise ValueError('股票端归属必须与选股报告一致')
    return text


def _compact_markdown(text, context):
    def cell(value):
        return value.replace('|', r'\|').replace('\n',' ')
    ends = {'PRODUCTION':cell(text['production']), 'CONSUMPTION':cell(text['consumption'])}
    for row, source in zip(text['new_stocks'], context['new_stocks']):
        label = source['holding_conclusion']['label']
        ends[row['side']] += '<br>' + cell(f"↓ {source['name']}{'（'+source['discovery_label']+'）' if source.get('discovery_label') else ''} · 观察中，期待爆发 · {label}：{row['reason']}")
    lines = [f"# {text['title']}", '', f"研究日期：{context['as_of']}", '',
             '## 当前热点', '', text['hotspots'], '',
             '### 生产输入', '', ends['PRODUCTION'], '',
             '### 消费输出', '', ends['CONSUMPTION'], '',
             '## 跟踪股票', '', '| 名称 | 当前结论 | 一句理由 |', '| --- | --- | --- |']
    for row, source in zip(text['tracking_signals'], context['tracking_signals']):
        name = cell(source['name'])
        if source.get('discovery_label'):
            name += '<br>'+source['discovery_label']
        lines.append(f"| {name} | {source['conclusion']['label']} | {cell(row['reason'])} |")
    if not text['tracking_signals']:
        lines += ['暂无其他跟踪股票。']
    return '\n'.join(lines)+'\n'


def article_markdown(text, context):
    if text.get('layout') == 'relationship-table':
        return _compact_markdown(text, context)
    lines = [f"# {text['title']}", '', f"研究日期：{context['as_of']}", '',
             '## 一、最近热点', '', text['hotspots'], '',
             '## 二、生产 → 热点 → 消费', '', text['logic'], '',
             '## 三、今日新增选股', '']
    for row, source in zip(text['new_stocks'], context['new_stocks']):
        lines.extend([f"### {source.get('name') or row['symbol']}（{row['symbol']}）· 观察中，期待爆发", '', row['reason'], ''])
    if not text['new_stocks']:
        lines += ['今天没有新增选股。', '']
    lines += ['## 四、当前跟踪状态', '']
    for row, source in zip(text['tracking_signals'], context['tracking_signals']):
        lines.extend([f"### {source['name']}（{row['symbol']}）· {source['conclusion']['label']}", '', row['reason'], ''])
    if not text['tracking_signals']:
        lines += ['当前没有 buy/watch 股票。' if not context['tracking_count'] else
                  '当前跟踪股票已在第三部分介绍，本节没有其他股票。', '']
    lines += ['本文依据当日研究报告整理。“期待爆发”表示待验证的观察方向，不代表已确认上涨；文中结论为研究判断。']
    return '\n'.join(lines)+'\n'


def run_article(args, *, runtime=None):
    day = today()
    if getattr(args,'as_of',None) and _day(args.as_of) != day:
        raise ValueError('公众号只允许使用今天的研究结果')
    if default_article_mode(day) == 'weekly_article':
        from src.research.weekly_article import run_weekly_article
        print('[自媒体] 周六使用复盘公众号，不读取当天选股报告', flush=True)
        return run_weekly_article(args, runtime=runtime)
    root = Path(args.output_dir).resolve()
    print('[自媒体] 核验今天选股、股票池和逐股持股报告',flush=True)
    context = collect_article_inputs(root, day)
    task_id = 'article-'+uuid4().hex[:12]
    context['snapshot_id'] = task_id
    work = create_run_workspace(root, task_id, as_of=day, mode='article')
    try:
        save_base(work, 'article_inputs.json', context)
        settings = resolve_agent_settings(args)
        backend = settings['role_backends'].get('MEDIA',settings['default_backend'])
        runtime = runtime or AgentRuntime()
        correction = ''
        for attempt in range(2):
            task = AgentTask(task_id=f'{task_id}-MEDIA-{attempt+1}',role='MEDIA',as_of=day,snapshot_id=task_id,
                             output_dir=str(work/'agents'/'media'/f'attempt-{attempt+1}'),agent_type=backend,
                             snapshot_ref=str(work/'base'/'article_inputs.json'),timeout_seconds=None)
            prompt = render_prompt('wechat_article',context=json.dumps(context,ensure_ascii=False),correction=correction)
            print(f'[自媒体] {backend} 开始写作，第 {attempt + 1} 次尝试', flush=True)
            result = runtime.execute(task,message=prompt)
            if getattr(result.status,'value',result.status) != 'SUCCESS' or not result.payload:
                raise RuntimeError('自媒体 Agent 未完成：'+str(result.error_message or '无有效返回'))
            try:
                text = validate_article_text(result.payload.get('text'), context)
                if text.get('layout') != 'hotspot-cards':
                    raise ValueError('自媒体须逐热点输出商业模式图解，layout=hotspot-cards')
                break
            except ValueError as exc:
                if attempt: raise
                correction = '前次内容校验失败，请纠正：'+str(exc)
                print(f'[自媒体] 内容校验未通过，正在修正：{exc}', flush=True)
        from src.research.wechat_images import collect_images
        print('[自媒体] 文案校验通过，开始收集配图并生成 DOCX', flush=True)
        assets = collect_images(text['hotspots'], work/'images')
        report = publish_article(root, work, context, result.payload, backend=backend, assets=assets)
        print('[自媒体] DOCX 已保存', flush=True)
        if getattr(args, 'cleanup_after_article', False):
            from src.research.process_retention import cleanup_process_files
            try:
                cleaned = cleanup_process_files(root, day=day)
                print(f"[过程清理] {cleaned['status']}：删除 {cleaned['deleted_count']} 个文件，释放 {cleaned['deleted_bytes']/1024**3:.2f} GB；结论与经验已保留", flush=True)
            except Exception as exc:
                print(f'[过程清理] 未完成：{exc}；公众号已保存', flush=True)
        return report
    finally:
        from src.research.wechat_cleanup import cleanup_article_work
        cleanup_article_work(work)


def publish_article(root, work, context, payload, *, backend, assets=None):
    """Validate and publish a real Agent result against its frozen inputs."""
    from src.research.wechat_docx import build_article_docx
    text = validate_article_text(payload.get('text'), context)
    if text.get('layout') not in {'relationship-table', 'hotspot-cards'}:
        raise ValueError('仅输出已确认的 DOCX 方案')
    day = context['as_of']
    task_id = context['snapshot_id']
    # Do not publish a draft from inputs changed while the Agent was writing.
    if today() != day:
        raise ValueError('写作已跨日，请基于新一天结果重新生成')
    for source in context['sources']:
        path = Path(source['path'])
        current_hash = hashlib.sha256(path.read_bytes()).hexdigest() if path.exists() else None
        if current_hash != source['sha256']:
            raise ValueError('写作期间研究结果或股票池已更新，请重新写公众号')
    report = dict(ok=True,report_kind='article',mode='article',data_identity='real',task_id=task_id,
                  as_of=day,generated_at=datetime.now(ZONE).isoformat(),stocks=[],errors=[],
                  text=text,article_version=5,inputs=context,backend=backend)
    if assets:
        report['illustrations'] = {key:{k:v for k,v in asset.items() if k != 'path'} for key,asset in assets.items()}
    data = build_article_docx(report, assets=assets)
    target = article_path(root,day)
    target.parent.mkdir(parents=True,exist_ok=True)
    fd, pending = tempfile.mkstemp(prefix='.article-',suffix='.docx',dir=target.parent)
    try:
        with os.fdopen(fd,'wb') as output:
            output.write(data)
            output.flush()
            os.fsync(output.fileno())
        os.replace(pending,target)
    finally:
        Path(pending).unlink(missing_ok=True)
    from src.research.wechat_cleanup import remove_legacy_article_outputs
    remove_legacy_article_outputs(root)
    print(f'[自媒体] 公众号文档已保存：{target}',flush=True)
    return report
