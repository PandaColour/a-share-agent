"""Business-flow tests; injected boundaries are test fixtures, never production fallback."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest


class RealEntryTests(unittest.TestCase):
    def test_selection_cli_distinguishes_this_run_from_tracking_pool(self):
        import io
        from contextlib import redirect_stdout
        from unittest.mock import patch
        import main
        report = {'ok': True, 'report_kind': 'selection', 'stocks': [], 'tracking_pool_count': 3}
        with TemporaryDirectory() as root:
            output = io.StringIO()
            with patch('src.research.workflow.run_research_workflow', return_value=report), redirect_stdout(output):
                code = main.main(['--mode', 'select', '--output-dir', root])
            self.assertEqual(code, 0)
            self.assertIn('本轮入选 0 只', output.getvalue())
            self.assertIn('持续跟踪池 3 只', output.getvalue())

    def test_failed_selection_never_claims_stocks_were_added(self):
        import io
        from contextlib import redirect_stdout, redirect_stderr
        from unittest.mock import patch
        import main
        with TemporaryDirectory() as root:
            failed={'ok':False,'report_kind':'selection','stocks':[{'symbol':'000001.SZ'}],
                    'errors':['pool write failed']}
            output=io.StringIO()
            with patch('src.research.workflow.run_research_workflow',return_value=failed), \
                    redirect_stdout(output), redirect_stderr(output):
                code=main.main(['--mode','select','--output-dir',root])
            self.assertEqual(code,1)
            self.assertNotIn('已纳入股票池',output.getvalue())
            self.assertIn('pool write failed',output.getvalue())

    def test_mock_cannot_be_requested_or_reintroduced_by_evidence_tier(self):
        from src.research.cli_parser import parse_cli_argv, CliValidationError
        for argv in (['--data-identity','mock'], ['--evidence-tier','mock'], ['--price-source','mock']):
            with self.subTest(argv=argv), self.assertRaises((SystemExit,CliValidationError)):
                parse_cli_argv(argv)

    def test_three_business_modes_are_supported(self):
        from src.research.cli_parser import parse_cli_argv
        for mode in ('select','hold','both'):
            self.assertEqual(parse_cli_argv(['--mode',mode]).mode, mode)


class WorkflowTests(unittest.TestCase):
    def args(self, root, mode):
        return SimpleNamespace(output_dir=str(root),as_of='2026-11-18',mode=mode,
            data_identity='real',backend='dsh',role_backends={},_agent_settings_resolved=True)

    def provider(self):
        class Provider:
            def collect(self, as_of):
                return {'data_identity':'real','snapshot_id':'test-snapshot','as_of':as_of,
                        'market':{'trade_date':as_of},'news':[{'id':'news:1'}],
                        'universe':[{'ts_code':'000001.SZ','name':'平安银行','industry':'银行'}],
                        'evidence_ids':['market:1','news:1'], 'sources':[]}
        return Provider()

    def selector(self):
        class Selector:
            role_backends = {'INDUSTRY':'dsh','SKEPTIC':'dsh'}
            def select(self, snapshot):
                return {'market_summary':'test fixture', 'selected_stocks':[
                    {'symbol':'000001.SZ','name':'平安银行','selection_reason':'news-backed fixture',
                     'evidence_ids':['market:1','news:1'],'invalidation_conditions':['test condition']}],
                    'reviews':[]}
        return Selector()

    def test_selection_updates_pool_and_never_runs_prediction(self):
        from src.research.workflow import run_research_workflow
        with TemporaryDirectory() as root:
            def forbidden(args):
                self.fail('Selection must not execute forecasts')
            report=run_research_workflow(self.args(root,'select'),market_provider=self.provider(),
                selector=self.selector(),prediction_runner=forbidden)
            self.assertTrue(report['ok'])
            pool=json.loads((Path(root)/'hold_stock.json').read_text())
            self.assertEqual([r['symbol'] for r in pool['hold_stocks']],['000001.SZ'])
            self.assertNotIn('predicted_return_5d_pct',report['stocks'][0])
            self.assertTrue(list((Path(root)/'大盘').glob('*.md')))

    def test_full_analysis_reads_newly_saved_pool_after_selection(self):
        from src.research.workflow import run_research_workflow
        with TemporaryDirectory() as root:
            (Path(root)/'hold_stock.json').write_text(json.dumps({'hold_stocks': [
                {'symbol': '600519.SH', 'name': 'old task', 'buy_flag': 'watch'}]}))
            called=[]
            def prediction(args):
                pool=json.loads((Path(root)/'hold_stock.json').read_text())
                called.extend(r['symbol'] for r in pool['hold_stocks'])
                return {'ok':True,'stocks':[],'data_identity':'real','mode':'hold','report_kind':'prediction'}
            report=run_research_workflow(self.args(root,'both'),market_provider=self.provider(),
                selector=self.selector(),prediction_runner=prediction)
            self.assertTrue(report['ok'])
            self.assertEqual(called,['600519.SH', '000001.SZ'])

    def test_failed_selection_preserves_pool_and_blocks_prediction(self):
        from src.research.workflow import run_research_workflow
        class Unavailable:
            def collect(self, as_of):
                raise RuntimeError('latest news unavailable')
        with TemporaryDirectory() as root:
            pool=Path(root)/'hold_stock.json';pool.write_text('{"hold_stocks":[]}')
            before=pool.read_bytes()
            report=run_research_workflow(self.args(root,'both'),market_provider=Unavailable(),
                prediction_runner=lambda args:self.fail('must not predict after selection failure'))
            self.assertFalse(report['ok'])
            self.assertIn('latest news unavailable',' '.join(report['errors']))
            self.assertEqual(pool.read_bytes(),before)

    def test_hold_does_not_collect_market_or_select(self):
        from src.research.workflow import run_research_workflow
        class Forbidden:
            def collect(self, *args):raise AssertionError('hold must not select')
        with TemporaryDirectory() as root:
            called=[]
            def prediction(args):
                called.append(args.mode)
                return {'ok':True,'stocks':[],'data_identity':'real'}
            report=run_research_workflow(self.args(root,'hold'),market_provider=Forbidden(),prediction_runner=prediction)
            self.assertTrue(report['ok']);self.assertEqual(called,['hold'])

    def test_empty_full_selection_has_one_commit_and_does_not_predict(self):
        from src.research.workflow import run_research_workflow
        from src.utils.hold_stock_io import atomic_write_text
        from unittest.mock import patch
        class EmptySelector:
            role_backends={'INDUSTRY':'dsh','SKEPTIC':'dsh'}
            def select(self, snapshot):
                return {'selected_stocks':[],'market_summary':'No evidence-backed candidates'}
        with TemporaryDirectory() as root:
            writes=[]
            def count(path,content):
                if Path(path).name=='full_analysis.json':writes.append(path)
                return atomic_write_text(path,content)
            with patch('src.utils.hold_stock_io.atomic_write_text',side_effect=count):
                result=run_research_workflow(self.args(root,'both'),market_provider=self.provider(),
                    selector=EmptySelector(),prediction_runner=lambda args:self.fail('No selected stocks'))
            self.assertTrue(result['ok'])
            self.assertEqual(result['mode'],'both')
            self.assertEqual(result['stage_status'],'NO_STOCKS_SELECTED')
            self.assertEqual(len(writes),1)

    def test_mock_injected_at_runtime_is_rejected(self):
        from src.research.workflow import run_research_workflow
        with TemporaryDirectory() as root:
            args=self.args(root,'both');args.data_identity='mock'
            with self.assertRaises(ValueError):run_research_workflow(args)

    def test_empty_selection_preserves_old_tasks_and_both_predicts_them(self):
        from src.research.workflow import run_research_workflow
        class EmptySelector:
            role_backends = {'INDUSTRY': 'dsh', 'SKEPTIC': 'dsh'}
            def select(self, snapshot):
                return {'selected_stocks': [], 'market_summary': 'No new approved candidates',
                        'rejected_candidates': [{'symbol': '600519.SH', 'reason': 'new thesis rejected'}]}
        for mode in ('select', 'both'):
            with self.subTest(mode=mode), TemporaryDirectory() as root:
                old = {'symbol': '600519.SH', 'name': 'old task', 'buy_flag': 'buy',
                       'cost': 123, 'purchase_date': '2026-01-02', 'thesis_ref': 'old-thesis'}
                path = Path(root)/'hold_stock.json'
                path.write_text(json.dumps({'hold_stocks': [old]}))
                calls = []
                def predict(args):
                    calls.extend(json.loads(path.read_text())['hold_stocks'])
                    return {'ok': True, 'report_kind': 'prediction', 'stocks': []}
                result = run_research_workflow(self.args(root, mode), market_provider=self.provider(),
                    selector=EmptySelector(), prediction_runner=predict)
                self.assertTrue(result['ok'])
                self.assertEqual(json.loads(path.read_text())['hold_stocks'], [old])
                self.assertEqual(calls, [old] if mode == 'both' else [])
                daily = json.loads(next((Path(root)/'大盘').glob('*.json')).read_text())
                self.assertEqual(daily['stocks'], [])
                self.assertEqual(daily['tracking_pool_count'], 1)
                self.assertNotIn('已清空', daily['prediction_note'])

    def test_pool_write_failure_does_not_publish_success_daily_report(self):
        from src.research.workflow import run_research_workflow
        from unittest.mock import patch
        with TemporaryDirectory() as root:
            pool=Path(root)/'hold_stock.json';pool.write_text('{"hold_stocks":[]}')
            before=pool.read_bytes()
            with patch('src.utils.hold_stock_io.replace_selected_stocks',side_effect=OSError('disk failure')):
                report=run_research_workflow(self.args(root,'select'),market_provider=self.provider(),selector=self.selector())
            self.assertFalse(report['ok'])
            self.assertEqual(pool.read_bytes(),before)
            self.assertEqual(list((Path(root)/'大盘').glob('*.json')),[])

    def test_daily_failure_restores_previous_pool_and_reports(self):
        from src.research.workflow import run_research_workflow
        from unittest.mock import patch
        with TemporaryDirectory() as root:
            args=self.args(root,'select')
            first=run_research_workflow(args,market_provider=self.provider(),selector=self.selector())
            daily=Path(first['daily_report']);pool=Path(root)/'hold_stock.json'
            paths=[daily,daily.with_suffix('.md'),pool]
            before={p:p.read_bytes() for p in paths}
            with patch('src.research.daily_reports.write_daily_report',side_effect=OSError('disk full')):
                report=run_research_workflow(args,market_provider=self.provider(),selector=self.selector())
            self.assertFalse(report['ok'])
            self.assertEqual({p:p.read_bytes() for p in paths},before)

    def test_latest_summary_failure_restores_pool_and_daily(self):
        from src.research.workflow import run_research_workflow
        from unittest.mock import patch
        with TemporaryDirectory() as root:
            args=self.args(root,'select')
            first=run_research_workflow(args,market_provider=self.provider(),selector=self.selector())
            daily=Path(first['daily_report']);pool=Path(root)/'hold_stock.json'
            paths=[daily,daily.with_suffix('.md'),pool]
            before={p:p.read_bytes() for p in paths}
            from src.utils.hold_stock_io import atomic_write_text
            failed=[]
            def fail_summary_once(path, content):
                if Path(path).name=='full_analysis.json' and not failed:
                    failed.append(True)
                    raise OSError('summary unavailable')
                return atomic_write_text(path,content)
            with patch('src.utils.hold_stock_io.atomic_write_text',side_effect=fail_summary_once):
                report=run_research_workflow(args,market_provider=self.provider(),selector=self.selector())
            self.assertFalse(report['ok'])
            self.assertEqual({p:p.read_bytes() for p in paths},before)
