import unittest

class MonitorTests(unittest.TestCase):
    def test_valid_monitor(self):
        from src.research.live_analysis import monitor_decision
        industry={'monitor_recommended':True, 'evidence_ids':['company:000001.SZ'], 'invalidation_conditions':['earnings shrink'], 'conclusion':'research'}
        self.assertTrue(monitor_decision('000001.SZ', industry, {'veto':False,'conclusion':'no veto'}, {'company':{'name':'bank'}})[0])

    def test_skeptic_veto_blocks(self):
        from src.research.live_analysis import monitor_decision
        self.assertFalse(monitor_decision('000001.SZ', {'monitor_recommended':True}, {'veto':True,'conclusion':'no evidence'}, {'company':{}})[0])

    def test_no_company_evidence_blocks(self):
        from src.research.live_analysis import monitor_decision
        self.assertFalse(monitor_decision('000001.SZ', {'monitor_recommended':True,'evidence_ids':['bars:000001.SZ']}, {'veto':False}, {'company':{}})[0])

class CompositionTests(unittest.TestCase):
    def test_all_roles_archive_and_report_without_external_services(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from unittest.mock import patch
        from dataclasses import replace
        from src.research.assembly import MockMarketRepository
        from src.research.live_analysis import run_live_analysis
        symbol='000001.SZ'
        market=MockMarketRepository()
        snapshot=replace(market.tracking_snapshot(as_of='2026-11-18',symbols=[symbol],snapshot_id='fixture'),data_identity='real')
        info={symbol:{'name':'fixture', 'company':{'name':'fixture'}, 'last_bar_date':snapshot.bars[symbol].dates[-1], 'source':'fixture', 'events':[], 'missing_information':[]}}
        class Provider:
            def collect(self,*args): return snapshot,info
        common={'symbol':symbol,'conclusion':'fixture','direction':'NEUTRAL','evidence_ids':['company:'+symbol], 'missing_information':[]}
        roles={r:{symbol:dict(common)} for r in ['INDUSTRY','SKEPTIC','PRICE','EVENT','FLOW','RISK']}
        roles['INDUSTRY'][symbol].update(monitor_recommended=True,invalidation_conditions=['fixture'])
        roles['SKEPTIC'][symbol]['veto']=False
        roles['PRICE'][symbol].update(predicted_return_5d_pct=1.0,forecast_range_5d_pct=[-2,3],scenarios={'bull':[1,3],'base':[-1,1],'bear':[-3,-1]})
        with TemporaryDirectory() as temp, patch('src.research.live_analysis._research_roles', return_value=(roles,[])):
            pool_path=Path(temp)/'hold_stock.json'
            pool_path.write_text(json.dumps({'hold_stocks':[{'symbol':symbol,'name':'fixture','selection_reason':'fixture','buy_flag':'watch'}]}))
            before=pool_path.read_bytes()
            args=SimpleNamespace(output_dir=temp,as_of='2026-11-18',mode='hold',data_identity='real',work_dir=str(Path(temp)/'state'))
            report=run_live_analysis(args,provider=Provider())
            self.assertTrue(report['ok'])
            row=report['stocks'][0]
            self.assertFalse(row['decision_detail']['meta']['mock'])
            self.assertEqual(row['decision_detail']['meta']['data_identity'], 'real')
            self.assertTrue(row['monitor'])
            self.assertEqual(row['predicted_return_5d_pct'],1.0)
            self.assertIsNone(row['actual_return_5d_pct'])
            self.assertIn('prediction_id',row)
            self.assertTrue(Path(report['archive_db']).exists())
            from src.research.evaluation.store import ForecastArchiveStore
            archived = ForecastArchiveStore(report['archive_db']).get(row['prediction_id'])
            self.assertEqual(archived.price_adjustment, 'qfq')
            self.assertFalse(archived.is_mock)
            self.assertEqual(pool_path.read_bytes(),before)
            self.assertEqual(report['completed_roles'],['PRICE','EVENT','FLOW','RISK'])
            self.assertTrue(list((Path(temp)/symbol).glob('*.json')))
            daily = json.loads(next((Path(temp)/symbol).glob('*.json')).read_text())
            self.assertFalse(daily['stocks'][0]['decision_detail']['meta']['mock'])
            run_dir = Path(report['research_artifacts'])
            self.assertTrue((run_dir/'base'/f'{symbol}.json').is_file())
            self.assertTrue((run_dir/'base/snapshot.json').is_file())
            self.assertTrue((run_dir/'skills/tushare-data/SKILL.md').is_file())

    def test_hold_scope_comes_only_from_output_pool(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        import json
        from src.research.live_analysis import _research_symbols
        with TemporaryDirectory() as tmp:
            Path(tmp,'hold_stock.json').write_text(json.dumps({'hold_stocks':[
                {'symbol':'000001.SZ','buy_flag':'sell'},{'symbol':'600519.SH','buy_flag':'watch'}]}))
            self.assertEqual(_research_symbols(SimpleNamespace(output_dir=tmp)),['600519.SH'])
