"""Selection contract regressions using explicit offline industrial fixtures."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest

from test_industrial_selection import financial_fixture, payloads as industrial_payloads, snapshot as industrial_snapshot


class MarketSelectionTests(unittest.TestCase):
    def snapshot(self):
        value = industrial_snapshot()
        value['universe'][0]['name'] = '平安银行'
        return value

    def payloads(self):
        return industrial_payloads()

    def run_selector(self, payloads):
        from src.research.market_selection import MarketSelectionAgents
        calls = []
        class Runtime:
            def execute(self, task, **kwargs):
                calls.append(task)
                return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'),payload=payloads[task.role])
        with TemporaryDirectory() as tmp:
            result = MarketSelectionAgents(Path(tmp),settings={'default_backend':'dsh','role_backends':{}},
                                           runtime=Runtime(),financial_collector=financial_fixture).select(self.snapshot())
        self.assertEqual([c.role for c in calls],['HOTSPOT','INDUSTRY','COMPANY','SKEPTIC'])
        self.assertTrue(all(c.timeout_seconds is None for c in calls))
        return result

    def test_selects_real_directory_stock_after_news_and_market_evidence_review(self):
        result = self.run_selector(self.payloads())
        self.assertEqual(result['selected_stocks'][0]['name'],'平安银行')
        self.assertNotIn('predicted_return_5d_pct',result['selected_stocks'][0])
        self.assertEqual(result['report_version'],4)
        self.assertEqual(result['selected_stocks'][0]['thesis']['status'],'ACTIVE')

    def test_veto_removes_stock_without_substituting_another(self):
        values = self.payloads()
        values['SKEPTIC']['reviews'][0]['verdict'] = 'REJECT'
        result = self.run_selector(values)
        self.assertEqual(result['selected_stocks'],[])
        self.assertEqual([row['symbol'] for row in result['rejected_candidates']],['000001.SZ'])

    def test_hotspots_preserve_unapproved_groups_and_company_logic(self):
        values = self.payloads()
        values['HOTSPOT']['hotspots'].append(dict(deepcopy(values['HOTSPOT']['hotspots'][0]),id='h2',name='另一个热点'))
        values['INDUSTRY']['supply_chains'].append(dict(deepcopy(values['INDUSTRY']['supply_chains'][0]),hotspot_id='h2'))
        result = self.run_selector(values)
        self.assertEqual(len(result['hotspots']),2)
        self.assertEqual(result['hotspots'][0]['selected_symbols'],['000001.SZ'])
        self.assertEqual(result['hotspots'][1]['selected_symbols'],[])
        self.assertEqual(result['selected_stocks'][0]['next_stage_catalyst'],'订单交付验证')
        values['SKEPTIC']['reviews'][0]['verdict'] = 'REJECT'
        rejected = self.run_selector(values)
        self.assertEqual(len(rejected['hotspots']),2)
        self.assertEqual(rejected['hotspots'][0]['selected_symbols'],[])

    def test_missing_narrative_or_unknown_hotspot_rejected(self):
        for field in ('hotspot_ids','next_stage_catalyst','business_model'):
            values = self.payloads()
            values['COMPANY']['candidates'][0].pop(field)
            with self.subTest(field=field),self.assertRaises(ValueError):
                self.run_selector(values)
        values = self.payloads()
        values['COMPANY']['candidates'][0]['hotspot_ids'] = ['invented']
        with self.assertRaises(ValueError):
            self.run_selector(values)

    def test_invented_stock_or_news_evidence_rejected(self):
        for key,value in [('symbol','600519.SH'),('evidence_ids',['market:1','news:invented'])]:
            values = self.payloads()
            values['COMPANY']['candidates'][0][key] = value
            with self.subTest(key=key,value=value),self.assertRaises(ValueError):
                self.run_selector(values)

    def test_counter_evidence_survives_review_and_thesis_handoff(self):
        values = self.payloads()
        expected = deepcopy(values['SKEPTIC']['reviews'][0]['counter_evidence'])
        result = self.run_selector(values)
        self.assertEqual(result['reviews'][0]['counter_evidence'],expected)
        self.assertEqual(result['selected_stocks'][0]['thesis']['review']['counter_evidence'],expected)
        values['SKEPTIC']['reviews'][0]['counter_evidence'][0]['evidence_ids'] = ['invented']
        with self.assertRaises(ValueError):
            self.run_selector(values)

    def test_missing_skeptic_coverage_fails(self):
        values = self.payloads()
        values['SKEPTIC']['reviews'] = []
        with self.assertRaises(ValueError):
            self.run_selector(values)

    def test_forecast_cannot_leak_into_selection_output(self):
        for field,value in [('predicted_return_5d_pct',3),('forecast_range_5d_pct',[-2,3])]:
            values = self.payloads()
            values['COMPANY']['candidates'][0][field] = value
            with self.subTest(field=field),self.assertRaises(ValueError):
                self.run_selector(values)
