import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import pytest
import requests

from src.research.evidence_scope import evidence_available_at, is_business_evidence
from src.research.industrial_evidence import cutoff_datetime


HTML = '''
<title>浪潮信息(000977) 经营分析_F10_同花顺金融服务网</title>
<ul class="main_intro_list"><li><span>主营业务：</span><p>提供云计算解决方案。</p></li></ul>
<div id="invest"><div class="m_tab"><a class="operateTab" tag="0">期末值</a><a class="operateTab" tag="1">累计值</a></div><div>最新公告日期：<span class="tip">2026-04-11</span></div>
<table id="operate_table"><thead><tr><th>业务名称</th><th>2025-12-31</th>
<th>2024-12-31</th></tr></thead><tbody><tr><td>库存量:电子行业(单元)</td>
<td>9.46万</td><td>--</td></tr></tbody></table>
<table id="operate_table1"><thead><tr><th>业务名称</th><th>2025-12-31</th></tr></thead>
<tbody><tr><td>产量:电子行业(单元)</td><td>135.53万</td></tr>
<tr><td>销量:电子行业(单元)</td><td>130.74万</td></tr></tbody></table></div>
<div id="analysis"><table><tbody id="table_zygc"><tr><th>加载中...</th></tr></tbody></table></div>
<div id="provider"><div class="bd">
<div class="m_tab"><a class="operateTab" tag="0">2025-12-31</a>
<a class="operateTab" tag="1">2024-12-31</a></div>
<div class="m_tab_content"><div class="m_tab_content">
<div class="m_charts_box"><div class="m_charts_tit">前5大客户：<i>1174.69亿</i>元<i>71.29%</i></div>
<table><tbody><tr><td>客户1</td><td>648.8亿</td><td>39.37%</td></tr></tbody></table></div>
<div class="m_charts_box"><div class="m_charts_tit">前5大供应商：<i>1200.59亿</i>元<i>74.00%</i></div>
</div></div></div>
<div class="m_tab_content"><div class="m_tab_content"><div class="m_charts_box">
<div class="m_charts_tit">前5大客户：<i>850.73亿</i>元<i>74.13%</i></div></div></div></div>
</div></div>
'''
SYMBOL = '000977.SZ'
OBSERVED = '2026-11-30T15:01:00+08:00'


def test_operating_period_values_and_scope():
    from src.research.ths_operating import parse_operating

    data = parse_operating(HTML, SYMBOL, OBSERVED)
    assert data['profile']['主营业务'] == '提供云计算解决方案。'
    assert data['operating_latest_announcement_date'] == '2026-04-11'
    assert data['rows'] == [
        {'metric': '库存量:电子行业(单元)', 'period': '2025-12-31', 'value': '9.46万', 'basis': '期末值'},
        {'metric': '产量:电子行业(单元)', 'period': '2025-12-31', 'value': '135.53万', 'basis': '累计值'},
        {'metric': '销量:电子行业(单元)', 'period': '2025-12-31', 'value': '130.74万', 'basis': '累计值'},
    ]
    customer, supplier, prior_customer = data['concentration']
    assert (customer['period'], customer['value'], customer['share']) == ('2025-12-31', '1174.69亿元', '71.29%')
    assert customer['entities'][0]['name'] == '客户1'
    assert (supplier['label'], supplier['share']) == ('前5大供应商', '74.00%')
    assert prior_customer['period'] == '2024-12-31'
    assert 'segments' in data['missing_sections']
    assert data['point_in_time'] is False
    assert is_business_evidence(data, SYMBOL)
    assert not is_business_evidence(data, '000001.SZ')


def test_current_page_cannot_be_backdated():
    from src.research.ths_operating import parse_operating

    with pytest.raises(ValueError, match='代码'):
        parse_operating(HTML, '000001.SZ', OBSERVED)
    data = parse_operating(HTML, SYMBOL, OBSERVED)
    assert not evidence_available_at(data, '2026-11-30T15:00:00+08:00')
    assert evidence_available_at(data, OBSERVED)


