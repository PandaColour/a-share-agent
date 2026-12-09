"""Real-data, real-Agent full analysis composed from existing research capabilities."""
from __future__ import annotations

import json
import math
import uuid
import threading
from dataclasses import asdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from src.research.agent_settings import resolve_agent_settings
from src.research.live_agents import LiveResearchAgents, TRACKING_ROLES
from src.research.live_data import LiveSnapshotProvider
from src.research.run_summary import write_summary
from src.research.run_workspace import create_run_workspace, save_base
from src.research.tracking.indicators import compute_price_indicators
from src.research.tracking.workflow import TrackingWorkflow
from src.research.decision.engine import DecisionEngine
from src.research.decision.ports import DecisionInput, EvidenceBundle, PositionView, RiskSnapshot, ThesisView
from src.research.evidence_scope import filter_evidence_records, is_business_evidence, tracking_context_records


def monitor_decision(symbol, industry, skeptic, metadata):
    if skeptic.get('veto'):
        return False, '独立反证否决：' + skeptic.get('conclusion', '')
    if not industry.get('monitor_recommended'):
        return False, industry.get('conclusion', '产业证据不足')
    if not metadata.get('company') or f'company:{symbol}' not in industry.get('evidence_ids', []):
        return False, '缺少可追溯公司证据'
    if not industry.get('invalidation_conditions'):
        return False, '长期假设缺少失效条件'
    return True, industry['conclusion']


class _Universe:
    def __init__(self, symbols):
        self.symbols = symbols

    def list_active_symbols(self):
        return [{'symbol':symbol} for symbol in self.symbols]


class _Snapshot:
    def __init__(self, snapshot):
        self.snapshot = snapshot

    def get_tracking_snapshot(self, as_of, symbols):
        return self.snapshot


def _build_context(snapshot, metadata, pool=None):
    stocks, evidence_ids = {}, {}
    for symbol, bars in snapshot.bars.items():
        info = metadata[symbol]
        stats = compute_price_indicators(bars)
        vol = stats['dimensions']['volatility']['value']
        drift = stats.get('returns_mean', 0) * 500
        sigma5 = vol * math.sqrt(5) * 100
        current_records = tracking_context_records(info, symbol, snapshot.as_of)
        evidence = [f'bars:{symbol}', *(record['id'] for record in current_records)]
        business_evidence = [record['id'] for record in current_records if is_business_evidence(record, symbol)]
        events = [dict(record, evidence_id=record['id']) for record in current_records
                  if record['id'].startswith(f'event:{symbol}:')]
        selected = (pool or {}).get(symbol, {})
        thesis = selected.get('thesis')
        original_evidence = thesis.get('evidence_catalog', []) if isinstance(thesis, dict) else []
        eligible = filter_evidence_records(original_evidence, symbol, snapshot.as_of)
        evidence.extend(record['id'] for record in eligible)
        business_evidence.extend(record['id'] for record in eligible if is_business_evidence(record, symbol))
        evidence = list(dict.fromkeys(evidence))
        evidence_ids[symbol] = set(evidence)
        stocks[symbol] = {'name':info['name'], 'company':info.get('company', {}),
                         'events':events, 'last_bar_date':info['last_bar_date'],
                         'reference_close':bars.close[-1], 'indicators':stats,
                         'python_baseline_pct':{'mean_drift_5d':drift, 'sigma_5d':sigma5,
                                                'range':[drift-sigma5, drift+sigma5]},
                         'missing_information':info['missing_information'], 'evidence_ids':evidence,
                         'thesis':thesis, 'thesis_evidence_catalog':original_evidence,
                         'business_evidence_ids':list(dict.fromkeys(business_evidence)),
                         'thesis_status':thesis.get('status', 'UNKNOWN') if isinstance(thesis, dict) else 'UNKNOWN',
                         'thesis_missing_reason':None if isinstance(thesis, dict) else '旧股票池未提供原始投资假设，长期有效性未知'}
    return {'snapshot_id':snapshot.snapshot_id, 'as_of':snapshot.as_of, 'stocks':stocks}, evidence_ids


