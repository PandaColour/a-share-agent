from copy import deepcopy
from datetime import datetime
from types import SimpleNamespace

import pytest
from test_industrial_selection import payloads, snapshot, financial_fixture
from src.research.market_selection import MarketSelectionAgents
from src.research.evidence_scope import evidence_available_at


@pytest.mark.parametrize('mode,available,expected', [
    ('live', '2026-11-20T16:10:00+08:00', True),
    ('fixed', '2026-11-20T16:10:00+08:00', False),
    ('live', '2026-11-20T17:10:00+08:00', False),
])
def test_supplement_uses_real_observation_boundary_only_for_live_research(tmp_path, mode, available, expected):
    values = payloads()
    profile = values['COMPANY']['supplemental_evidence'][0]
    profile.update(available_at=available, collected_at=available, point_in_time=False)
    source = snapshot()
    source.update(as_of='2026-11-20T16:00:00+08:00', collection_mode=mode)
    original = deepcopy(source)
    class Runtime:
        def execute(self, task, **kwargs):
            return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'), payload=values[task.role])
    researcher = MarketSelectionAgents(tmp_path, settings={'default_backend':'dsh','role_backends':{}},
        runtime=Runtime(), financial_collector=financial_fixture)
    researcher.clock = lambda: datetime.fromisoformat('2026-11-20T16:30:00+08:00')
    result = researcher.select(source)
    assert bool(result['selected_stocks']) is expected
    assert source == original  # never rewrite frozen news/market snapshot
    assert result['snapshot_as_of'] == original['as_of']
    assert result['research_cutoff'] == ('2026-11-20T16:30:00+08:00' if mode == 'live' else source['as_of'])
    assert not evidence_available_at(profile, source['as_of'])  # no global weakening