def test_unavailable_source_is_recorded_without_fact(tmp_path):
    from src.research.ths_operating import collect_operating

    def fail(*args, **kwargs):
        raise requests.Timeout()

    record, source = collect_operating(SYMBOL, tmp_path, http_get=fail)
    assert record is None
    assert source['status'] == 'unavailable'
    assert source['error'] == 'Timeout'


@pytest.mark.parametrize('mode', ['live', 'fixed'])
def test_selection_operating_obeys_research_mode(tmp_path, mode):
    from src.research.market_selection import MarketSelectionAgents
    from src.research.ths_operating import parse_operating
    from test_industrial_selection import financial_fixture, payloads, snapshot

    values = payloads()
    frozen = dict(snapshot(), as_of='2026-11-30T15:00:00+08:00', collection_mode=mode)
    observed = cutoff_datetime(OBSERVED)
    now = [cutoff_datetime(frozen['as_of'])]
    seen, calls = [], []

    def operating(symbol, directory):
        calls.append(symbol)
        now[0] = observed
        doc = HTML.replace('000977', symbol[:6])
        return parse_operating(doc, symbol, OBSERVED), {'status': 'available'}

    class Runtime:
        def execute(self, task, **kwargs):
            if task.role == 'SKEPTIC':
                context = json.loads((tmp_path/'agents/skeptic/inputs/context.json').read_text())
                seen.extend(item for item in context['evidence_index'] if item.get('api') == 'ths_operating')
                if seen:
                    values['SKEPTIC']['reviews'][0]['claim_reviews'][0]['evidence_ids'] = [seen[0]['id']]
            return SimpleNamespace(status=SimpleNamespace(value='SUCCESS'), payload=values[task.role])

    selector = MarketSelectionAgents(tmp_path, settings={'default_backend':'dsh','role_backends':{}},
        runtime=Runtime(), financial_collector=financial_fixture, operating_collector=operating)
    selector.clock = lambda: now[0]
    result = selector.select(frozen)
    assert len(result['selected_stocks']) == 1
    if mode == 'live':
        assert calls == ['000001.SZ']
        assert len(seen) == 1 and seen[0]['available_by_research_cutoff']
        assert seen[0]['id'] in {record['id'] for record in result['selected_stocks'][0]['thesis']['evidence_catalog']}
    else:
        assert calls == seen == []
        assert result['research_cutoff'] == frozen['as_of']


def test_holding_operating_passes_common_cutoff(tmp_path, monkeypatch):
    from src.research.holding_inputs import HoldingEvidenceProvider
    from src.research.live_data import LiveSnapshotProvider
    from src.research.market_activity import ACTIVITY
    from src.research.ths_operating import parse_operating

    provider = LiveSnapshotProvider(tmp_path, primary='other')
    current = datetime.now(cutoff_datetime(OBSERVED).tzinfo)
    provider._now = lambda: current
    monkeypatch.setattr(ACTIVITY, 'collect', lambda *args: {})
    monkeypatch.setattr('src.research.market_activity.compact_activity', lambda *args: {})
    monkeypatch.setattr(HoldingEvidenceProvider, 'collect', lambda *args: {
        'records': [], 'sources': [], 'coverage': {'to': current.isoformat(), 'limitations': []}})
    second = '000001.SZ'
    calls = []

    def operating(symbol, directory):
        calls.append(symbol)
        return parse_operating(HTML.replace('000977', symbol[:6]), symbol,
            (current-timedelta(seconds=1)).isoformat()), {'status': 'available'}

    provider.operating_collector = operating
    metadata = {symbol: {'name': symbol} for symbol in (SYMBOL, second)}
    pool = {symbol: {} for symbol in metadata}
    collected = provider.collect_holdings(metadata, pool, current.date().isoformat())
    cutoff = min(value['coverage']['to'] for value in collected.values())
    for symbol, evidence in collected.items():
        assert is_business_evidence(evidence['records'][0], symbol)
        assert evidence_available_at(evidence['records'][0], cutoff)
        assert evidence['sources'][-1]['status'] == 'available'
    from src.research.holding_context import enrich_holding_context
    bars = SimpleNamespace(dates=['2026-11-26','2026-11-27'], open=[10,11], high=[10,11],
                           low=[10,11], close=[10,11], volume=[100,200])
    context = {'as_of': current.date().isoformat(),
               'stocks': {symbol: {'thesis_evidence_catalog': []} for symbol in metadata}}
    ids = {symbol: set() for symbol in metadata}
    enrich_holding_context(context, ids, SimpleNamespace(bars={symbol: bars for symbol in metadata}),
                           {symbol: {'holding_evidence': evidence} for symbol, evidence in collected.items()}, pool)
    for symbol, stock in context['stocks'].items():
        record = collected[symbol]['records'][0]
        assert record in stock['holding_evidence']['records']
        assert record['id'] in stock['business_evidence_ids']
    assert calls == [SYMBOL, second]
    historical = (current-timedelta(days=1)).date().isoformat()
    collected = provider.collect_holdings(metadata, pool, historical)
    assert calls == [SYMBOL, second]
    assert all(not evidence['records'] for evidence in collected.values())