def _research_roles(agents, context, symbols, evidence_ids, mode):
    # Independent roles share only the frozen input, never each other's short-term opinions.
    enriched = context.get('holding_version') == 2
    roles = ['EVENT', 'FLOW', 'RISK'] if enriched else list(TRACKING_ROLES)
    outputs, errors = {}, []
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {pool.submit(agents.run_role, role, context=context, symbols=symbols,
                               evidence_ids=evidence_ids):role for role in roles}
        for future in as_completed(futures):
            role = futures[future]
            try:
                outputs[role] = future.result()
            except Exception as exc:
                errors.append(f'{role}: {exc}')
                print(f'[{role}] 失败：{exc}', flush=True)
    if enriched and not errors:
        from copy import deepcopy
        combined = deepcopy(context)
        combined['previous_research'] = outputs
        combined_ids = {s:set(ids) for s, ids in evidence_ids.items()}
        supplements = [record for records in getattr(agents, 'supplemental_evidence', {}).values() for record in records]
        for symbol in symbols:
            eligible = filter_evidence_records(supplements, symbol, context['as_of'])
            combined['stocks'][symbol]['thesis_evidence_catalog'].extend(eligible)
            combined_ids[symbol].update(r['id'] for r in eligible)
            combined['stocks'][symbol]['evidence_ids'] = sorted(combined_ids[symbol])
        try:
            outputs['PRICE'] = agents.run_role('PRICE', context=combined, symbols=symbols, evidence_ids=combined_ids)
        except Exception as exc:
            errors.append(f'PRICE: {exc}')
    return outputs, errors


def _archive(report, results, roles, output_dir, backend):
    from src.research.contracts.archive import AgentReportRef, ForecastArchiveInput, MarketStateSnapshot
    from src.research.evaluation.archive import ForecastArchiveWriter
    from src.research.evaluation.store import ForecastArchiveStore
    from src.research.evaluation.calendar_utils import add_trading_days
    from src.utils.trading_calendar import TradingCalendar

    store = ForecastArchiveStore(Path(output_dir) / 'forecast_archive.db')
    writer = ForecastArchiveWriter(store)
    index = {row['symbol']:row for row in report['stocks']}
    for tracked in results.symbols:
        row = index[tracked.stock_code]
        if row['predicted_return_5d_pct'] is None:
            continue
        price = roles['PRICE'][tracked.stock_code]
        # Existing contract uses decimal return ranges. Source predictions use percent.
        forecast = tracked.forecast.forecast.to_dict()
        scene_names = {'UPSIDE':'bull', 'RANGE':'base', 'DOWNSIDE':'bear'}
        for scene in forecast['scenarios']:
            key = scene_names[str(scene['kind']).upper()]
            low, high = price['scenarios'][key]
            scene['return_range'] = f'{low / 100:.6f}~{high / 100:.6f}'
            scene['rationale'] = 'PRICE Agent scenario; uncalibrated; independent opinions retained'
            scene['subjective_probability'] = None
        # Horizon is precisely five exchange sessions after the explicitly shown price anchor.
        anchor = row['last_bar_date']
        row['due_trading_day'] = add_trading_days(anchor, 5, TradingCalendar())
        record_id = writer.save(ForecastArchiveInput(
            task_id=report['task_id'], symbol=tracked.stock_code, as_of=anchor,
            generated_at=report['generated_at'], snapshot_id=report['snapshot_id'],
            industry_thesis_ref=row.get('thesis_ref') or f'missing:industry-thesis:{tracked.stock_code}',
            agent_reports=[AgentReportRef(agent_type=role, direction=rep.direction.value,
                summary=rep.conclusion, report_ref=f"{report['research_artifacts']}/agents/{role.lower()}/result.json")
                for role, rep in tracked.reports.items()],
            forecast=forecast, decision_status=row['decision'],
            model_versions={'backend':report['backend'], **report['role_backends'],
                            'model':'backend-configured (see execution logs)'},
            prompt_versions={'bundle':'live-research-v1'}, market_state=MarketStateSnapshot.missing(anchor),
            predicted_mid=row['predicted_return_5d_pct']/100,
            predicted_downside=price['scenarios']['bear'][0]/100, is_mock=False,
            meta={'role_backends':report['role_backends'], 'research_as_of':report['as_of'], 'reference_close':row['reference_close'],
                  'price_adjustment':'qfq', 'intraday_generated':report['as_of'][:10] > anchor,
                  'industry_thesis_status':row.get('thesis_assessment', {}).get('status', 'UNAVAILABLE'),
                  'industry_thesis_missing':not bool(row.get('thesis_ref')),
                  'note':'Latest closed price anchor; generated_at is actual generation time, not a historical replay.'}))
        row['prediction_id'] = record_id
        row['actual_return_5d_pct'] = None
        row['settlement_status'] = 'pending'
    report['archive_db'] = str(store.db_path)



