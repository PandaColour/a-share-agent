import json
from pathlib import Path
import pytest
from src.research.pool_retirement import retire_inactive_stocks


def test_calendar_month_all_states_and_manual_action_only(tmp_path):
    rows = [
        {'symbol':'000001.SZ','buy_flag':'buy','tracking_status_updated_at':'2026-10-26T18:00:00+08:00','last_selected_at':'2026-11-27'},
        {'symbol':'000002.SZ','buy_flag':'watch','watch_started_at':'2026-10-27'},
        {'symbol':'000003.SZ','buy_flag':'sell','sold_at':'2026-11-01'},
        {'symbol':'000004.SZ','buy_flag':'','first_selected_at':'2026-10-01','last_selected_at':'2026-11-27'},
        {'symbol':'000005.SZ','buy_flag':'buy'},
        {'symbol':'000006.SZ','buy_flag':'watch','tracking_status_updated_at':'broken','first_selected_at':'2026-09-01'},
    ]
    path=tmp_path/'hold_stock.json';path.write_text(json.dumps({'hold_stocks':rows,'custom':'keep'}))
    result=retire_inactive_stocks(tmp_path,'2026-11-27T18:00:00+08:00')
    assert result['retired_symbols']==['000001.SZ','000004.SZ']
    remaining=json.loads(path.read_text());assert remaining['custom']=='keep'
    assert {r['symbol'] for r in remaining['hold_stocks']}=={'000002.SZ','000003.SZ','000005.SZ','000006.SZ'}
    archive=json.loads(Path(result['manifest_path']).read_text())
    assert [r['row'] for r in archive['retired']]==[rows[0],rows[3]]
    assert len(result['skipped'])==2
    assert retire_inactive_stocks(tmp_path,'2026-11-27T18:01:00+08:00')['retired_symbols']==[]


def test_retirement_archive_failure_leaves_pool_unchanged(tmp_path,monkeypatch):
    from src.research import pool_retirement
    path=tmp_path/'hold_stock.json';path.write_text(json.dumps({'hold_stocks':[{'symbol':'000001.SZ','first_selected_at':'2026-01-01'}]}));raw=path.read_bytes()
    monkeypatch.setattr(pool_retirement,'atomic_write_text',lambda *a,**k: (_ for _ in ()).throw(OSError('disk full')))
    with pytest.raises(OSError):retire_inactive_stocks(tmp_path,'2026-11-27')
    assert path.read_bytes()==raw
