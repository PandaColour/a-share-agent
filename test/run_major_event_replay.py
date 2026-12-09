"""Replay today's frozen evidence through real agents without publishing to the live pool."""
from __future__ import annotations
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
import json
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from src.research.intraday_state import read_json, write_json, local_time, episode_key
from src.research.event_context import attach_stock_events
from src.research.evidence_scope import evidence_available_at

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT/'outputs'
DAY = '2026-12-04'
SELECTION = SOURCE/DAY/'runs/selection-8ef75408af2e'


def selection_replay(out):
    from src.research.market_selection import MarketSelectionAgents
    from src.research.agent_settings import load_agent_settings
    snapshot=read_json(SELECTION/'base/market.json')
    formal=read_json(SOURCE/'大盘'/f'{DAY}.json')
    cutoff=formal['research_cutoff']
    snapshot.update(as_of=cutoff, collection_mode='fixed', snapshot_id=snapshot['snapshot_id']+'-event-check-'+uuid4().hex[:6])
    # The replay checks today's existing two candidates, not a fresh universe search.
    symbols={s['symbol'] for s in formal['selected_stocks']}
    snapshot['universe']=[r for r in snapshot['universe'] if r['ts_code'] in symbols]
    archived={r['id']:r for r in read_json(SELECTION/'evidence_catalog.json') if evidence_available_at(r,cutoff)}
    original={s['symbol']:s for s in formal['selected_stocks']}
    def financial(candidates,catalog,directory,as_of):
        catalog.update(archived)
        for row in candidates:
            row['financial_baseline']=deepcopy(original[row['symbol']]['financial_baseline'])
    class FrozenSelection(MarketSelectionAgents):
        def _execute(self,role,snapshot,context,catalog,**kwargs):
            catalog.update(archived)
            context=dict(context,verification_scope='今日已入选沪电股份与格科微的定点回放；重新执行四角色。重点核对重大事件传导，其他热点可精简但所有输入重大事件须评估。只使用冻结输入和归档全文，不联网补采，不查看本目录以外的新报告；资料不足保留未知。')
            return super()._execute(role,snapshot,context,catalog,**kwargs)
    runner=FrozenSelection(out,settings=load_agent_settings(),financial_collector=financial,operating_collector=lambda *a,**k:None)
    runner._fixed_replay=True
    write_json(out/'replay_manifest.json',{'data_identity':'real','mode':'fixed_replay','source':str(SELECTION),'cutoff':cutoff,'universe':sorted(symbols)})
    result=runner.select(snapshot)
    write_json(out/'result.json',result)
    return {'ok':True,'selected':[r['symbol'] for r in result['selected_stocks']], 'pending':[r['symbol'] for r in result['pending_candidates']], 'stage_attempts':result['stage_attempts']}


def holding_replay(symbol,out):
    from src.research.live_agents import LiveResearchAgents
    from src.research.live_analysis import _research_roles
    from src.research.agent_settings import load_agent_settings
    report=read_json(SOURCE/symbol/f'{DAY}.json')
    context=read_json(Path(report['research_artifacts'])/'research_context.json')
    context['snapshot_id']+='-event-check-'+uuid4().hex[:6]
    context['verification_scope']='使用今日冻结资料回放；原始历史报告不是新判断；不得联网补采或读取截止之后数据。重点重新核对当前重大事件，并完整生成各角色报告。'
    catalog=read_json(SELECTION/'evidence_catalog.json')
    stock=context['stocks'][symbol]
    stock['symbol']=symbol
    attach_stock_events(stock,catalog,context['as_of'])
    # Maintain original history and company facts, adding scoped event evidence separately.
    stock['thesis_evidence_catalog'].extend(stock['major_event_evidence'])
    write_json(out/'replay_context.json',context)
    settings=load_agent_settings()
    runner=LiveResearchAgents(out,backend=settings['default_backend'],role_backends=settings['role_backends'])
    roles,errors=_research_roles(runner,context,[symbol],{symbol:set(stock['evidence_ids'])},'hold')
    result={'ok':not errors,'symbol':symbol,'as_of':context['as_of'],'source':report['research_artifacts'],
            'major_events':stock['major_events'],'roles':roles,'errors':errors}
    write_json(out/'result.json',result)
    return {'ok':not errors,'symbol':symbol,'errors':errors,'label':roles.get('PRICE',{}).get(symbol,{}).get('final_conclusion',{}).get('label')}