def _research_symbols(args, *, allow_empty=False):
    from src.utils.hold_stock_io import ensure_hold_stock_file, validate_stock_symbol, holding_analysis_eligible
    if getattr(args, 'symbols', None):
        raise ValueError('预测只读取输出目录下 hold_stock.json，不接受额外股票列表')
    path = ensure_hold_stock_file(args.output_dir)
    rows = json.loads(path.read_text(encoding='utf-8')).get('hold_stocks', [])
    if not isinstance(rows, list) or any(not isinstance(row, dict) for row in rows):
        raise ValueError('股票池 hold_stocks 格式无效')
    symbols = list(dict.fromkeys(validate_stock_symbol(row.get('symbol')) for row in rows
                                if holding_analysis_eligible(row, getattr(args, 'as_of', None))))
    if not symbols and not allow_empty:
        raise ValueError(f'没有符合分析条件的股票：仅分析 buy/watch 或首次入选当天的股票。请先选股或加入观察：{path}')
    return symbols


_ARCHIVE_LOCK = threading.Lock()


def _run_single_analysis(args, *, provider=None, agents=None, symbol=None, pool_rows=None, publish=True):
    """Predict only committed pool stocks; do not run stock selection or mutate the pool."""
    from src.research.daily_reports import commit_prediction_reports
    from src.utils.hold_stock_io import ensure_hold_stock_file
    from src.research.holding_inputs import holding_category
    if getattr(args, 'data_identity', 'real') != 'real':
        raise ValueError('预测仅允许真实数据，禁止模拟降级')
    if args.mode not in {'hold', 'tracking'}:
        raise ValueError('个股预测仅接受 hold 模式；全分析请使用顺序工作流')
    settings = resolve_agent_settings(args)
    output_dir = Path(args.output_dir).resolve()
    task_id = 'prediction-' + uuid.uuid4().hex[:12]
    run_dir = create_run_workspace(output_dir, task_id, as_of=args.as_of, mode='hold')
    report = {'ok': False, 'task_id': task_id, 'as_of': args.as_of,
        'generated_at': datetime.now(ZoneInfo('Asia/Shanghai')).isoformat(),
        'data_identity': 'real', 'mode': getattr(args, 'requested_mode', 'hold'), 'report_kind': 'prediction', 'stocks': [],
        'errors': [], 'research_artifacts': str(run_dir), 'limitations': [
            '预测为未校准的智能体研究估计。',
            '缺失财报全文、逐笔数据或完整新闻时会披露缺口，不生成替代资料。',
            '以最近完整日线收盘为基准，其后五个交易日为预测窗口。']}
    if getattr(args, 'selection_report', None):
        report.update(selection_report=args.selection_report, selection_task_id=args.selection_task_id)
    try:
        symbols = [symbol] if symbol else _research_symbols(args)
        pool_path = ensure_hold_stock_file(output_dir)
        pool = pool_rows or {row['symbol']: row for row in json.loads(pool_path.read_text(encoding='utf-8'))['hold_stocks']}
        report['hold_stock_path'] = str(pool_path)
        print(f'[预测] 获取股票池中 {len(symbols)} 只股票的真实资料', flush=True)
        source = provider or LiveSnapshotProvider(run_dir/'base')
        snapshot, metadata = source.collect(symbols, args.as_of)
        if snapshot.data_identity != 'real':
            raise ValueError('真实预测拒绝模拟行情快照')
        if snapshot.as_of != args.as_of or set(snapshot.bars) != set(symbols) or set(metadata) != set(symbols):
            raise ValueError('行情快照日期或股票覆盖与本次股票池不一致')
        if (snapshot.market or {}).get('publication_note') == 'current_daily_not_yet_published':
            report['limitations'].append(
                f"当日日线仍在发布等待窗口，全部股票使用 {snapshot.market['last_closed_session']} 的真实完整日线作为预测基准。")
        if hasattr(source, 'collect_holdings'):
            for code, evidence in source.collect_holdings(metadata, pool, args.as_of).items():
                metadata[code]['holding_evidence'] = evidence
        elif hasattr(source, 'collect_holding'):
            for code in symbols:
                metadata[code]['holding_evidence'] = source.collect_holding(code, metadata[code]['name'], pool[code], args.as_of)
        save_base(run_dir, 'snapshot.json', asdict(snapshot))
        save_base(run_dir, 'metadata.json', metadata)
        for symbol in symbols:
            save_base(run_dir, f'{symbol}.json', {'data_identity':'real', 'as_of':args.as_of,
                'snapshot_id':snapshot.snapshot_id, 'bars':asdict(snapshot.bars[symbol]), 'metadata':metadata[symbol]})
        report['snapshot_id'] = snapshot.snapshot_id
        context, evidence_ids = _build_context(snapshot, metadata, pool)
        from src.research.review_feedback import load_review_feedback
        from src.research.review_scope import filter_review_feedback, hotspot_names
        feedback = load_review_feedback(output_dir, snapshot.as_of)
        context['review_feedback'] = filter_review_feedback(feedback, symbols=symbols,
            hotspots=[name for symbol in symbols for name in hotspot_names(pool[symbol])])
        if all('holding_evidence' in metadata[code] for code in symbols):
            from src.research.holding_context import enrich_holding_context
            enrich_holding_context(context, evidence_ids, snapshot, metadata, pool, output_root=output_dir)
        (run_dir / 'research_context.json').write_text(json.dumps(context, ensure_ascii=False, indent=2), encoding='utf-8')
        backend = settings['default_backend']
        agents = agents or LiveResearchAgents(run_dir, backend=backend, role_backends=settings['role_backends'])
        actual_backends = getattr(agents, 'role_backends', {})
        report['role_backends'] = {role: actual_backends.get(role, settings['role_backends'].get(role, backend))
                                   for role in TRACKING_ROLES}
        backends = set(report['role_backends'].values())
        report['backend'] = next(iter(backends)) if len(backends) == 1 else 'mixed'
        roles, errors = _research_roles(agents, context, symbols, evidence_ids, 'hold')
        report['supplemental_evidence'] = getattr(agents, 'supplemental_evidence', {})
        report['errors'] = errors
        report['completed_roles'] = [role for role in TRACKING_ROLES if role in roles]
        if errors:
            save_base(run_dir, 'failure.json', report)
            return write_summary(report, output_dir) if publish else report
        roles = {role: roles[role] for role in TRACKING_ROLES}
        (run_dir / 'role_reports.json').write_text(json.dumps(roles, ensure_ascii=False, indent=2), encoding='utf-8')
        drafts = {symbol: {role: roles[role][symbol] for role in TRACKING_ROLES} for symbol in symbols}
        results = TrackingWorkflow(watchlist_port=_Universe(symbols), snapshot_port=_Snapshot(snapshot),
            drafts=drafts, output_dir=run_dir).run(as_of=args.as_of, hold_stocks=[], data_identity='real')
        if results.errors:
            raise ValueError('; '.join(results.errors))
        tracked_by_symbol = {row.stock_code: row for row in results.symbols}
        from src.research.thesis_store import assess_thesis
        engine = DecisionEngine()
        for symbol in symbols:
            info, selected = metadata[symbol], pool[symbol]
            price, tracked = roles['PRICE'][symbol], tracked_by_symbol[symbol]
            conflicts = list(tracked.forecast.disagreements)
            original_thesis = selected.get('thesis')
            assessment = assess_thesis(original_thesis, {role: roles[role][symbol] for role in TRACKING_ROLES})
            thesis_ref = original_thesis.get('thesis_ref') if isinstance(original_thesis, dict) else None
            selection_reason = selected.get('selection_reason') or '来自现有股票池，未提供大盘选股理由'
            decision = engine.decide(DecisionInput(stock_code=symbol, as_of=args.as_of,
                data_identity=snapshot.data_identity,
                thesis=ThesisView(thesis_valid=assessment['status'] == 'SUPPORTED',
                    thesis_id=original_thesis.get('thesis_id', '') if isinstance(original_thesis, dict) else '',
                    status=assessment['status'], invalidation_triggered=assessment['status'] == 'INVALIDATED'),
                evidence=EvidenceBundle(critical_gaps=list(info['missing_information']), conflicts=conflicts,
                    evidence_refs=selected.get('evidence_ids', []),
                    agent_opinions={role: roles[role][symbol] for role in TRACKING_ROLES}),
                position=PositionView(has_position=holding_category(selected, args.as_of) == 'BOUGHT',
                                      meta={'source':'hold_stock.json', 'quantity_status':'not_provided'}),
                risk=RiskSnapshot(source='independent_risk_agent'), tradable=True)).to_dict()
            report['stocks'].append({'symbol': symbol, 'name': info['name'], 'monitor': True,
                'thesis': original_thesis, 'thesis_ref': thesis_ref, 'thesis_assessment': assessment,
                'thesis_status': assessment['status'],
                'business_model': roles['EVENT'][symbol].get('business_model'),
                'prediction_reason': price.get('prediction_reason') or price['conclusion'],
                'role_conclusions': {role: roles[role][symbol]['conclusion'] for role in TRACKING_ROLES},
                'monitor_reason': selection_reason, 'selection_reason': selection_reason,
                'predicted_return_5d_pct': price.get('predicted_return_5d_pct'),
                'forecast_range_5d_pct': price.get('forecast_range_5d_pct'),
                'forecast_status': 'CONFLICT' if conflicts else ('ESTIMATE' if price.get('predicted_return_5d_pct') is not None else 'INSUFFICIENT'),
                'decision': decision['status'], 'decision_detail': decision,
                'last_bar_date': info['last_bar_date'], 'reference_close': snapshot.bars[symbol].close[-1],
                'source': info['source'], 'scenarios': price.get('scenarios'),
                'missing_information': info['missing_information'], 'actual_return_5d_pct': None,
                'conflicts': conflicts})
            if context.get('holding_version') == 2:
                from src.research.holding_context import holding_result
                report['stocks'][-1]['holding_analysis'] = holding_result(
                    symbol, context['stocks'][symbol], roles, snapshot.bars[symbol], run_dir)
                report['prediction_note'] = '一周5、一月20个交易日；百分比相对基准收盘，不是从当前时点起的剩余涨幅；当前行情未核验则剩余收益不计算。'
                report['limitations'][-1] = '以最近完整收盘为基准，一周5、一月20个交易日；未来K线仅为模型情景示意。'
        report['generated_at'] = datetime.now(ZoneInfo('Asia/Shanghai')).isoformat()
        with _ARCHIVE_LOCK:
            _archive(report, results, roles, output_dir, backend)
        report.update(ok=True, monitored_symbols=symbols, daily_reports=[])
        individual_reports = []
        for row in report['stocks']:
            single = dict(report, stocks=[row], monitored_symbols=[row['symbol']], daily_reports=[],
                          role_reports={role: {row['symbol']: roles[role][row['symbol']]} for role in TRACKING_ROLES})
            individual_reports.append(single)
        if publish:
            commit_prediction_reports(report, individual_reports, output_dir, outcome_path=run_dir / 'outcome.json')
        else:
            report['role_reports'] = roles
            (run_dir / 'outcome.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'[预测] 已生成 {len(symbols)} 份个股日报，股票池保持不变', flush=True)
        return report
    except Exception as exc:
        report.update(ok=False, errors=[*report['errors'], str(exc)])
        print(f'[预测] 失败：{exc}', flush=True)
    (run_dir / 'outcome.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    return write_summary(report, output_dir) if publish else report


def run_single_holding_analysis(args):
    """Refresh one eligible pool member without replacing global batch reports."""
    from src.research.daily_reports import write_daily_report
    from src.utils.hold_stock_io import validate_stock_symbol
    symbol = validate_stock_symbol(args.holding_symbol)
    if symbol not in _research_symbols(args):
        raise ValueError(f'{symbol} 不在当前持股分析范围内')
    report = _run_single_analysis(args, symbol=symbol, publish=False)
    if report['ok']:
        path = write_daily_report(report, args.output_dir, symbol=symbol)
        print('HOLDING_REPORT_READY ' + json.dumps({'symbol': symbol, 'path': str(path)}), flush=True)
    return report


def run_live_analysis(args, *, provider=None, agents=None, provider_factory=None, agents_factory=None):
    """Run isolated stock jobs concurrently; publish each success on the coordinator."""
    from src.utils.app_config import load_app_config
    from src.utils.hold_stock_io import ensure_hold_stock_file, load_hold_stocks, atomic_write_text
    from src.research.daily_reports import write_daily_report
    if getattr(args, 'data_identity', 'real') != 'real':
        raise ValueError('持股分析只允许真实数据')
    resolve_agent_settings(args)
    symbols = _research_symbols(args, allow_empty=True)
    if not symbols:
        stamp = datetime.now(ZoneInfo('Asia/Shanghai')).isoformat()
        report = dict(ok=True, task_id='holding-'+uuid.uuid4().hex[:12], as_of=args.as_of,
                      generated_at=stamp, started_at=stamp, data_identity='real', report_kind='prediction',
                      mode=getattr(args, 'requested_mode', 'hold'), stocks=[], errors=[], requested_symbols=[],
                      status='COMPLETE', holding_skipped=True, limitations=['没有 buy/watch 或今日新增股票，跳过逐股分析'])
        print('[持股] 无需分析的股票，已跳过；可继续公众号写作', flush=True)
        atomic_write_text(Path(args.output_dir)/'holding_progress.json', json.dumps(report, ensure_ascii=False, indent=2))
        return write_summary(report, args.output_dir)
    if len(symbols) == 1 and provider_factory is None and agents_factory is None:
        return _run_single_analysis(args, provider=provider, agents=agents)
    if provider is not None or agents is not None:
        raise ValueError('多股票注入需使用 provider_factory/agents_factory，不能共享有状态实例')
    workers = load_app_config()['holding_max_workers']
    root = Path(args.output_dir).resolve()
    pool_rows = {row['symbol']: row for row in json.loads(ensure_hold_stock_file(root).read_text(encoding='utf-8'))['hold_stocks']}
    run_dir = create_run_workspace(root, 'holding-' + uuid.uuid4().hex[:12], as_of=args.as_of, mode='hold')
    report = dict(ok=False, task_id=run_dir.name, as_of=args.as_of, data_identity='real',
                  report_kind='prediction', mode=getattr(args, 'requested_mode', 'hold'), stocks=[], errors=[],
                  research_artifacts=str(run_dir), daily_reports=[], stock_runs={}, completed_roles=[],
                  concurrency=min(workers, len(symbols)), requested_symbols=symbols, limitations=[])
    report.update(status='RUNNING', started_at=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat())
    atomic_write_text(root / 'holding_progress.json', json.dumps(report, ensure_ascii=False, indent=2))
    print(f'[持股并发] {len(symbols)} 只股票，最多同时 {report["concurrency"]} 只；每只独立会话', flush=True)

    def run_stock(code):
        print(f'[持股任务] {code} 开始', flush=True)
        return _run_single_analysis(args, symbol=code, pool_rows=pool_rows, publish=False,
            provider=provider_factory(code) if provider_factory else None,
            agents=agents_factory(code) if agents_factory else None)

    with ThreadPoolExecutor(max_workers=report['concurrency'], thread_name_prefix='holding-stock') as executor:
        futures = {executor.submit(run_stock, code): code for code in symbols}
        for future in as_completed(futures):
            code = futures[future]
            try:
                single = future.result()
                report['stock_runs'][code] = {'ok':single['ok'], 'research_artifacts':single['research_artifacts'],
                                              'errors':single.get('errors', [])}
                if not single['ok']:
                    raise ValueError('; '.join(single.get('errors', [])) or '单股研究失败')
                path = write_daily_report(single, root, symbol=code)
                report['daily_reports'].append(str(path))
                report['stocks'].extend(single['stocks'])
                for key in ('role_backends', 'backend', 'archive_db', 'completed_roles'):
                    report[key] = single.get(key)
                # Machine-readable incremental notification, consumed only after file validation.
                print('HOLDING_REPORT_READY ' + json.dumps({'symbol':code, 'path':str(path)}, ensure_ascii=False), flush=True)
            except Exception as exc:
                report['errors'].append(f'{code}: {exc}')
                report['stock_runs'][code] = {**report['stock_runs'].get(code, {}), 'ok':False, 'errors':[str(exc)]}
                print(f'[持股任务] {code} 失败：{exc}', flush=True)
            atomic_write_text(run_dir / 'progress.json', json.dumps(report, ensure_ascii=False, indent=2))
            atomic_write_text(root / 'holding_progress.json', json.dumps(report, ensure_ascii=False, indent=2))
    report['stocks'].sort(key=lambda row: symbols.index(row['symbol']))
    report.update(ok=not report['errors'], partial=bool(report['errors'] and report['stocks']),
                  monitored_symbols=[row['symbol'] for row in report['stocks']],
                  generated_at=datetime.now(ZoneInfo('Asia/Shanghai')).isoformat())
    report['status'] = 'COMPLETE' if report['ok'] else ('PARTIAL' if report['partial'] else 'FAILED')
    report['prediction_note'] = '一周为5个交易日，一月为20个交易日；Agent情景与量化基线均为研究估计，非实际收益。'
    atomic_write_text(root / 'holding_progress.json', json.dumps(report, ensure_ascii=False, indent=2))
    atomic_write_text(run_dir / 'outcome.json', json.dumps(report, ensure_ascii=False, indent=2))
    return write_summary(report, root)
