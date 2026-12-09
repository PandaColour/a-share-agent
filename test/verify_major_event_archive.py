"""Local-only verification of Dec 4 archived inputs; never invokes an AI service."""
from copy import deepcopy
import json
from pathlib import Path
from unittest.mock import patch

from src.research.event_context import attach_stock_events
from src.research.major_events import build_major_events, link_stock_events
from src.research.intraday_service import IntradayService
from src.research.intraday_state import read_json, write_json, local_time, episode_key
from src.research.monitor_quality import validate_monitor_quality, _validate_price_claims

ROOT=Path(__file__).resolve().parents[1]
SOURCE=ROOT/'outputs'
OUT=SOURCE/'verification/major-events-20261204-local'
DAY='2026-12-04'
CATALOG=read_json(SOURCE/DAY/'runs/selection-8ef75408af2e/evidence_catalog.json')


def main():
    OUT.mkdir(parents=True,exist_ok=True)
    formal=read_json(SOURCE/'大盘'/f'{DAY}.json')
    events=build_major_events(CATALOG,formal['research_cutoff'])
    summaries={'mode':'local_archive_validation_no_ai_generation','date':DAY,'selection':[], 'holding':[], 'monitor':[]}
    def is_hearing(event):
        return event.get('event_type') == 'hearing' and any(name in event['title'] for name in ('黄仁勋', '英伟达'))
    for stock in formal['selected_stocks']:
        linked=link_stock_events(events,stock,formal['research_cutoff'])
        assert any(is_hearing(e) for e in linked) == (stock['symbol'] == '002463.SZ')
        summaries['selection'].append({'symbol':stock['symbol'],'name':stock.get('name'),
            'events':[{'title':e['title'],'relationship':e['relationship']} for e in linked]})
    for symbol in ['601138.SH','300394.SZ','000977.SZ','002384.SZ','002463.SZ','300573.SZ']:
        report=read_json(SOURCE/symbol/f'{DAY}.json')
        context=read_json(Path(report['research_artifacts'])/'research_context.json')
        stock=context['stocks'][symbol]; stock['symbol']=symbol
        original_history=deepcopy(stock.get('longitudinal'))
        attach_stock_events(stock,CATALOG,context['as_of'])
        assert stock.get('longitudinal')==original_history
        hearing=[e for e in stock['major_events'] if is_hearing(e)]
        if symbol=='300573.SZ': assert not hearing
        else: assert hearing, symbol
        summaries['holding'].append({'symbol':symbol,'as_of':context['as_of'],'history_unchanged':True,
            'events':[{'title':e['title'],'relationship':e['relationship'],'segments':e['matched_sectors']} for e in hearing]})
    for symbol in ['601138.SH','300394.SZ','000977.SZ','000938.SZ','002384.SZ']:
        baseline=[r for r in read_json(SOURCE/'盯盘'/DAY/symbol/'history.json',[]) if r.get('status')=='success']
        for slot in ['11:25','11:30']:
            old=next(r for r in baseline if r['quote']['time'][11:16]==slot)
            old_input=read_json(old['input_ref']); work=Path(old['input_ref']).parent.parent
            pool=read_json(work/'inputs/pool_entry.json')
            feeds=read_json(work/'inputs/feed_snapshots.json'); daily=read_json(work/'inputs/daily_report.json')
            target=OUT/'monitor'/symbol/slot.replace(':','')
            service=IntradayService(target,client=object(),clock=lambda:local_time(old['as_of']))
            prior=[dict(r,episode=episode_key(pool)) for r in baseline if r['as_of']<old['as_of']]
            write_json(service.store.root/DAY/symbol/'history.json',prior)
            write_json(service.store.root/'latest'/f'{symbol}.json',prior[-1] if prior else {})
            write_json(service.store.root/DAY/symbol/'bars.json',old_input['bars'])
            raw=read_json(work/'inputs/activity.json');bar=dict(old['quote'],activity=raw)
            with patch('src.research.intraday_service.latest_report',return_value=(Path('frozen_daily_report'),daily)):
                context=service._context(pool,bar,feeds,target/'task',local_time(old['as_of']))
            write_json(target/'context.json',context)
            errors=[]
            try: validate_monitor_quality(old['decision'],context)
            except ValueError as exc: errors.append(str(exc))
            try:
                _validate_price_claims(old['decision'],context['monitor_quality'],[old['decision']['reason'],old['decision']['change']])
            except ValueError as exc:
                if str(exc) not in errors: errors.append(str(exc))
            hearing=[e['title'] for e in context['major_events'] if is_hearing(e)]
            assert hearing,(symbol,slot)
            summaries['monitor'].append({'symbol':symbol,'slot':slot,'as_of':old['as_of'],
                'hearing_events':hearing,'original_label':old['decision']['label'],
                'old_output_validation_errors':errors,'quality':context['monitor_quality']})
    write_json(OUT/'validation.json',summaries)
    print(json.dumps({'output':str(OUT/'validation.json'),'selection':len(summaries['selection']),
        'holding':len(summaries['holding']),'monitor':len(summaries['monitor']),
        'rejected_original_outputs':sum(bool(x['old_output_validation_errors']) for x in summaries['monitor'])},ensure_ascii=False))

if __name__=='__main__':main()