def monitor_replay(symbol,out,slots):
    from src.research.intraday_service import IntradayService
    from src.research.agent_settings import load_agent_settings
    source_history=read_json(SOURCE/'盯盘'/DAY/symbol/'history.json',[])
    baseline=[r for r in source_history if r.get('status')=='success']
    settings=load_agent_settings()
    results=[]
    for slot in slots:
        old=next(r for r in baseline if r['quote']['time'][11:16]==slot)
        old_input=read_json(old['input_ref'])
        work=Path(old['input_ref']).parent.parent
        pool=read_json(work/'inputs/pool_entry.json')
        write_json(out/'hold_stock.json',{'hold_stocks':[pool]})
        feeds=read_json(work/'inputs/feed_snapshots.json')
        daily=read_json(work/'inputs/daily_report.json')
        prior=[r for r in baseline if r['as_of']<old['as_of']]
        # Preserve prior observations; replace prior replayed slots with new accepted decisions.
        replaced={r['quote']['time'] for r in results if r.get('status')=='success'}
        prior=[r for r in prior if r['quote']['time'] not in replaced]+[r for r in results if r.get('status')=='success']
        prior.sort(key=lambda r:r['as_of'])
        service=IntradayService(out,client=object(),clock=lambda t=old['as_of']:local_time(t))
        prior = [dict(row, episode=episode_key(pool)) for row in prior]
        write_json(service.store.root/DAY/symbol/'history.json', prior)
        write_json(service.store.root/'latest'/f'{symbol}.json', prior[-1] if prior else {})
        write_json(service.store.root/DAY/symbol/'bars.json',old_input['bars'])
        raw=read_json(work/'inputs/activity.json')
        bar=dict(old['quote'],activity=raw)
        # Use the original stock thesis to establish actual business exposure as of this frozen slot.
        if daily and daily.get('stocks'):
            original_daily=read_json(old_input.get('references',{}).get('daily_original',''),{})
            if original_daily and local_time(original_daily['generated_at'])<=local_time(old['as_of']):
                daily=original_daily
        with patch('src.research.intraday_service.latest_report',return_value=(Path(old_input.get('references',{}).get('daily_original') or 'replay'),daily)):
            new=service.analyze_stock(pool,bar,feeds,settings)
        results.append(new or {'status':'cancelled'})
        write_json(out/'replay_results.json',results)
        print('MONITOR',symbol,slot,results[-1].get('status'),results[-1].get('decision',{}).get('label'),flush=True)
    return {'ok':all(r.get('status')=='success' for r in results), 'symbol':symbol,
            'rows':[{'time':r.get('quote',{}).get('time'),'status':r.get('status'),'decision':r.get('decision'),'message':r.get('message')} for r in results]}


def main():
    p=argparse.ArgumentParser();p.add_argument('--phase',choices=['selection','holding','monitor'],required=True)
    p.add_argument('--output',required=True);p.add_argument('--symbols',default='601138.SH,300394.SZ,000977.SZ');p.add_argument('--slots',default='11:25,11:30')
    args=p.parse_args();out=Path(args.output).resolve();out.mkdir(parents=True,exist_ok=True)
    if args.phase=='selection': result=selection_replay(out/'selection')
    else:
        fn=holding_replay if args.phase=='holding' else lambda s,o:monitor_replay(s,o,args.slots.split(','))
        result=[]
        with ThreadPoolExecutor(max_workers=2 if args.phase=='holding' else 1) as pool:
            futures={pool.submit(fn,s,out/args.phase/s):s for s in args.symbols.split(',')}
            for job in as_completed(futures):
                try: item=job.result()
                except Exception as exc:item={'ok':False,'symbol':futures[job],'error':str(exc)}
                result.append(item);write_json(out/(args.phase+'_summary.json'),result);print(item,flush=True)
    write_json(out/(args.phase+'_summary.json'),result)

if __name__=='__main__':main()
