import json
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from src.research.live_analysis import run_live_analysis


def test_two_stocks_start_together_and_success_survives_failure(tmp_path):
    symbols = ['000001.SZ', '600519.SH']
    pool = tmp_path / 'hold_stock.json'
    pool.write_text(json.dumps({'hold_stocks':[{'symbol':s, 'buy_flag':'watch'} for s in symbols]}))
    original = pool.read_bytes()
    rendezvous = threading.Barrier(2)
    instances = []
    def factory(symbol):
        value = object()
        instances.append(value)
        return value
    def run(args, **kw):
        rendezvous.wait(timeout=5)  # Test deadlock guard, not an agent deadline.
        code = kw['symbol']
        assert not kw['publish']
        if code == symbols[1]:
            raise RuntimeError('source unavailable')
        return {'ok':True,'data_identity':'real','report_kind':'prediction','research_artifacts':str(tmp_path/code),
                'stocks':[{'symbol':code,'monitor':True}], 'errors':[]}
    args = SimpleNamespace(output_dir=str(tmp_path), as_of='2026-11-21', mode='hold')
    with patch('src.research.live_analysis._run_single_analysis', side_effect=run):
        result = run_live_analysis(args, provider_factory=factory)
    assert len(instances) == 2 and instances[0] is not instances[1]
    assert result['partial'] and not result['ok']
    assert [row['symbol'] for row in result['stocks']] == [symbols[0]]
    assert list((tmp_path / symbols[0]).glob('*.json'))
    assert not list((tmp_path / symbols[1]).glob('*.json'))
    assert pool.read_bytes() == original


def test_config_rejects_invalid_concurrency(tmp_path):
    import pytest
    from src.utils import app_config
    for value in (0, -1, 9, True, 2.5):
        path = tmp_path/'config.json'
        path.write_text(json.dumps({'holding_max_workers':value}))
        with patch.object(app_config, 'CONFIG_PATH', path), pytest.raises(ValueError, match='holding_max_workers'):
            app_config.load_app_config()


def test_five_stocks_run_together_with_sixth_queued(tmp_path):
    from src.utils import app_config
    symbols = [f'{number:06d}.SZ' for number in range(1, 7)]
    (tmp_path/'hold_stock.json').write_text(json.dumps({
        'hold_stocks': [{'symbol': code, 'buy_flag': 'watch'} for code in symbols]}))
    config = tmp_path/'config.json'
    config.write_text('{}')  # Exercise the default through the actual batch scheduler.
    lock = threading.Lock()
    first_wave = threading.Barrier(5)
    active = peak = started = 0

    def run(args, **kwargs):
        nonlocal active, peak, started
        with lock:
            active += 1
            started += 1
            position = started
            peak = max(peak, active)
        try:
            if position <= 5:
                first_wave.wait(timeout=5)
            symbol = kwargs['symbol']
            return {'ok': True, 'data_identity': 'real', 'report_kind': 'prediction',
                    'research_artifacts': str(tmp_path/symbol),
                    'stocks': [{'symbol': symbol, 'monitor': True}], 'errors': []}
        finally:
            with lock:
                active -= 1

    args = SimpleNamespace(output_dir=str(tmp_path), as_of='2026-12-01', mode='hold')
    with patch.object(app_config, 'CONFIG_PATH', config), patch(
            'src.research.live_analysis._run_single_analysis', side_effect=run):
        result = run_live_analysis(args, provider_factory=lambda code: object())
    assert result['ok'] and result['concurrency'] == 5
    assert peak == 5 and started == 6
    assert {stock['symbol'] for stock in result['stocks']} == set(symbols)


def test_desktop_reads_incremental_report_across_output_chunks(tmp_path):
    import codecs
    import os
    os.environ.setdefault('QT_QPA_PLATFORM','offscreen')
    from PyQt6.QtWidgets import QApplication
    from src.qt.analysis_controller import AnalysisController
    app = QApplication.instance() or QApplication([])
    controller = AnalysisController(tmp_path)
    path = tmp_path/'000001.SZ/2026-11-21.json'
    path.parent.mkdir()
    path.write_text(json.dumps({'ok':True,'data_identity':'real','report_kind':'prediction',
                                'stocks':[{'symbol':'000001.SZ'}]}))
    message = ('HOLDING_REPORT_READY '+json.dumps({'symbol':'000001.SZ','path':str(path)})+'\n').encode()
    chunks = [message[:25], message[25:]]
    controller.process = SimpleNamespace(readAllStandardOutput=lambda:chunks.pop(0))
    controller._decoder = codecs.getincrementaldecoder('utf-8')('replace')
    controller._line_buffer = ''
    published = []
    controller.stock_report_ready.connect(lambda report,path:published.append(path))
    controller._read()
    assert not published
    controller._read()
    assert published == [str(path)]
