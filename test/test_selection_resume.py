"""Frozen real-run selection resume is explicit, traceable and never recollects."""
import copy
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import pytest


def source_run(tmp_path):
    root = tmp_path/'source-run'
    snapshot = {'data_identity': 'real', 'snapshot_id': 'frozen-snapshot',
                'as_of': '2026-11-20T17:52:09+08:00', 'market': {'indices': [{'close': 10}]},
                'news': [{'id': 'news:1', 'title': '真实资料契约样例'}],
                'universe': [{'ts_code': '000001.SZ', 'name': '公司'}],
                'evidence_ids': ['news:1'], 'sources': []}
    payload = {'task_id': snapshot['snapshot_id']+'-HOTSPOT', 'snapshot_id': snapshot['snapshot_id'],
               'as_of': snapshot['as_of'], 'market_summary': '阶段原结果', 'hotspots': []}
    docs = {'base/market.json': snapshot, 'role_reports.json': {'HOTSPOT': payload},
            'agents/hotspot/result.json': payload,
            'agents/hotspot/meta.json': {'task_id': payload['task_id'], 'role': 'HOTSPOT',
                                       'backend': 'dsh', 'status': 'SUCCESS'}}
    for name, value in docs.items():
        path = root/name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
    return root, snapshot


def test_resume_loader_preserves_frozen_identity_and_hashes_source_files(tmp_path):
    from src.research.selection_resume import load_selection_resume
    source, snapshot = source_run(tmp_path)
    before = {str(p.relative_to(source)): p.read_bytes() for p in source.rglob('*') if p.is_file()}
    frozen, provenance = load_selection_resume(source)
    assert frozen == snapshot
    assert provenance['resume_from'] == str(source.resolve())
    for name, original in before.items():
        assert provenance['resume_file_hashes'][name] == hashlib.sha256(original).hexdigest()
        assert (source/name).read_bytes() == original


@pytest.mark.parametrize('change', ['missing_base', 'missing_reports', 'missing_meta', 'missing_result',
    'mock', 'empty_news', 'empty_market', 'empty_universe', 'missing_snapshot', 'invalid_as_of',
    'wrong_snapshot', 'wrong_result_as_of', 'failed_meta', 'unknown_backend', 'escape_symlink'])
def test_resume_loader_rejects_incomplete_or_conflicting_sources(tmp_path, change):
    from src.research.selection_resume import load_selection_resume
    source, snapshot = source_run(tmp_path)
    names = {'missing_base': 'base/market.json', 'missing_reports': 'role_reports.json',
             'missing_meta': 'agents/hotspot/meta.json', 'missing_result': 'agents/hotspot/result.json'}
    if change in names:
        (source/names[change]).unlink()
    elif change == 'escape_symlink':
        path = source/'base/market.json'
        outside = tmp_path/'external.json'
        outside.write_bytes(path.read_bytes())
        path.unlink()
        path.symlink_to(outside)
    else:
        path = source/'base/market.json'
        value = copy.deepcopy(snapshot)
        if change == 'mock': value['data_identity'] = 'mock'
        elif change.startswith('empty_'): value[change.removeprefix('empty_')] = []
        elif change == 'missing_snapshot': value.pop('snapshot_id')
        elif change == 'invalid_as_of': value['as_of'] = 'not-a-time'
        elif change in {'wrong_snapshot', 'wrong_result_as_of'}:
            path = source/'agents/hotspot/result.json'
            value = json.loads(path.read_text())
            value['snapshot_id' if change == 'wrong_snapshot' else 'as_of'] = 'wrong'
        elif change in {'failed_meta', 'unknown_backend'}:
            path = source/'agents/hotspot/meta.json'
            value = json.loads(path.read_text())
            value['status' if change == 'failed_meta' else 'backend'] = 'FAILURE' if change == 'failed_meta' else 'mock'
        path.write_text(json.dumps(value))
    with pytest.raises((ValueError, OSError)):
        load_selection_resume(source)


