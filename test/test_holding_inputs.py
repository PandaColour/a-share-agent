from datetime import datetime
from types import SimpleNamespace
from src.research.holding_inputs import holding_provenance, past_performance, parse_social_posts
from src.research.industrial_evidence import cutoff_datetime
import json


def test_entry_is_not_rewritten_with_latest_hotspot():
    row = {'first_selected_at':'2026-11-01', 'buy_flag':'watch', 'thesis':{
        'as_of':'2026-11-21', 'hotspot_roles':[{'hotspot_id':'new','side':'PRODUCTION'}]}}
    result = holding_provenance(row, '2026-11-21')
    assert result['origin_status'] == 'UNKNOWN' and result['hotspot_roles'] == []
    row['buy_flag'] = 'buy'
    assert holding_provenance(row, '2026-11-21')['category'] == 'BOUGHT'


def test_new_entry_cannot_use_pre_entry_returns():
    bars = SimpleNamespace(dates=['2026-11-19','2026-11-20'], close=[100,120])
    result = past_performance(bars, '2026-11-21T10:00:00+08:00')
    assert result['entry_return_pct'] is None
    assert '尚无完整交易日' in result['note']


def test_social_time_and_stock_scope():
    rows = [dict(stockbar_code=code,post_id=i,post_title='标题',post_publish_time=stamp)
            for i,code,stamp in [(1,'000001','2026-11-21 10:00:00'),
                                 (2,'000001','2026-11-21 14:00:00'),
                                 (3,'600519','2026-11-21 10:00:00'),
                                 (4,'000001','2026-11-20 10:00:00')]]
    text = '<script>var article_list='+json.dumps({'re':rows})+';</script>'
    result = parse_social_posts(text, '000001.SZ', start=cutoff_datetime('2026-11-21T09:00:00+08:00'),
        cutoff=cutoff_datetime('2026-11-21T12:00:00+08:00'), observed=cutoff_datetime('2026-11-21T12:01:00+08:00'))
    assert [r['id'] for r in result] == ['guba:000001.SZ:1']
    assert result[0]['kind'] == 'social'


def test_long_evidence_prompt_is_indexed_without_losing_source(tmp_path):
    from src.research.holding_prompt import indexed_context
    from pathlib import Path
    original = {'id':'official:one', 'kind':'announcement', 'rows':[{'text':'完整公告'*100000}]}
    context = {'stocks':{'000001.SZ':{'thesis_evidence_catalog':[original], 'thesis':{'evidence_catalog':[original]}}}}
    compact = indexed_context(context, tmp_path)
    record = compact['stocks']['000001.SZ']['thesis_evidence_catalog'][0]
    assert len(json.dumps(compact).encode()) < 4000
    assert json.loads((tmp_path/record['full_evidence_file']).read_text()) == original
    assert context['stocks']['000001.SZ']['thesis_evidence_catalog'][0] == original
    assert len(list((tmp_path/'inputs/evidence').glob('*.json'))) == 1


def test_repeated_holding_financial_history_is_compact_and_exact(tmp_path):
    from copy import deepcopy
    from src.research.holding_prompt import indexed_context

    symbol = '000001.SZ'
    common = dict(symbol=symbol, kind='financial', source='tushare',
                  available_at='2026-11-21T12:00:00+08:00', data_identity='real')
    records = [dict(common, id=f'holding:{api}:{symbol}', api=api, rows=[
        dict(ts_code=symbol, trade_date=f'202610{index % 28 + 1:02d}', **fields)
        for index in range(1000)]) for api, fields in [
            ('moneyflow', dict(buy_lg_amount=12345.67, sell_lg_amount=7654.32,
                              buy_elg_amount=4567.89, sell_elg_amount=2345.67, net_mf_amount=6913.57)),
            ('block_trade', dict(price=12.34, vol=123.45, amount=1523.373,
                                buyer='证券公司营业部甲', seller='证券公司营业部乙'))]]
    social = dict(id='guba:000001.SZ:1', symbol=symbol, kind='social',
                  title='观点样本'*200, source='eastmoney_guba', data_identity='real',
                  published_at='2026-11-21T10:00:00+08:00',
                  available_at='2026-11-21T10:00:00+08:00',
                  observed_at='2026-11-21T12:01:00+08:00',
                  url='https://guba.eastmoney.com/news,000001,1.html', scope='标题样本，非全文')
    records.append(social)
    generic = {'records': [{'text': 'unrelated'}]}
    context = {'stocks': {symbol: {'evidence_ids': [r['id'] for r in records],
        'thesis_evidence_catalog': records + [dict(id='not-allowed', rows=[{'text':'excluded'}])],
        'holding_evidence': {'records': records}, 'other': generic}}}
    original = deepcopy(context)
    compact = indexed_context(context, tmp_path)
    stock = compact['stocks'][symbol]
    assert len(json.dumps(compact, ensure_ascii=False).encode()) < 12000
    assert context == original
    assert stock['other'] == generic
    assert [r['id'] for r in stock['thesis_evidence_catalog']] == [r['id'] for r in records]
    for source, catalog, holding in zip(records, stock['thesis_evidence_catalog'], stock['holding_evidence']['records']):
        assert catalog == holding
        assert json.loads((tmp_path / holding['full_evidence_file']).read_text()) == source
        assert holding['available_at'] == source['available_at']
    for key in ('published_at', 'observed_at', 'url', 'scope'):
        assert stock['holding_evidence']['records'][-1][key] == social[key]
    assert len(list((tmp_path / 'inputs/evidence').glob('*.json'))) == 3


def test_generic_records_are_not_treated_as_holding_evidence(tmp_path):
    from src.research.holding_prompt import indexed_context

    generic = {'records': [{'id': 'generic', 'rows': [{'text': '原始内容' * 1000}]}]}
    context = {'stocks': {'000001.SZ': {'other': generic}}, 'holding_evidence': generic}
    assert indexed_context(context, tmp_path) == context
    assert not (tmp_path / 'inputs/evidence').exists()


def test_all_longitudinal_reports_preserved_as_readable_files(tmp_path):
    from src.research.holding_prompt import indexed_context
    from copy import deepcopy
    reports = [dict(task_id=f'past-{i}', generated_at=f'2026-11-{20+i}T16:00:00+08:00',
        anchor={'date':f'2026-11-{20+i}','price':20+i},
        week={'predicted_return_pct':i,'range_pct':[i-2,i+2],'reason':'完整周预测理由'*300},
        month={'predicted_return_pct':i+1,'reason':'完整月预测理由'*300},
        final_conclusion={'label':'下探等待','reason':'原始理由'*1000},
        thesis={'key_claims':[{'claim':'首次假设'*2000}], 'evidence_catalog':[]},
        entry_review={'reason':'原始逻辑比较'*1000}) for i in range(5)]
    context = {'stocks':{'601138.SH':{'longitudinal':{'previous_reports':reports}}}}
    original = deepcopy(context)
    result = indexed_context(context, tmp_path)
    refs = result['stocks']['601138.SH']['longitudinal']['previous_reports']
    assert len(json.dumps(result,ensure_ascii=False).encode()) < 16000
    assert len(refs) == len(reports)
    for ref, report in zip(refs,reports):
        assert json.loads((tmp_path/ref['full_report_file']).read_text()) == report
        assert ref['generated_at'] == report['generated_at']
        assert ref['anchor'] == report['anchor']
        assert ref['week']['predicted_return_pct'] == report['week']['predicted_return_pct']
    assert context == original
