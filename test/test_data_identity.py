"""Data provenance stays distinct from prediction confidence and missing evidence."""
import json
from pathlib import Path

import pytest

from src.research.decision.engine import DecisionEngine
from src.research.decision.ports import (
    DecisionInput, EvidenceBundle, PositionView, RiskSnapshot, ThesisView,
)


def decision_input(**kwargs):
    return DecisionInput(stock_code='600863.SH', as_of='2026-11-19',
        thesis=ThesisView(thesis_valid=True), evidence=EvidenceBundle(),
        position=PositionView(), risk=RiskSnapshot(), **kwargs)


@pytest.mark.parametrize('identity', ['real', 'mock'])
def test_decision_preserves_input_identity_even_with_insufficient_evidence(identity):
    result = DecisionEngine().decide(decision_input(data_identity=identity)).to_dict()
    assert result['meta']['data_identity'] == identity
    assert result['meta']['mock'] is (identity == 'mock')
    assert result['status'] != 'BUY_CANDIDATE'


def test_unspecified_identity_is_never_promoted_to_real():
    assert DecisionEngine().decide(decision_input()).meta['mock'] is True


@pytest.mark.parametrize('identity', ['', None, 'unknown'])
def test_decision_rejects_invalid_identity(identity):
    with pytest.raises(ValueError, match='data_identity'):
        DecisionEngine().decide(decision_input(data_identity=identity))


def test_shared_decision_assembly_passes_real_identity():
    from src.research.archive_flow import DecisionRequest, decide_tracking_symbols
    from src.research.bootstrap import NoAdvantageEdge
    decisions, _ = decide_tracking_symbols(DecisionRequest(
        symbols=['600863.SH'], per_symbol_review={}, thesis_map={},
        as_of='2026-11-19', historical_edge=NoAdvantageEdge(),
        decision_engine=DecisionEngine(), data_identity='real'))
    assert decisions[0]['meta']['mock'] is False
    assert decisions[0]['meta']['data_identity'] == 'real'


@pytest.mark.parametrize('meta,expected', [
    ({'data_identity': 'real'}, False), ({'data_identity': 'mock'}, True),
    ({}, True), ({'mock': False}, False),
    ({'data_identity': 'real', 'mock': True}, True),
    ({'data_identity': 'mock', 'mock': False}, True),
])
def test_evidence_validator_preserves_identity(meta, expected):
    from src.research.evidence import EvidenceValidator, DictSnapshotContext
    report = json.loads((Path(__file__).parent/'fixtures/evidence/legitimate_four.json').read_text())['reports'][0]
    report['_meta'] = meta
    result = EvidenceValidator().validate([report], DictSnapshotContext(
        evidence_ids={'ev-price-1'}, trading_days_by_symbol={'600000.SH': 60},
        min_trading_days=60, snapshot_id='identity-test'), stock_code='600000.SH')
    assert result.outcomes[0].report['_meta']['mock'] is expected


@pytest.mark.parametrize('meta', [
    {'mock': True}, {'is_mock': True}, {'data_identity': 'mock'},
])
def test_real_report_rejects_contradictory_decision_identity(meta, tmp_path):
    from src.research.desktop_report import validate_report
    from src.research.run_summary import write_summary
    report = {'ok': True, 'data_identity': 'real', 'stocks': [
        {'symbol': '600863.SH', 'monitor': True, 'decision_detail': {'meta': meta}}]}
    with pytest.raises(ValueError, match='数据身份'):
        validate_report(report)
    with pytest.raises(ValueError, match='数据身份'):
        write_summary(report, tmp_path)
    assert not (tmp_path/'full_analysis.json').exists()


def test_real_report_accepts_consistent_identity():
    from src.research.desktop_report import validate_report
    report = {'ok': True, 'data_identity': 'real', 'stocks': [
        {'symbol': '600863.SH', 'decision_detail': {'meta': {'mock': False, 'data_identity': 'real'}}}]}
    assert validate_report(report) is report