def test_resumed_workflow_uses_source_time_and_does_not_collect_again(tmp_path, monkeypatch):
    from src.research import market_selection
    from src.research.workflow import run_research_workflow
    source, snapshot = source_run(tmp_path)
    seen = []
    class Researcher:
        role_backends = {'HOTSPOT': 'dsh', 'INDUSTRY': 'dsh', 'COMPANY': 'dsh', 'SKEPTIC': 'dsh'}
        def __init__(self, output_dir, *, settings, resume_dir=None, review_feedback=None):
            assert Path(resume_dir) == source.resolve()
            assert Path(output_dir).resolve() != source.resolve()
        def select(self, frozen):
            seen.append(frozen)
            return {'selected_stocks': [], 'market_summary': '续跑真实研究'}
    monkeypatch.setattr(market_selection, 'MarketSelectionAgents', Researcher)
    class ForbiddenCollector:
        def collect(self, *a):
            pytest.fail('续跑禁止重新采集另一批新闻')
    args = SimpleNamespace(output_dir=str(tmp_path/'new-output'), mode='both', as_of='2026-11-21',
                           data_identity='real', resume_selection_run=str(source))
    report = run_research_workflow(args, market_provider=ForbiddenCollector())
    assert report['ok'], report.get('errors')
    assert report['as_of'] == snapshot['as_of']
    assert seen == [snapshot]
    assert report['resume_from'] == str(source.resolve())
    work = Path(report['research_artifacts'])
    assert json.loads((work/'base/market.json').read_text()) == snapshot
    assert json.loads((work/'run_manifest.json').read_text())['as_of'] == snapshot['as_of']
    assert report['resume_file_hashes']['base/market.json']
    assert json.loads((work/'resume_manifest.json').read_text())['resume_from'] == str(source.resolve())


def test_invalid_resume_does_not_fall_back_to_network(tmp_path):
    from src.research.workflow import run_research_workflow
    class ForbiddenCollector:
        def collect(self, *a): pytest.fail('invalid resume must fail closed')
    with pytest.raises((ValueError, OSError)):
        run_research_workflow(SimpleNamespace(output_dir=str(tmp_path/'out'), mode='select',
            as_of='2026-11-21', data_identity='real', resume_selection_run=str(tmp_path/'missing')),
            market_provider=ForbiddenCollector())


def test_resume_cli_and_desktop_path_are_explicit_and_hold_is_rejected(tmp_path):
    from src.research.cli_parser import parse_cli_argv, CliValidationError
    from win_main import parse_args
    for mode in ('select', 'both'):
        args = parse_cli_argv(['--mode', mode, '--resume-selection-run', str(tmp_path)])
        assert args.resume_selection_run == str(tmp_path)
    with pytest.raises(CliValidationError):
        parse_cli_argv(['--mode', 'hold', '--resume-selection-run', str(tmp_path)])
    with pytest.raises(ValueError):
        from src.research.workflow import run_research_workflow
        run_research_workflow(SimpleNamespace(output_dir=str(tmp_path), mode='hold',
            data_identity='real', resume_selection_run=str(tmp_path)))
    assert parse_args(['--resume-selection-run', str(tmp_path)]).resume_selection_run == str(tmp_path)


def test_desktop_resume_passes_path_through_widget_and_controller(tmp_path):
    os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
    from PyQt6.QtWidgets import QApplication
    from src.qt.analysis_controller import AnalysisController
    from src.qt.analysis_widget import AnalysisWidget
    from unittest.mock import patch
    app = QApplication.instance() or QApplication([])
    controller = AnalysisController(tmp_path/'out')
    command = controller.build_command('both', resume_selection_run=tmp_path/'source')
    assert command[command.index('--resume-selection-run')+1] == str((tmp_path/'source').resolve())
    with pytest.raises(ValueError):
        controller.build_command('hold', resume_selection_run=tmp_path/'source')
    widget = AnalysisWidget(output_dir=tmp_path/'out')
    try:
        with patch.object(widget.controller, 'start') as start:
            widget.start_analysis('both', resume_selection_run=tmp_path/'source')
        assert start.call_args.kwargs['resume_selection_run'] == tmp_path/'source'
    finally:
        widget.close()