def test_collect_archives_gbk_source_and_uses_actual_observation(tmp_path):
    from pathlib import Path

    from src.research.ths_operating import collect_operating

    encoded = ('<meta charset="gbk">' + HTML).encode('gbk')
    before = datetime.now(cutoff_datetime(OBSERVED).tzinfo)

    def get(url, **kwargs):
        assert url == 'https://basic.10jqka.com.cn/000977/operate.html'
        return SimpleNamespace(content=encoded, raise_for_status=lambda: None)

    record, source = collect_operating(SYMBOL, tmp_path, http_get=get)
    observed = cutoff_datetime(record['observed_at'])
    assert before <= observed <= datetime.now(before.tzinfo)
    assert source['status'] == 'available'
    assert '库存量' in Path(record['artifact_path']).read_text(encoding='utf-8')


def test_operating_evidence_is_in_v5_skeptic_read_plan(tmp_path):
    from src.research.market_selection import MarketSelectionAgents
    from src.research.selection_input_package import write_input_package
    from src.research.ths_operating import parse_operating
    record=parse_operating(HTML,'000977.SZ',OBSERVED)
    selector=MarketSelectionAgents(tmp_path,settings={'default_backend':'dsh','role_backends':{}},
        runtime=object(),operating_collector=lambda *a:(record,{'status':'available'}))
    selector._live_research=True;selector._evidence_cutoff=OBSERVED
    selector.clock=lambda:cutoff_datetime(OBSERVED)
    catalog={}
    sources=selector._collect_operating([{'symbol':'000977.SZ'}],catalog,{'as_of':OBSERVED})
    context={'operating_sources':sources,'research_timing':{}}
    package=write_input_package(tmp_path,context,catalog,role='SKEPTIC')
    assert package['evidence_count']==1
    assert sources[0]['evidence_ids']==[record['id']]


def test_operating_tab_basis_follows_source_labels_and_includes_quarter():
    from src.research.ths_operating import parse_operating
    document = HTML.replace('tag="0">期末值', 'tag="0">累计值').replace('tag="1">累计值', 'tag="1">当季值')
    document = document.replace('<a class="operateTab" tag="1">当季值</a>', '<a class="operateTab" tag="1">当季值</a><a class="operateTab" tag="2">期末值</a>')
    document = document.replace('<div id="analysis">', '<table id="operate_table2"><thead><tr><th>业务名称</th><th>2025-12-31</th></tr></thead><tbody><tr><td>期末在手订单(元)</td><td>100万</td></tr></tbody></table><div id="analysis">')
    data = parse_operating(document, SYMBOL, OBSERVED)
    assert [row['basis'] for row in data['rows']] == ['累计值', '当季值', '当季值', '期末值']


def test_operating_missing_tab_label_is_unknown_not_guessed():
    from src.research.ths_operating import parse_operating
    document = HTML.replace('<a class="operateTab" tag="0">期末值</a>', '')
    data = parse_operating(document, SYMBOL, OBSERVED)
    assert data['rows'][0]['basis'] == '未标明'
