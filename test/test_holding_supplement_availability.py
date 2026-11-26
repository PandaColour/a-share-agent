from types import SimpleNamespace

import pytest

from src.agents.data_skill_service import DataSkillService
from src.research.evidence_scope import evidence_available_at


@pytest.mark.parametrize('api', ['moneyflow', 'block_trade'])
def test_prior_day_financial_rows_use_same_availability_as_python_collector(tmp_path, api):
    client = SimpleNamespace(query=lambda *args: [{'ts_code':'000001.SZ', 'trade_date':'20261123'}])
    service = DataSkillService(tmp_path, as_of='2026-11-24T09:00:00+08:00',
                               symbols=['000001.SZ'], client=client)
    result = service.query(api, {'ts_code':'000001.SZ', 'end_date':'20261123'})
    assert result['ok']
    assert result['available_at'] == '2026-11-24T00:00:00+08:00'
    assert result['point_in_time'] is True
    assert evidence_available_at(result, service.as_of)


@pytest.mark.parametrize('api', ['moneyflow', 'block_trade'])
def test_same_day_financial_aggregate_is_not_usable_before_next_day(tmp_path, api):
    client = SimpleNamespace(query=lambda *args: [{'ts_code':'000001.SZ', 'trade_date':'20261124'}])
    service = DataSkillService(tmp_path, as_of='2026-11-24T20:00:00+08:00',
                               symbols=['000001.SZ'], client=client)
    result = service.query(api, {'ts_code':'000001.SZ'})
    assert result['ok'] is False
    assert result['error_code'] == 'source_not_available_at_cutoff'
    assert service.evidence() == []


def test_financial_query_requires_source_date_even_for_custom_fields(tmp_path):
    def query(api, params, fields):
        assert {'ts_code', 'trade_date'} <= set(fields.split(','))
        return [{'ts_code':'000001.SZ','trade_date':'20261123','net_mf_amount':1}]
    service = DataSkillService(tmp_path, as_of='2026-11-24T09:00:00+08:00',
                               symbols=['000001.SZ'], client=SimpleNamespace(query=query))
    assert service.query('moneyflow', {'ts_code':'000001.SZ'}, 'net_mf_amount')['ok']