def test_resume_loader_accepts_success_meta_in_last_runtime_turn(tmp_path):
    from src.research.selection_resume import load_selection_resume
    source, _ = source_run(tmp_path)
    meta = source/'agents/hotspot/meta.json'
    turn = source/'agents/hotspot/turns/0001/meta.json'
    turn.parent.mkdir(parents=True)
    meta.rename(turn)
    _, provenance = load_selection_resume(source)
    assert provenance['resume_stage_dirs']['HOTSPOT'] == str((source/'agents/hotspot').resolve())
    assert 'agents/hotspot/turns/0001/meta.json' in provenance['resume_file_hashes']


def test_resume_loader_supports_identity_fields_only_in_raw_result(tmp_path):
    from src.research.selection_resume import load_selection_resume
    source, _ = source_run(tmp_path)
    path = source/'role_reports.json'
    reports = json.loads(path.read_text())
    for key in ('task_id', 'snapshot_id', 'as_of'):
        reports['HOTSPOT'].pop(key)
    path.write_text(json.dumps(reports))
    _, provenance = load_selection_resume(source)
    assert provenance['resume_stage_dirs']['HOTSPOT'] == str((source/'agents/hotspot').resolve())


def replayed_run(tmp_path, source, name):
    """Create the exact persisted proof shape written by the production selector."""
    from src.research.selection_resume import load_selection_resume
    _, provenance = load_selection_resume(source)
    root = tmp_path/name
    for relative in ('base/market.json', 'role_reports.json', 'agents/hotspot/result.json'):
        target = root/relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes((source/relative).read_bytes())
    audit = {'origin': 'replayed', 'role': 'HOTSPOT', 'source_run': str(source.resolve()),
             'source_workspace': provenance['resume_stage_dirs']['HOTSPOT'],
             'source_hashes': provenance['resume_file_hashes']}
    (root/'agents/hotspot/replay_audit.json').write_text(json.dumps(audit))
    return root


def test_resume_loader_accepts_replayed_stage_without_fabricating_execution_meta(tmp_path):
    from src.research.selection_resume import load_selection_resume
    original, snapshot = source_run(tmp_path)
    second = replayed_run(tmp_path, original, 'second-run')
    third = replayed_run(tmp_path, second, 'third-run')
    frozen, provenance = load_selection_resume(third)
    assert frozen == snapshot
    assert provenance['resume_stage_dirs']['HOTSPOT'] == str((third/'agents/hotspot').resolve())
    assert 'agents/hotspot/replay_audit.json' in provenance['resume_file_hashes']
    assert not list(second.rglob('meta.json'))
    assert not list(third.rglob('meta.json'))


@pytest.mark.parametrize('corruption', ['role', 'origin', 'workspace', 'missing_hash', 'wrong_hash',
    'changed_original', 'changed_replay_result', 'changed_snapshot', 'cycle', 'self_cycle', 'escape_hash'])
