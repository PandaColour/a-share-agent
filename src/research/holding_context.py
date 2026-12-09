"""Host enrichment and assembly shared by independent holding roles and UI."""
from pathlib import Path
import threading

from src.research.evidence_scope import filter_evidence_records, is_business_evidence
from src.research.holding_history import collect_holding_history, after_entry_market
from src.research.holding_inputs import holding_provenance, past_performance
from src.research.holding_quant import build_quantitative_outlook, render_holding_chart
from src.research.evaluation.calendar_utils import add_trading_days
from src.utils.trading_calendar import TradingCalendar

_CHART_LOCK = threading.Lock()  # matplotlib font/style caches are process-global.


def enrich_holding_context(context, evidence_ids, snapshot, metadata, pool, output_root=None):
    context['holding_version'] = 2
    from src.research.industrial_evidence import cutoff_datetime
    coverages = [metadata[s]['holding_evidence'].get('coverage', {}) for s in context['stocks']]
    if coverages and all(item.get('to') for item in coverages):
        cutoffs = [cutoff_datetime(item['to']) for item in coverages]
        # Stocks are collected sequentially; the live batch is available once
        # its last source finishes. Each stock retains its own coverage end.
        live_batch = all(item.get('cutoff_mode') == 'live_observed' for item in coverages)
        batch_cutoff = max(cutoffs) if live_batch else min(cutoffs)
        context['as_of'] = min(cutoff_datetime(context['as_of']), batch_cutoff).isoformat()
    calendar = TradingCalendar()
    for symbol, stock in context['stocks'].items():
        bars = snapshot.bars[symbol]
        provenance = holding_provenance(pool[symbol], context['as_of'])
        evidence = metadata[symbol]['holding_evidence']
        valid = filter_evidence_records(evidence['records'], symbol, context['as_of'])
        stock.update(holding_provenance=provenance, holding_evidence=dict(evidence, records=valid),
                     past_performance=past_performance(bars, provenance['entered_at']),
                     historical_bars={'dates':list(bars.dates), 'close':list(bars.close), 'volume':list(bars.volume)})
        from src.research.event_context import attach_stock_events
        attach_stock_events(stock, evidence.get('market_event_records', []), context['as_of'])
        evidence_ids[symbol].update(r['id'] for r in stock['major_event_evidence'])
        future = [add_trading_days(bars.dates[-1], n, calendar) for n in range(1,21)]
        stock['quantitative'] = build_quantitative_outlook(bars, future_dates=future)
        from src.research.forecast_reference import forecast_reference
        stock['forecast_reference'] = forecast_reference(bars.dates[-1], bars.close[-1],
            context['as_of'], metadata[symbol].get('source', '见行情证据'))
        stock['thesis_evidence_catalog'] = [*stock['thesis_evidence_catalog'], *valid,
                                           *stock['major_event_evidence']]
        evidence_ids[symbol].update(r['id'] for r in valid)
        activity = evidence.get('activity')
        if activity:
            stock['activity'] = activity
            evidence_ids[symbol].add(activity['id'])
        if output_root is not None:
            longitudinal = collect_holding_history(output_root, symbol, context['as_of'], pool[symbol])
            longitudinal['after_entry_market'] = after_entry_market(bars, longitudinal['entered_at'])
            stock['longitudinal'] = longitudinal
            original = longitudinal['original_thesis'] or {}
            original_records = filter_evidence_records(original.get('evidence_catalog', []), symbol, context['as_of'])
            catalog = {r['id']: r for r in stock['thesis_evidence_catalog']}
            for record in original_records:
                catalog.setdefault(record['id'], record)
            stock['thesis_evidence_catalog'] = list(catalog.values())
            evidence_ids[symbol].update(r['id'] for r in original_records)
            valid = filter_evidence_records(catalog.values(), symbol, context['as_of'])
        stock['business_evidence_ids'] = sorted(set(stock.get('business_evidence_ids', [])) | {
            r['id'] for r in valid if is_business_evidence(r, symbol)})
        stock['evidence_ids'] = sorted(evidence_ids[symbol])


def holding_result(symbol, stock, roles, bars, run_dir):
    quant = stock['quantitative']
    price = roles['PRICE'][symbol]
    week = {'predicted_return_pct':price.get('predicted_return_5d_pct'), 'range_pct':price.get('forecast_range_5d_pct')}
    with _CHART_LOCK:
        chart = render_holding_chart(bars, quant, Path(run_dir)/'charts'/f'{symbol}.png',
                                     agent_outlooks={'week':week, 'month':price['forecast_month']})
    result = {'version':4, 'final_conclusion':price['final_conclusion'], 'provenance':stock['holding_provenance'],
            'past_performance':stock['past_performance'], 'quantitative':quant,
            'research':{role: roles[role][symbol] for role in ('EVENT','FLOW','PRICE','RISK')},
            'major_events':stock.get('major_events', []),
            'major_event_evidence':stock.get('major_event_evidence', []),
            'week':{'horizon_sessions':5, 'due_date':quant['horizons'].get('week', {}).get('due_date'),
                    'predicted_return_pct':price.get('predicted_return_5d_pct'),
                    'range_pct':price.get('forecast_range_5d_pct'), 'reason':price['prediction_reason']},
            'month':dict(price['forecast_month'], horizon_sessions=20,
                         due_date=quant['horizons'].get('month', {}).get('due_date')),
            'coverage':stock['holding_evidence']['coverage'], 'sources':stock['holding_evidence']['sources'],
            'evidence_catalog':stock['holding_evidence']['records'], 'chart_path':chart}
    if stock.get('activity'):
        result['activity'] = stock['activity']
    if 'longitudinal' in stock:
        result.update(longitudinal=stock['longitudinal'], entry_review=roles['EVENT'][symbol]['entry_review'])
    if 'forecast_reference' in stock:
        from src.research.forecast_reference import bind_forecast
        result['version'] = 5
        result['forecast_reference'] = stock['forecast_reference']
        for horizon in ('week', 'month'):
            result[horizon] = bind_forecast(result[horizon], stock['forecast_reference'])
    return result
