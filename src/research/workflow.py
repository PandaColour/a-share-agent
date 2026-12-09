"""Real market/news selection, then predictions from the committed stock pool."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

from src.research.agent_settings import resolve_agent_settings
from src.research.run_summary import write_summary
from src.research.run_workspace import create_run_workspace, save_base


def _selection(args, *, provider=None, selector=None):
    from src.research.daily_reports import commit_selection_report
    from src.research.market_news import MarketNewsProvider
    from src.research.market_selection import MarketSelectionAgents

    root = Path(args.output_dir).resolve()
    resume_dir = getattr(args, 'resume_selection_run', None)
    provenance = {}
    if resume_dir:
        from src.research.selection_resume import load_selection_resume
        snapshot, provenance = load_selection_resume(resume_dir)
        resume_dir = Path(provenance['resume_from'])
        if root.is_relative_to(resume_dir):
            raise ValueError('续跑输出目录不能位于原 run 内，原目录保持只读')
        args.as_of = snapshot['as_of']
    task_id = 'selection-' + uuid4().hex[:12]
    work = create_run_workspace(root, task_id, as_of=args.as_of, mode=args.mode)
    report = {'ok': False, 'data_identity': 'real', 'report_kind': 'selection',
              'mode': args.mode, 'task_id': task_id, 'as_of': args.as_of,
              'research_artifacts': str(work), 'stocks': [], 'errors': [], 'limitations': [], **provenance}
    if provenance:
        from src.utils.hold_stock_io import atomic_write_text
        atomic_write_text(work/'resume_manifest.json', json.dumps(provenance, ensure_ascii=False, indent=2, allow_nan=False))
    try:
        if resume_dir:
            print(f'[选股] 续跑原冻结真实快照：{resume_dir}', flush=True)
        else:
            print('[选股] 获取真实大盘、股票目录和最新新闻', flush=True)
            snapshot = (provider or MarketNewsProvider(work/'base', history_root=root)).collect(args.as_of)
        if snapshot.get('data_identity') != 'real':
            raise ValueError('大盘选股禁止模拟快照')
        save_base(work, 'market.json', snapshot)
        from src.research.review_feedback import load_review_feedback
        feedback = load_review_feedback(root, snapshot['as_of'])
        save_base(work, 'review_feedback.json', feedback)
        settings = resolve_agent_settings(args)
        researcher = selector or MarketSelectionAgents(work, settings=settings, review_feedback=feedback,
                                                      **({'resume_dir': resume_dir} if resume_dir else {}))
        result = researcher.select(snapshot)
        from src.research.selection_admissions import selection_admissions
        rows, hotspots = selection_admissions(result)
        # The selector validates evidence; the pool writer revalidates all rows
        # before changing any persistent user data.
        research_cutoff = result.get('research_cutoff', snapshot['as_of'])
        report.update(snapshot_id=snapshot['snapshot_id'], as_of=research_cutoff,
            snapshot_as_of=snapshot['as_of'], collection_mode=snapshot.get('collection_mode', 'fixed'),
            requested_research_date=args.as_of, research_cutoff=research_cutoff, market=snapshot['market'],
            hotspots=hotspots, report_version=result.get('report_version', 1),
            supply_chains=result.get('supply_chains', []),
            pending_candidates=result.get('pending_candidates', []),
            rejected_candidates=result.get('rejected_candidates', []),
            research_theses=result.get('research_theses', []),
            news=snapshot['news'], sources=snapshot.get('sources', []),
            social_attention=snapshot.get('social_attention', []), attention_sources=snapshot.get('attention_sources', []),
            market_summary=result['market_summary'], reviews=result.get('reviews', []),
            supplemental_evidence=result.get('supplemental_evidence', {}),
            operating_sources=result.get('operating_sources', []),
            major_events=result.get('major_events', []),
            major_event_coverage=result.get('major_event_coverage', {}),
            event_assessments=result.get('event_assessments', {}),
            stage_attempts=result.get('stage_attempts', []),
            role_backends=researcher.role_backends, completed_roles=['HOTSPOT', 'INDUSTRY', 'COMPANY', 'SKEPTIC'])
        if report['report_version'] >= 5:
            report.update(market_context=result['market_context'], attention_topics=result['attention_topics'],
                          commentary=snapshot.get('commentary', []), policies=snapshot.get('policies', []),
                          concept_directory=snapshot.get('concept_directory', []),
                          historical_evidence=snapshot.get('historical_evidence', []),
                          overseas_market=snapshot.get('overseas_market', []),
                          context_sources=snapshot.get('context_sources', []),
                          us_market_context=snapshot.get('us_market_context', {}))
        report['stocks'] = [dict(row, monitor=True, monitor_reason=row['selection_reason'],
                                  forecast_status='NOT_REQUESTED', decision='OBSERVE') for row in rows]
        if report['report_version'] >= 3:
            report['selected_stocks'] = report['stocks']
        report['monitored_symbols'] = [row['symbol'] for row in rows]
        report['prediction_note'] = '本报告为新闻与社交注意力驱动的产业选股，季度情景独立审核；未执行持股五日预测。'
        report['ok'] = True
        commit_selection_report(report, root, outcome_path=work / 'outcome.json')
        if report['report_version'] >= 5:
            from src.research.attention_history import save_attention_history
            try:
                save_attention_history(root, report)
            except OSError as exc:
                print(f'[选股] 报告已发布，市场线索历史保存失败：{exc}', flush=True)
        pending_count = sum(row.get('selection_status') == 'PENDING' for row in rows)
        print(f"[选股] 已更新 {report['hold_stock_path']}，本轮研究 {len(rows)} 只（含待验证 {pending_count} 只），"
              f"持续跟踪池 {report['tracking_pool_count']} 只；未执行持股五日预测", flush=True)
        return report
    except Exception as exc:
        report.update(ok=False, errors=[str(exc)])
        print(f'[选股] 失败，保留原股票池：{exc}', flush=True)
    (work / 'outcome.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return write_summary(report, root)


def run_research_workflow(args, *, market_provider=None, selector=None, prediction_runner=None):
    if getattr(args, 'data_identity', 'real') != 'real':
        raise ValueError('仅允许真实数据，禁止 Mock 或模拟降级')
    mode = {'industry': 'select', 'tracking': 'hold'}.get(args.mode, args.mode)
    if mode not in {'select', 'hold', 'both', 'review', 'article', 'weekly_article'}:
        raise ValueError(f'不支持的研究模式：{mode}')
    if getattr(args, 'resume_selection_run', None) and mode not in {'select', 'both'}:
        raise ValueError('续跑选股只允许 select 或 both 模式')
    if getattr(args, 'symbols', None):
        raise ValueError('研究范围由输出目录下 hold_stock.json 决定，不接受股票覆盖列表')
    options = SimpleNamespace(**vars(args))
    options.output_dir = str(Path(args.output_dir).resolve())
    options.mode = mode
    if getattr(args, 'holding_symbol', None):
        if mode != 'hold':
            raise ValueError('单股立刻分析仅允许 hold 模式')
        from src.research.live_analysis import run_single_holding_analysis
        return run_single_holding_analysis(options)
    if mode == 'weekly_article':
        from src.research.weekly_article import run_weekly_article
        return run_weekly_article(options)
    if mode == 'article':
        from src.research.wechat_article import run_article
        return run_article(options)
    if mode == 'review':
        from src.research.weekend_review import run_weekend_review
        return run_weekend_review(options)
    if mode in {'select', 'both'}:
        selection = _selection(options, provider=market_provider, selector=selector)
        if not selection['ok'] or mode == 'select':
            return selection
        from src.utils.hold_stock_io import load_hold_stocks
        if not load_hold_stocks(selection['hold_stock_path']):
            return selection
    if prediction_runner is None:
        from src.research.live_analysis import run_live_analysis
        prediction_runner = run_live_analysis
    options.mode = 'hold'
    options.requested_mode = mode
    if mode == 'both':
        options.selection_report = selection['daily_report']
        options.selection_task_id = selection['task_id']
    print('[预测] 重新读取输出目录下 hold_stock.json，开始逐股预测', flush=True)
    return prediction_runner(options)