def test_resume_loader_rejects_broken_replay_proofs_and_source_cycles(tmp_path, corruption):
    from src.research.selection_resume import load_selection_resume
    original, _ = source_run(tmp_path)
    second = replayed_run(tmp_path, original, 'second-run')
    audit_path = second/'agents/hotspot/replay_audit.json'
    audit = json.loads(audit_path.read_text())
    if corruption == 'role': audit['role'] = 'INDUSTRY'
    elif corruption == 'origin': audit['origin'] = 'executed'
    elif corruption == 'workspace': audit['source_workspace'] = str(original/'agents/industry')
    elif corruption == 'missing_hash': audit['source_hashes'].pop('role_reports.json')
    elif corruption == 'wrong_hash': audit['source_hashes']['role_reports.json'] = '0'*64
    elif corruption == 'escape_hash': audit['source_hashes']['../outside.json'] = '0'*64
    elif corruption == 'changed_original':
        path = original/'agents/hotspot/meta.json'
        metadata = json.loads(path.read_text())
        metadata['unrelated_change'] = 'must still invalidate source hash'
        path.write_text(json.dumps(metadata))
    elif corruption == 'changed_replay_result':
        path = second/'agents/hotspot/result.json'
        path.write_text(json.dumps(json.loads(path.read_text()), indent=2))
    elif corruption == 'changed_snapshot':
        path = second/'base/market.json'
        snapshot = json.loads(path.read_text())
        snapshot['news'][0]['title'] = '替换了冻结新闻'
        path.write_text(json.dumps(snapshot))
    elif corruption == 'self_cycle':
        audit['source_run'] = str(second)
        audit['source_workspace'] = str(second/'agents/hotspot')
    elif corruption == 'cycle':
        # Each replay points at the other. Neither has a genuine execution proof.
        original_audit = dict(audit, source_run=str(second), source_workspace=str(second/'agents/hotspot'))
        (original/'agents/hotspot/meta.json').unlink()
        (original/'agents/hotspot/replay_audit.json').write_text(json.dumps(original_audit))
    audit_path.write_text(json.dumps(audit))
    with pytest.raises((ValueError, OSError)):
        load_selection_resume(second)


def test_live_resume_preserves_archived_evidence_cutoff_without_using_current_clock(tmp_path):
    from src.research.selection_resume import load_selection_resume
    source,snapshot = source_run(tmp_path)
    snapshot['collection_mode']='live'
    (source/'base/market.json').write_text(json.dumps(snapshot))
    cutoff='2026-11-20T18:05:00+08:00'
    audit={'ok':True,'snapshot_as_of':snapshot['as_of'],'research_cutoff':cutoff,'validated_at':cutoff}
    path=source/'agents/hotspot/contract_validation.json'
    path.write_text(json.dumps(audit))
    frozen,provenance=load_selection_resume(source)
    assert frozen['as_of']==snapshot['as_of']
    assert provenance['resume_research_cutoff']==cutoff
    assert 'agents/hotspot/contract_validation.json' in provenance['resume_file_hashes']
    audit['research_cutoff']='2026-11-21T18:05:00+08:00'
    path.write_text(json.dumps(audit))
    with pytest.raises(ValueError,match='截止'):
        load_selection_resume(source)


def test_legacy_replay_proof_without_new_cutoff_audit_hash_is_still_readable(tmp_path):
    from src.research.selection_resume import load_selection_resume
    source,_=source_run(tmp_path)
    (source/'agents/hotspot/contract_validation.json').write_text(json.dumps({'ok':True,'repair_attempt':0}))
    second=replayed_run(tmp_path,source,'legacy-replayed')
    path=second/'agents/hotspot/replay_audit.json'
    audit=json.loads(path.read_text())
    audit['source_hashes'].pop('agents/hotspot/contract_validation.json',None)
    path.write_text(json.dumps(audit))
    load_selection_resume(second)


def test_resume_accepts_v5_policy_without_news_and_rejects_unavailable_policy(tmp_path):
    from src.research.selection_resume import load_selection_resume
    source, snapshot = source_run(tmp_path)
    snapshot.update(attention_version=5, news=[], evidence_ids=['policy:1'], policies=[
        {'id': 'policy:1', 'kind': 'policy', 'data_identity': 'real',
         'url': 'https://www.gov.cn/zhengce/example.htm', 'available_at': snapshot['as_of']}])
    market = source/'base/market.json'
    market.write_text(json.dumps(snapshot))
    assert load_selection_resume(source)[0] == snapshot
    snapshot['policies'][0]['available_at'] = '2026-11-21T00:00:00+08:00'
    market.write_text(json.dumps(snapshot))
    with pytest.raises(ValueError, match='政策'):
        load_selection_resume(source)
