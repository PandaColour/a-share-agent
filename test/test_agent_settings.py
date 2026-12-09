"""Offline regression coverage for configurable research role backends."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch


class SettingsTests(unittest.TestCase):
    def test_missing_settings_use_dsh_without_creating_file(self):
        from src.research.agent_settings import load_agent_settings
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'agents.json'
            self.assertEqual(load_agent_settings(path), {'default_backend': 'dsh', 'role_backends': {}})
            self.assertFalse(path.exists())

    def test_settings_round_trip_and_reject_invalid_without_overwriting(self):
        from src.research.agent_settings import load_agent_settings, save_agent_settings
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'nested' / 'agents.json'
            settings = {'default_backend': 'claude', 'role_backends': {'PRICE': 'codex', 'RISK': 'dsh'}}
            save_agent_settings(settings, path)
            self.assertEqual(load_agent_settings(path), settings)
            for invalid in ({'default_backend': 'cursor'}, {'role_backends': {'UNKNOWN': 'dsh'}},
                            {'role_backends': {'PRICE': 'deepseek'}}, {'role_backends': []}):
                with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                    save_agent_settings(invalid, path)
                self.assertEqual(load_agent_settings(path), settings)

    def test_invalid_file_is_reported_not_silently_reset(self):
        from src.research.agent_settings import load_agent_settings
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'agents.json'
            for content in ('[]', '{broken', '{"default_backend":"cursor"}'):
                path.write_text(content)
                with self.subTest(content=content), self.assertRaises(ValueError):
                    load_agent_settings(path)

    def test_cli_config_and_explicit_overrides(self):
        from src.research.cli_parser import parse_cli_argv
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'agents.json'
            path.write_text(json.dumps({'default_backend': 'claude', 'role_backends': {'PRICE': 'codex', 'RISK': 'claude'}}))
            args = parse_cli_argv(['--agent-config', str(path)])
            self.assertEqual(args.backend, 'claude')
            self.assertEqual(args.role_backends, {'PRICE': 'codex', 'RISK': 'claude'})
            args = parse_cli_argv(['--agent-config', str(path), '--backend', 'dsh', '--role-backends', '{"RISK":"dsh"}'])
            self.assertEqual(args.backend, 'dsh')
            self.assertEqual(args.role_backends, {'PRICE': 'codex', 'RISK': 'dsh'})

    def test_desktop_none_backend_uses_config_default(self):
        from src.research.agent_settings import resolve_agent_settings
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'agents.json'
            path.write_text(json.dumps({'default_backend': 'claude', 'role_backends': {'PRICE': 'codex'}}))
            settings = resolve_agent_settings(SimpleNamespace(agent_config=path, backend=None))
            self.assertEqual(settings, {'default_backend': 'claude', 'role_backends': {'PRICE': 'codex'}})

    def test_cli_rejects_unknown_role_or_backend(self):
        from src.research.cli_parser import parse_cli_argv, CliValidationError
        for value in ('{"UNKNOWN":"codex"}', '{"PRICE":"cursor"}', '[]', 'broken'):
            with self.subTest(value=value), self.assertRaises(CliValidationError):
                parse_cli_argv(['--role-backends', value])


class RoutingTests(unittest.TestCase):
    def test_each_role_uses_selected_backend_and_default(self):
        from src.research.live_agents import LiveResearchAgents
        tasks = []
        def execute(task, **kwargs):
            tasks.append(task)
            row = {'symbol': '000001.SZ', 'conclusion': 'fixture', 'evidence_ids': [], 'direction': 'UNCERTAIN',
                   'prediction_reason':'资料不足', 'business_model':{key:'fixture' for key in ('production','upstream','downstream','profit_model')},
                   'missing_information': ['fixture'], 'monitor_recommended': False,
                   'horizon_trading_days': 60, 'invalidation_conditions': [], 'veto': False,
                   'thesis_assessment':{'status':'UNAVAILABLE','reason':'旧股票池未携带原假设','evidence_ids':[]}}
            return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'), payload={'stocks': [row]})
        with TemporaryDirectory() as temp:
            agents = LiveResearchAgents(temp, backend='dsh', role_backends={'RISK': 'claude', 'PRICE': 'codex'},
                                        runtime=SimpleNamespace(execute=execute))
            for role in ('PRICE', 'EVENT', 'FLOW', 'RISK'):
                agents.run_role(role, context={'snapshot_id': 'test', 'as_of': '2026-11-18'},
                                symbols=['000001.SZ'], evidence_ids={'000001.SZ': set()})
            self.assertEqual({t.role: t.agent_type for t in tasks},
                             {'PRICE': 'codex', 'EVENT': 'dsh', 'FLOW': 'dsh', 'RISK': 'claude'})

    def test_four_selection_roles_use_selected_backends_and_default(self):
        from src.research.market_selection import MarketSelectionAgents
        from test_industrial_selection import payloads, snapshot, financial_fixture
        values = payloads()
        tasks = []
        def execute(task, **kwargs):
            tasks.append(task)
            return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'),payload=values[task.role])
        with TemporaryDirectory() as temp:
            selected = MarketSelectionAgents(temp,
                settings={'default_backend':'dsh','role_backends':{
                    'HOTSPOT':'claude','INDUSTRY':'codex','COMPANY':'claude'}},
                runtime=SimpleNamespace(execute=execute), financial_collector=financial_fixture).select(snapshot())
        self.assertEqual([task.role for task in tasks],['HOTSPOT','INDUSTRY','COMPANY','SKEPTIC'])
        self.assertEqual({task.role:task.agent_type for task in tasks},
                         {'HOTSPOT':'claude','INDUSTRY':'codex','COMPANY':'claude','SKEPTIC':'dsh'})
        self.assertTrue(all(task.timeout_seconds is None for task in tasks))
        self.assertEqual(len(selected['selected_stocks']),1)

    def test_invalid_backend_and_roles_fail_before_runtime(self):
        from src.research.live_agents import LiveResearchAgents
        with TemporaryDirectory() as temp, patch('src.research.live_agents.AgentRuntime') as runtime:
            for kwargs in ({'backend': 'cursor'}, {'role_backends': {'TYPO': 'codex'}},
                           {'role_backends': {'PRICE': 'deepseek'}}):
                with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                    LiveResearchAgents(temp, **kwargs)
            runtime.assert_not_called()
            agents = LiveResearchAgents(temp, runtime=SimpleNamespace())
            with self.assertRaises(ValueError):
                agents.run_role('TYPO', context={}, symbols=[], evidence_ids={})
            self.assertFalse((Path(temp) / 'agents').exists())

    def test_report_and_archive_record_actual_role_backends(self):
        from dataclasses import replace
        from src.research.assembly import MockMarketRepository
        from src.research.evaluation.store import ForecastArchiveStore
        from src.research.live_agents import LiveResearchAgents
        from src.research.live_analysis import run_live_analysis
        symbol = '000001.SZ'
        snapshot = MockMarketRepository().tracking_snapshot(
            as_of='2026-11-18', symbols=[symbol], snapshot_id='routing-fixture')
        snapshot = replace(snapshot, data_identity='real')
        info = {symbol: {'name': 'fixture', 'company': {'name': 'fixture'},
                         'last_bar_date': snapshot.bars[symbol].dates[-1],
                         'source': 'fixture', 'events': [], 'missing_information': []}}
        tasks = []
        def execute(task, **kwargs):
            tasks.append(task)
            row = {'symbol': symbol, 'conclusion': 'fixture', 'direction': 'NEUTRAL',
                   'business_model': dict.fromkeys(('production', 'upstream', 'downstream', 'profit_model'), 'fixture'),
                   'prediction_reason': 'fixture evidence and catalyst',
                   'evidence_ids': ['company:' + symbol, 'bars:' + symbol], 'missing_information': [],
                   'monitor_recommended': True, 'horizon_trading_days': 60,
                   'invalidation_conditions': ['fixture'], 'veto': False,
                   'predicted_return_5d_pct': 1.0, 'forecast_range_5d_pct': [-2, 3],
                   'scenarios': {'bull': [1, 3], 'base': [-1, 1], 'bear': [-3, -1]},
                   'thesis_assessment':{'status':'UNAVAILABLE','reason':'旧股票池未携带原假设','evidence_ids':[]}}
            return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'), payload={'stocks': [row]})
        with TemporaryDirectory() as temp:
            agents = LiveResearchAgents(temp, backend='dsh', role_backends={'PRICE': 'codex', 'RISK': 'claude'},
                                        runtime=SimpleNamespace(execute=execute))
            pool = Path(temp) / 'hold_stock.json'
            pool.write_text(json.dumps({'hold_stocks': [{'symbol': symbol, 'buy_flag': 'watch'}]}))
            args = SimpleNamespace(output_dir=temp, symbols=None, data_identity='real', as_of='2026-11-18', mode='hold',
                                   work_dir=str(Path(temp) / 'state'))
            report = run_live_analysis(args, provider=SimpleNamespace(collect=lambda *a: (snapshot, info)), agents=agents)
            self.assertTrue(report['ok'], report['errors'])
            expected = {'PRICE': 'codex', 'EVENT': 'dsh', 'FLOW': 'dsh', 'RISK': 'claude'}
            self.assertEqual({task.role: task.agent_type for task in tasks}, expected)
            self.assertEqual(len(tasks), 4)
            self.assertEqual(set(report['completed_roles']), set(expected))
            self.assertEqual(report['data_identity'], 'real')
            self.assertEqual(report['backend'], 'mixed')
            self.assertEqual(report['role_backends'], expected)
            archived = ForecastArchiveStore(report['archive_db']).get(report['stocks'][0]['prediction_id'])
            self.assertEqual(archived.model_versions['backend'], 'mixed')
            self.assertEqual(archived.model_versions['PRICE'], 'codex')
            self.assertEqual({role: archived.model_versions[role] for role in expected}, expected)
            self.assertEqual(archived.meta['role_backends'], expected)
            self.assertFalse(archived.is_mock)
            self.assertNotIn('INDUSTRY', archived.model_versions)
            self.assertNotIn('SKEPTIC', archived.model_versions)

    def test_invalid_settings_fail_before_data_collection(self):
        from src.research.live_analysis import run_live_analysis
        with TemporaryDirectory() as temp:
            args = SimpleNamespace(output_dir=temp, symbols='000001.SZ', as_of='2026-11-18', mode='both',
                                   role_backends={'PRICE': 'cursor'})
            provider = SimpleNamespace(collect=lambda *a: self.fail('data should not be collected'))
            with self.assertRaises(ValueError):
                run_live_analysis(args, provider=provider)


class SettingsWidgetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PyQt6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_corrupt_config_stays_untouched_until_explicit_save(self):
        from src.qt.agent_settings_widget import AgentSettingsWidget
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'agents.json'
            path.write_text('{broken')
            widget = AgentSettingsWidget(config_path=path)
            self.assertIn('读取失败', widget.status_label.text())
            self.assertEqual(widget.default_combo.currentData(), 'dsh')
            with self.assertRaises(ValueError):
                widget.get_settings()
            widget.default_combo.setCurrentText('claude')
            with self.assertRaises(ValueError):
                widget.get_settings()
            self.assertEqual(path.read_text(), '{broken')
            self.assertTrue(widget.save_settings())
            self.assertEqual(widget.get_settings(), {'default_backend': 'claude', 'role_backends': {}})
            self.assertEqual(json.loads(path.read_text()), widget.get_settings())
            widget.close()

    def test_selections_persist_and_inherit_default(self):
        from src.qt.agent_settings_widget import AgentSettingsWidget
        with TemporaryDirectory() as temp:
            path = Path(temp) / 'agents.json'
            widget = AgentSettingsWidget(config_path=path)
            self.assertFalse(path.exists())
            self.assertEqual(widget.default_combo.count(), 3)
            self.assertEqual(set(widget.role_combos), {'HOTSPOT', 'INDUSTRY', 'COMPANY', 'SKEPTIC', 'PRICE', 'EVENT', 'FLOW', 'RISK', 'MEDIA', 'MONITOR'})
            widget.default_combo.setCurrentText('claude')
            widget.role_combos['PRICE'].setCurrentIndex(widget.role_combos['PRICE'].findData('codex'))
            expected = {'default_backend': 'claude', 'role_backends': {'PRICE': 'codex'}}
            self.assertEqual(widget.get_settings(), expected)
            received = []
            widget.settings_changed.connect(received.append)
            widget.save_settings()
            self.assertEqual(received, [expected])
            restored = AgentSettingsWidget(config_path=path)
            self.assertEqual(restored.get_settings(), expected)
            self.assertIsNone(restored.role_combos['RISK'].currentData())
            widget.close()
            restored.close()
