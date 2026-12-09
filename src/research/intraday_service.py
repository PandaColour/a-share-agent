"""Watch/buy-only real intraday research. All methods run outside the UI thread."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from pathlib import Path
import json
import threading
from uuid import uuid4

from src.agents.runtime import AgentRuntime
from src.agents.prompts import render_prompt
from src.research.contracts.task import AgentTask
from src.research.tushare_data import TushareResearchClient
from src.research.intraday_state import (MonitorStore, active_stocks, episode_key, local_time,
    monitor_slot, read_json, write_json, validate_bar, validate_decision, is_suspended)
from src.research.intraday_feeds import IntradayFeeds
from src.utils.hold_stock_io import load_hold_stocks
from src.qt.report_repository import latest_report


class IntradayService:
    def __init__(self, root, *, client=None, clock=local_time, runtime_factory=AgentRuntime, quote_source=None):
        from src.research.market_activity import ACTIVITY
        self.quote_source = quote_source or ACTIVITY
        self.store = MonitorStore(root)
        self.root = self.store.root.parent
        self._client = client
        self.clock, self.runtime_factory = clock, runtime_factory
        self.lock = threading.RLock()
        self._calendar = None
        self._running = {}
        self.cancelled = threading.Event()
        self._generation = 0

    @property
    def client(self):
        # Missing/malformed credentials are a background job error, not a GUI startup crash.
        with self.lock:
            if self._client is None:
                self._client = TushareResearchClient()
            return self._client

    def stocks(self):
        return active_stocks(load_hold_stocks(self.root/'hold_stock.json'))

    def calendar(self):
        day = self.clock().date().isoformat()
        with self.lock:
            if self._calendar and self._calendar['date'] == day:
                return deepcopy(self._calendar)
            path = self.store.root/day/'calendar.json'
            cached = read_json(path, {})
            if cached.get('date') == day and type(cached.get('is_open')) is bool:
                self._calendar = cached
                return deepcopy(cached)
            date = day.replace('-', '')
            rows = self.client.query('trade_cal', {'exchange':'SSE','start_date':date,'end_date':date}, 'exchange,cal_date,is_open')
            matches = [r for r in rows if str(r.get('cal_date')) == date and str(r.get('is_open')) in {'0','1'}]
            if len(matches) != 1:
                raise ValueError('当日交易日历不可用，暂停盯盘')
            opened = str(matches[0]['is_open']) == '1'
            # Mainland exchanges share the trading dates; individual halts are separate.
            suspensions = self.client.query('suspend_d', {'trade_date':date}, 'ts_code,trade_date,suspend_timing,suspend_type') if opened else []
            value = {'date':day, 'is_open':opened, 'suspensions':suspensions,
                     'source':'tushare.trade_cal / suspend_d', 'fetched_at':self.clock().isoformat(), 'data_identity':'real'}
            write_json(path, value)
            self._calendar = value
            return deepcopy(value)

    def collect(self, kind):
        if self.cancelled.is_set() or not self.calendar()['is_open']:
            return None
        stocks = self.stocks()
        return IntradayFeeds(self.store, self.client, self.clock).collect(kind, stocks) if stocks else None

    def cancel(self):
        with self.lock:
            self.cancelled.set()
            self._generation += 1
            running = list(self._running.values())
        for runtime, task_id in running:
            if runtime is not None:
                runtime.cancel(task_id)

    def resume(self):
        self.cancelled.clear()

    def _run_cancelled(self, generation):
        return self.cancelled.is_set() or generation != self._generation

    def monitor(self, settings, publish=lambda row: None):
        started = self.clock()
        slot = monitor_slot(started)
        if slot is None or self.cancelled.is_set():
            return []
        calendar = self.calendar()
        stocks = self.stocks()
        if not calendar['is_open'] or not stocks:
            return []
        if slot.strftime('%H:%M') in {'09:30', '13:00'}:
            results = [self._status(stock, slot, '开盘观察中，等待首根完整五分钟行情') for stock in stocks]
            for value in results:
                publish(value)
            return results
        feeds = self.store.feeds(started)  # immutable copy before collection/Agent work
        quotes = self.quote_source.latest([s['symbol'] for s in stocks], started)
        rows = [dict(value, ts_code=symbol) for symbol, value in quotes.items() if not isinstance(value, Exception)]
        write_json(self.store.root/started.date().isoformat()/'quotes'/f'{slot:%H%M}.json',
                   {'requested_at':started.isoformat(),'collected_at':self.clock().isoformat(),'rows':rows})
        results, jobs = [], []
        for stock in stocks:
            symbol = stock['symbol']
            candidates = [r for r in rows if r.get('ts_code') == symbol]
            try:
                if isinstance(quotes.get(symbol), Exception):
                    raise ValueError(str(quotes[symbol]))
                if is_suspended(symbol, calendar['suspensions'], slot):
                    raise ValueError('当日停牌记录覆盖本时段，暂停判断')
                if not candidates:
                    raise ValueError('本轮分钟行情缺失；可能停牌或尚未发布')
                bar = validate_bar(max(candidates, key=lambda r:str(r.get('time',''))), symbol, slot, self.clock())
                if bar['vol'] <= 0:
                    raise ValueError('本轮没有成交，暂不判断；请核对停牌状态')
                halts = [r for r in calendar['suspensions'] if r.get('ts_code') == symbol]
                bar['daily_suspensions'] = halts
                bars_path = self.store.root/started.date().isoformat()/symbol/'bars.json'
                bars = read_json(bars_path, [])
                bars = list({b['time']:b for b in [*bars,bar]}.values())
                write_json(bars_path, bars)
                # A valid newly traded bar may follow a resumption; daily cache isn't a live halt feed.
                if quotes[symbol].get('activity'):
                    bar = dict(bar, activity=quotes[symbol]['activity'])
                jobs.append((stock, bar))
            except (ValueError, KeyError, TypeError) as exc:
                value = self._status(stock, slot, str(exc))
                results.append(value); publish(value)
        with ThreadPoolExecutor(max_workers=min(8, max(1,len(jobs))), thread_name_prefix='monitor') as executor:
            futures = [executor.submit(self.analyze_stock, stock, bar, feeds, settings) for stock,bar in jobs]
            for future in as_completed(futures):
                value = future.result()
                if value is not None:
                    results.append(value); publish(value)
        return results

    def _status(self, stock, as_of, message):
        value = {'symbol':stock['symbol'], 'episode':episode_key(stock), 'as_of':as_of.isoformat(),
                 'completed_at':self.clock().isoformat(), 'status':'unavailable','message':message,'data_identity':'real'}
        previous = self.store.latest(stock)
        valid = previous if previous.get('status') == 'success' else previous.get('last_valid')
        if valid and valid.get('status') == 'success':
            value['last_valid'] = {key: valid[key] for key in (
                'symbol', 'episode', 'status', 'as_of', 'completed_at', 'quote', 'decision', 'stale_at_completion'
            ) if key in valid}
        if self._still_active(stock):
            self.store.publish_result(value)
        return value

    def _still_active(self, stock):
        return any(episode_key(row) == episode_key(stock) for row in self.stocks())

    def analyze_stock(self, stock, bar, feeds, settings):
        symbol = stock['symbol']
        task_id = f'monitor-{symbol}-{uuid4().hex[:12]}'
        with self.lock:
            if symbol in self._running or self.cancelled.is_set():
                return None
            generation = self._generation
            self._running[symbol] = (None, task_id)
        try:
            if not self._still_active(stock):
                return None
            started = self.clock()
            # No queued work with obsolete prices, including a slow data fetch.
            if (started-local_time(bar['time'])).total_seconds() > 300:
                return self._status(stock, local_time(bar['time']), '行情已超过五分钟，等待下一轮')
            work = self.store.root/started.date().isoformat()/symbol/'runs'/task_id
            context = self._context(stock, bar, feeds, work, started)
            write_json(work/'inputs/context.json', context)
            task = AgentTask(task_id=task_id, role='MONITOR', as_of=started.isoformat(), snapshot_id=task_id,
                output_dir=str(work), stock_code=symbol, timeout_seconds=None,
                agent_type=settings['role_backends'].get('MONITOR',settings['default_backend']))
            runtime = self.runtime_factory()
            with self.lock:
                self._running[symbol] = (runtime, task_id)
            if self._run_cancelled(generation):
                return None
            decision = self._execute_monitor(runtime, task, context, generation=generation)
            if self._run_cancelled(generation) or not self._still_active(stock):
                return None
            completed = self.clock()
            value = {'symbol':symbol, 'name':stock.get('name'), 'episode':episode_key(stock),
                     'status':'success', 'data_identity':'real', 'as_of':started.isoformat(),
                     'completed_at':completed.isoformat(), 'quote':context['quote'],
                     'activity':context.get('activity'),
                     'stale_at_completion':(completed-local_time(bar['time'])).total_seconds()>300,
                     'task_id':task_id, 'agent_type':task.agent_type, 'decision':decision,
                     'feed_snapshots':{k:v['snapshot_id'] for k,v in feeds.items()},
                     'coverage':context['coverage'], 'input_ref':str(work/'inputs/context.json')}
            value['seen_event_ids'] = sorted(set(context['seen_event_ids']) | {
                row['id'] for rows in context['events'].values() for row in rows})
            self.store.publish_result(value)
            return value
        except Exception as exc:
            if self._run_cancelled(generation) or not self._still_active(stock):
                return None
            return self._status(stock, local_time(bar['time']), f'盯盘未完成：{type(exc).__name__}: {exc}')
        finally:
            with self.lock:
                self._running.pop(symbol, None)

    def _execute_monitor(self, runtime, task, context, *, generation=None):
        """One bounded corrective attempt; never publish an unchecked signal."""
        from src.research.monitor_quality import validate_monitor_quality
        from src.research.major_events import validate_event_assessments
        generation = self._generation if generation is None else generation
        correction = ''
        original_dir = task.output_dir
        original_id = task.task_id
        for attempt in range(2):
            if self._run_cancelled(generation):
                raise ValueError('盯盘已取消')
            if attempt:
                task = AgentTask(task_id=original_id+'-repair', role='MONITOR', as_of=task.as_of,
                    snapshot_id=task.snapshot_id, output_dir=str(Path(original_dir)/'repair'),
                    stock_code=task.stock_code, timeout_seconds=None, agent_type=task.agent_type)
                write_json(Path(task.output_dir)/'inputs/context.json', context)
                # Relative evidence links must continue resolving in the fresh correction workspace.
                import shutil
                shutil.copytree(Path(original_dir)/'inputs', Path(task.output_dir)/'inputs', dirs_exist_ok=True)
                with self.lock:
                    self._running[context['symbol']] = (runtime, task.task_id)
            message = render_prompt('monitor') + correction + '\n\n## 本轮输入\n' + json.dumps(context,ensure_ascii=False,allow_nan=False)
            if self._run_cancelled(generation):
                raise ValueError('盯盘已取消')
            result = runtime.execute(task, message=message)
            if self._run_cancelled(generation):
                raise ValueError('盯盘已取消')
            if result.status.value != 'SUCCESS':
                raise ValueError(result.error_message or 'MONITOR 返回失败')
            try:
                decision = validate_decision(result.payload, set(context['evidence_ids']))
                if context.get('major_events'):
                    validate_event_assessments(result.payload, context['major_events'], set(context['evidence_ids']))
                decision = validate_monitor_quality(decision, context)
            except ValueError as exc:
                write_json(Path(task.output_dir)/'quality_validation.json', {'ok':False,'error':str(exc)})
                if attempt:
                    raise
                correction = '\n\n本轮返回未通过校验：'+str(exc)+'。沿用冻结输入纠正完整结果；不得新采资料或改造事实以通过校验。上一版返回：'+json.dumps(result.payload,ensure_ascii=False)
            else:
                write_json(Path(task.output_dir)/'quality_validation.json', {'ok':True,'attempt':attempt})
                return decision

    def _context(self, stock, bar, feeds, work, started):
        symbol = stock['symbol']
        previous = self.store.latest(stock)
        if previous and (local_time(previous.get('completed_at') or previous['as_of']) > started or
                         local_time(previous['as_of']) > started or
                         local_time((previous.get('quote') or {}).get('time') or previous['as_of']).date() != local_time(bar['time']).date()):
            previous = {}
        path, report = latest_report(self.root, 'prediction', symbol)
        if report and local_time(report.get('generated_at') or report['as_of']) > started:
            path, report = None, None
        report_stock = next((r for r in (report or {}).get('stocks',[]) if r['symbol'] == symbol), {})
        # Preserve every conclusion; raw evidence remains in the canonical daily report.
        from src.research.process_retention import compact_monitor_report
        write_json(work/'inputs/daily_report.json', compact_monitor_report(report, symbol))
        write_json(work/'inputs/pool_entry.json', compact_monitor_report({'stocks':[stock]}, symbol)['stocks'][0])
        write_json(work/'inputs/feed_snapshots.json', feeds)
        history = [r for r in self.store.history(stock, started.date().isoformat(), limit=100)
                   if local_time(r['as_of']) <= started
                   and local_time(r.get('completed_at') or r['as_of']) <= started]
        write_json(work/'inputs/monitor_history.json', history)
        if previous.get('status') != 'success':
            previous = next((r for r in reversed(history) if r.get('status') == 'success'), previous)
        bars = read_json(self.store.root/started.date().isoformat()/symbol/'bars.json', [])
        quote = {key:value for key,value in bar.items() if key != 'activity'}
        bars = [r for r in [*bars,quote] if local_time(r['time']) <= local_time(bar['time'])]
        bars = sorted({r['time']:r for r in bars}.values(), key=lambda r:r['time'])[-48:]
        terms = [symbol[:6], stock.get('name','')]
        origin = stock.get('entry_origin') or {}
        terms.extend(str(origin.get(key,'')) for key in ('hotspot_name','hotspot','theme'))
        thesis = report_stock.get('thesis') or {}
        for hotspot in thesis.get('hotspot_context', []) if isinstance(thesis.get('hotspot_context'), list) else []:
            if isinstance(hotspot, dict):
                terms.append(str(hotspot.get('name') or hotspot.get('title') or ''))
        terms = [t for t in terms if len(t)>=2]
        from src.research.event_context import attach_stock_events
        linked_stock = dict(report_stock, **stock)
        # Pool records may predate today's thesis; use current business description when available.
        if report_stock.get('thesis'):
            linked_stock['thesis'] = report_stock['thesis']
        attach_stock_events(linked_stock, feeds.get('news', {}).get('items', []), started.isoformat())
        linked_ids = {r['id'] for r in linked_stock['major_event_evidence']}
        from src.research.event_context import event_record_available_at
        relevant, coverage = {}, {}
        current_event_ids = {r['id'] for feed in feeds.values() for r in feed.get('items', [])}
        retained_seen = set(previous.get('seen_event_ids', [])) & current_event_ids
        for kind in ('news','social'):
            feed = feeds.get(kind, {})
            items = [row for row in feed.get('items', [])
                     if event_record_available_at(row, started.isoformat())]
            cutoff = local_time(feed['completed_at']) if feed.get('completed_at') else None
            selected = [r for r in items if r.get('id') in linked_ids or r.get('symbol') == symbol or any(t in str(r.get('title',''))+str(r.get('content','')) for t in terms)]
            previous_feed = previous.get('feed_snapshots', {}).get(kind)
            seen = set(previous.get('seen_event_ids', []))
            selected.sort(key=lambda r:str(r.get('published_at') or r.get('observed_at') or ''), reverse=True)
            priority = [r for r in selected if r['id'] in linked_ids]
            priority.extend(r for r in selected if r['id'] not in linked_ids)
            relevant[kind] = [dict(r, new_since_previous_monitor=r['id'] not in seen) for r in priority[:25]]
            age = (started-cutoff).total_seconds() if cutoff else None
            degraded = feed.get('last_error') or age is None or age > 600 or any(s.get('status') == 'unavailable' for s in feed.get('sources',[]))
            coverage[kind] = {'status':'unavailable' if not feed else 'degraded' if degraded else 'available',
                'completed_at':feed.get('completed_at'), 'error':feed.get('last_error'),
                'snapshot_reused':previous_feed == feed.get('snapshot_id') if feed else False,
                'age_seconds':age,
                'matched':len(selected), 'included':len(relevant[kind]), 'sources':feed.get('sources',[]),
                'limitation':'当前公开列表有限样本，未匹配不等于无异动；完整快照见输入引用'}
        holding = report_stock.get('holding_analysis') or {}
        daily_id = f'daily:{symbol}:{(report or {}).get("generated_at", "missing")}'
        evidence = [r['id'] for r in bars] + [r['id'] for rows in relevant.values() for r in rows]
        if report:
            evidence.append(daily_id)
        raw_activity = bar.get('activity')
        activity = raw_activity
        if activity:
            from src.research.market_activity import compact_activity
            write_json(work/'inputs/activity.json', activity)
            evidence.append(activity['id'])
            activity = compact_activity(activity, 'inputs/activity.json')
        risk_monitor = {}
        for row in history:
            if row.get('status') != 'success':
                continue
            dec = row.get('decision') or {}
            if dec.get('label') == '高点卖出':
                risk_monitor = {k:row.get(k) for k in ('as_of','quote','decision')}
            elif (dec.get('transition') or {}).get('risk_resolution'):
                risk_monitor = {}
        for historical in (previous, risk_monitor):
            ref = (historical.get('quote') or {}).get('id')
            if ref:
                evidence.append(ref)
        context = {'as_of':started.isoformat(), 'symbol':symbol, 'name':stock.get('name'),
            'buy_flag':stock['buy_flag'], 'quote':quote, 'activity':activity, 'bars':bars, 'evidence_ids':evidence,
            'entry_reason':stock.get('selection_reason') or report_stock.get('selection_reason'),
            'entry_origin':origin, 'daily':{'id':daily_id,'generated_at':(report or {}).get('generated_at'),
                'reference_close':report_stock.get('reference_close'), 'last_bar_date':report_stock.get('last_bar_date'),
                'final_conclusion':holding.get('final_conclusion'), 'thesis_assessment':report_stock.get('thesis_assessment')},
            'previous_monitor':{'as_of':previous.get('as_of'),'decision':previous.get('decision'), 'quote':previous.get('quote')},
            'previous_risk_monitor':risk_monitor,
            'major_events':linked_stock['major_events'],
            'major_event_coverage':linked_stock['major_event_coverage'],
            'seen_event_ids':sorted(retained_seen),
            'events':relevant, 'coverage':coverage,
            'references':{'daily_report':'inputs/daily_report.json','pool_entry':'inputs/pool_entry.json',
                          'feeds':'inputs/feed_snapshots.json','monitor_history':'inputs/monitor_history.json',
                          'daily_original':str(path) if path else None}}
        from src.research.monitor_quality import build_monitor_quality_context
        context['monitor_quality'] = build_monitor_quality_context(dict(context, activity=raw_activity))
        return context
