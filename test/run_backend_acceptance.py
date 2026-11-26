"""Manually verify one CLI backend against a frozen REAL snapshot, with no deadline.

Usage: .venv/bin/python test/run_backend_acceptance.py --backend claude \
 --snapshot-dir outputs/live_acceptance_dsh_20261118/live-063825abcbe9 \
 --output-dir outputs/backend_diagnostics/claude-full-unlimited
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import time
from types import SimpleNamespace
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.research.live_analysis import run_live_analysis
from src.research.tracking.snapshot_view import SymbolBarsView, TrackingSnapshotView
from src.research.agent_settings import RESEARCH_ROLES
from src.research.evaluation.store import ForecastArchiveStore


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend', required=True, choices=['codex','claude','dsh'])
    parser.add_argument('--snapshot-dir', required=True, type=Path)
    parser.add_argument('--output-dir', required=True, type=Path)
    args = parser.parse_args()
    source = args.snapshot_dir.resolve()
    output = args.output_dir.resolve()
    if output.exists():
        raise ValueError('Use a fresh output directory')
    output.mkdir(parents=True)
    data = json.loads((source/'snapshot.json').read_text())
    data['bars'] = {s:SymbolBarsView(**bars) for s,bars in data['bars'].items()}
    snapshot = TrackingSnapshotView(**data)
    metadata = json.loads((source/'metadata.json').read_text())
    assert snapshot.data_identity == 'real'
    symbols = list(snapshot.bars)
    files = ('snapshot.json','metadata.json','raw_market_responses.json')
    hashes = {name:hashlib.sha256((source/name).read_bytes()).hexdigest() for name in files}

    class FrozenProvider:
        def collect(self, requested, as_of):
            assert set(requested) == set(symbols) and as_of == snapshot.as_of
            run = next(output.glob('live-*'))
            for name in files:
                shutil.copy2(source/name,run/name)
                assert hashlib.sha256((run/name).read_bytes()).hexdigest() == hashes[name]
            return snapshot, metadata

    settings = SimpleNamespace(output_dir=str(output),work_dir=str(output/'state'),
        symbols=','.join(symbols),as_of=snapshot.as_of,mode='both',backend=args.backend,
        role_backends={role:args.backend for role in RESEARCH_ROLES},_agent_settings_resolved=True)
    started = time.monotonic()
    print('BACKEND',args.backend,'STOCKS',len(symbols),'NO EXECUTION DEADLINE',flush=True)
    report = run_live_analysis(settings,provider=FrozenProvider())
    summary = {'backend':args.backend,'ok':report['ok'],'elapsed_seconds':time.monotonic()-started,
               'source_snapshot':str(source),'input_sha256':hashes,'errors':report['errors'],
               'stock_count':len(report['stocks']),'roles':{}}
    run = Path(report['research_artifacts'])
    for role in RESEARCH_ROLES:
        meta = json.loads((run/'agents'/role.lower()/'meta.json').read_text())
        summary['roles'][role] = {k:meta.get(k) for k in ['status','exit_code','backend','timeout_seconds','elapsed_seconds']}
        if report['ok']:
            assert meta['status']=='SUCCESS' and meta['exit_code']==0 and meta['backend']==args.backend
            assert 'timeout_seconds' in meta and meta['timeout_seconds'] is None
            result=json.loads((run/'agents'/role.lower()/'result.json').read_text())
            assert len(result['stocks'])==len(symbols)
    (output/'acceptance.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
    if report['ok']:
        assert len(report['stocks'])==len(symbols)
        assert all(row['predicted_return_5d_pct'] is not None for row in report['stocks'])
        records=ForecastArchiveStore(report['archive_db']).list_all()
        assert len(records)==len(symbols) and all(not r.is_mock for r in records)
    print(json.dumps(summary,ensure_ascii=False),flush=True)
    return 0 if report['ok'] else 1


if __name__=='__main__':
    raise SystemExit(main())
